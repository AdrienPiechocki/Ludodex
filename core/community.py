#!/usr/bin/env python3
"""community.py — dépôt de fichiers de succès YAML partagés (dossier `achievements/` du dépôt).

Chaque jeu a son dossier `achievements/<id>/` : le YAML, éventuellement le mod qui produit
les logs (zip, plugin…) et un README. `achievements/index.json`, généré par
`tools/build_index.py` (et vérifié en CI), décrit le tout : nom, alias, appid Steam, nombre de
succès, empreintes SHA-256. L'application ne lit que cet index et les fichiers qu'il nomme ;
rien n'est exécuté, aucun compte ni clé n'est demandé.

Source : `LUDODEX_REPO` (URL http(s) du dossier `achievements/`, ou chemin local — pratique pour
un fork, un dépôt d'équipe ou les tests), sinon le dépôt officiel sur GitHub.

Un fichier téléchargé n'est installé qu'après contrôle de son empreinte ET de sa validité
(`tracker.load_defs`) : un fichier corrompu, falsifié ou cassé ne remplace jamais le précédent.
"""
import glob
import hashlib
import json
import os
import pathlib
import re
import shutil
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import yaml

from i18n import tr
from .platform import data_dir
from . import rules, tracker

DEFAULT_SOURCE = "https://raw.githubusercontent.com/AdrienPiechocki/Ludodex/main/achievements/"
SCHEMA = 1
UA = "ludodex/1.0"


class CommunityError(Exception):
    """Dépôt injoignable, index illisible ou fichier refusé (empreinte, YAML invalide)."""


def source():
    return os.environ.get("LUDODEX_REPO", "").strip() or DEFAULT_SOURCE


def install_dir():
    return data_dir() / "achievements"


def _read(rel, base=None, timeout=30):
    """Octets de `rel` dans le dépôt (URL ou dossier local)."""
    base = base or source()
    if re.match(r"^https?://", base):
        url = base.rstrip("/") + "/" + urllib.parse.quote(rel)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}),
                                        timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            raise CommunityError(tr("Community repository answered {code} for {path}", code=e.code, path=rel))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise CommunityError(tr("Community repository unreachable: {e}", e=e))
    path = pathlib.Path(base.removeprefix("file://")).expanduser() / rel
    try:
        return path.read_bytes()
    except OSError as e:
        raise CommunityError(tr("Cannot read {path}: {e}", path=path, e=e.strerror or e))


def load_index(base=None):
    """Entrées de l'index : [{id, name, aliases, steam_appid, count, version, yaml, sha256, extras, …}]."""
    try:
        data = json.loads(_read("index.json", base).decode("utf-8"))
        games = data["games"]
        if data.get("schema") != SCHEMA or not isinstance(games, list):
            raise ValueError("schema")
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise CommunityError(tr("Community index unreadable or from a newer Ludodex"))
    return games


def _norm(s):
    """Nom sans accents, ponctuation ni casse (les écritures non latines sont conservées)."""
    s = unicodedata.normalize("NFKD", str(s).casefold())
    return re.sub(r"[\W_]+", "", "".join(c for c in s if not unicodedata.combining(c)))


def search(index, query=""):
    """Entrées dont l'id, le nom ou un alias contient `query` (accents et casse ignorés)."""
    q = _norm(query)
    if not q:
        return list(index)
    return [e for e in index if any(q in _norm(x) for x in [e["id"], e["name"], *e.get("aliases", [])])]


def match_game(index, game):
    """Entrée qui correspond à un jeu de la bibliothèque (appid Steam, puis nom ou alias exact), ou None."""
    try:
        appid = int(game["ext_id"]) if game["source"] == "steam" else 0
    except (TypeError, ValueError):
        appid = 0
    if appid:
        for e in index:
            if e.get("steam_appid") == appid:
                return e
    n = _norm(game["name"])
    for e in index:
        if n and n in {_norm(x) for x in [e["name"], e["id"], *e.get("aliases", [])]}:
            return e
    return None


def pack_game(con, entry, selected=None):
    """Jeu de la bibliothèque auquel destiner un pack.

    Le jeu choisi s'il correspond au pack ; sinon un jeu de la bibliothèque qui y
    correspond (installé de préférence) ; sinon, faute de mieux, le jeu choisi (un
    jeu renommé ne se reconnaît pas, mais c'est bien lui que l'utilisateur vise)."""
    if selected is not None and match_game([entry], selected) is not None:
        return selected
    for g in con.execute("SELECT * FROM games WHERE hidden=0 AND removed=0 ORDER BY installed DESC, "
                         "last_played DESC, playtime_min DESC"):
        if match_game([entry], g) is not None:
            return g
    return selected


# ---------- installation ----------

def _manifest_path():
    return install_dir() / "installed.json"


def installed():
    """{id: {version, sha256, yaml, installed}} des fichiers déjà installés."""
    try:
        return json.loads(_manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_manifest(m):
    install_dir().mkdir(parents=True, exist_ok=True)
    _manifest_path().write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")


def _verified(rel, sha, base):
    data = _read(rel, base)
    if hashlib.sha256(data).hexdigest() != sha:
        raise CommunityError(tr("Checksum mismatch for {path}: file refused", path=rel))
    return data


def install(entry, with_extras=False, base=None):
    """Télécharge le YAML (et, si demandé, le mod) d'une entrée ; renvoie le chemin du YAML installé.

    Le YAML est vérifié (empreinte puis `load_defs`) AVANT d'être écrit, et écrit par
    remplacement atomique : en cas d'échec, la version déjà installée reste intacte."""
    data = _verified(entry["yaml"], entry["sha256"], base)
    try:
        tracker.load_defs(yaml.safe_load(data.decode("utf-8")))
    except (ValueError, yaml.YAMLError, UnicodeDecodeError, TypeError, KeyError) as e:
        raise CommunityError(tr("Invalid achievements file in the repository: {e}", e=e))
    dest = install_dir() / entry["id"]
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / pathlib.PurePosixPath(entry["yaml"]).name
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    if with_extras:
        for ex in entry.get("extras", []):
            blob = _verified(ex["path"], ex["sha256"], base)
            (dest / pathlib.PurePosixPath(ex["path"]).name).write_bytes(blob)
    m = installed()
    m[entry["id"]] = {"version": entry.get("version", ""), "sha256": entry["sha256"],
                      "yaml": str(target), "installed": int(time.time())}
    _save_manifest(m)
    return target


def version_key(v):
    """Clé de tri d'une version (« 1.10 » > « 1.9 », « 2.0-beta » < « 2.0 », « 1.0 » = « 1 ») ; '' est la plus ancienne."""
    parts = []
    for tok in re.findall(r"\d+|[A-Za-z]+", str(v or "")):
        if not tok.isdigit():
            while parts and parts[-1] == (1, 0, ""):
                parts.pop()
            parts.append((0, 0, tok.lower()))
        else:
            parts.append((1, int(tok), ""))
    while parts and parts[-1] == (1, 0, ""):
        parts.pop()
    return parts + [(1, 0, "")]                        # fin : « 2.0 » passe devant « 2.0-beta »


def update_status(entry, have=None):
    """État d'un fichier installé face à l'index : « absent » (pas installé), « current », « new » (version
    plus récente), « older » (le dépôt est revenu en arrière) ou « changed » (même version, contenu modifié :
    correction sans changement de numéro)."""
    have = installed() if have is None else have
    mine = have.get(entry["id"])
    if mine is None:
        return "absent"
    if mine["sha256"] == entry["sha256"]:
        return "current"
    a, b = version_key(mine.get("version")), version_key(entry.get("version"))
    return "new" if b > a else "older" if b < a else "changed"


def outdated(index):
    """Entrées installées dont l'empreinte de l'index diffère de celle installée, hors retour en arrière du
    dépôt (« older »)."""
    have = installed()
    return [e for e in index if update_status(e, have) in ("new", "changed")]


def uninstall(entry_id):
    m = installed()
    if entry_id not in m:
        return False
    shutil.rmtree(install_dir() / entry_id, ignore_errors=True)
    del m[entry_id]
    _save_manifest(m)
    return True


# ---------- construction de l'index (utilisé par tools/build_index.py) ----------

def entry_for(folder, root):
    """Entrée d'index d'un dossier `achievements/<id>/` ; ValueError s'il est invalide."""
    folder = pathlib.Path(folder)
    yamls = sorted(folder.glob("*.yaml")) + sorted(folder.glob("*.yml"))
    if len(yamls) != 1:
        raise ValueError(f"{folder.name}: un seul fichier .yaml attendu, trouvé {len(yamls)}")
    y = yamls[0]
    data = tracker.read_tracker_file(y)
    defs = tracker.load_defs(data)
    head = rules.parse_header(data)
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    rel = lambda p: p.relative_to(root).as_posix()
    extras = [{"path": rel(p), "sha256": sha(p)} for p in sorted(folder.iterdir())
              if p.is_file() and p != y and p.name.lower() not in ("readme.md", "readme")]
    e = {"id": folder.name, "name": head.get("name") or folder.name,
         "aliases": head.get("aliases", []), "author": head.get("author", ""),
         "version": head.get("version", ""), "language": head.get("language", ""),
         "description": head.get("description", ""), "log": head.get("log", ""),
         "mod": head.get("mod", ""), "url": head.get("url", ""),
         "count": len(defs), "hidden": sum(1 for d in defs if d["hidden"]),
         "yaml": rel(y), "sha256": sha(y), "extras": extras}
    if "steam_appid" in head:
        e["steam_appid"] = head["steam_appid"]
    return e, rules.lint(data)


def build_index(root):
    """(index, avertissements) pour tous les dossiers de `root`. Lève ValueError au premier fichier invalide."""
    root = pathlib.Path(root)
    games, warnings = [], []
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        entry, warn = entry_for(folder, root)
        games.append(entry)
        warnings += [f"{folder.name}: {w}" for w in warn]
    return {"schema": SCHEMA, "games": games}, warnings


def index_json(index):
    return json.dumps(index, indent=1, ensure_ascii=False, sort_keys=True) + "\n"


# ---------- emplacement du log d'un jeu ----------
# `log_paths:` (bloc `game:` du YAML) liste des chemins candidats, du plus probable au
# moins probable. Jetons : `~` (dossier personnel), `{game}` (dossier d'installation du
# jeu), `{prefix}` (préfixe Wine du jeu : Proton, Heroic, ~/.wine) ; `*` et `**` sont
# permis. Le premier candidat qui existe l'emporte (le plus récent si un motif en
# trouve plusieurs) ; sinon le premier chemin entièrement connu — un mod qui n'a pas
# encore écrit son log a tout de même son chemin prérempli.

def game_dirs(g):
    """Dossiers d'installation connus du jeu (Steam, Heroic, Lutris, itch), sans doublon."""
    from .launch import motifs_jeu   # import tardif : launch tire beaucoup de modules
    out = []
    try:
        motifs = motifs_jeu(g)
    except Exception:                 # source inconnue ou base illisible : rien de deviné
        motifs = []
    for m in motifs:
        p = pathlib.Path(m)
        d = p if p.is_dir() else p.parent if p.suffix and p.parent.is_dir() else None
        if d is not None and str(d) not in map(str, out):
            out.append(d)
    return out


def wine_prefixes(g):
    """Préfixes Wine où le jeu peut écrire : Proton (Steam), Heroic (GamesConfig), ~/.wine."""
    from . import platform
    from .steam import steam_libraries
    out = []
    src, ext = g["source"], str(g["ext_id"])
    if src == "steam" and ext.isdigit():
        out += [lib / "compatdata" / ext / "pfx" for lib in steam_libraries()]
    if src == "heroic":
        for d in platform.heroic_dirs():
            try:
                cfg = json.loads((d / "GamesConfig" / f"{ext}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            pfx = (cfg.get(ext) or {}).get("winePrefix") if isinstance(cfg, dict) else None
            if isinstance(pfx, str) and pfx:
                p = pathlib.Path(pfx).expanduser()
                out.append(p / "pfx" if (p / "pfx").is_dir() else p)
    out.append(pathlib.Path.home() / ".wine")
    return [p for p in out if p.is_dir()]


def _expand(candidate, g):
    """[(sorte, [chemins])] d'un candidat : « glob » (motif, du plus récent au plus ancien)
    ou « path » (chemin exact) ; [] si un jeton n'a pas de valeur pour ce jeu."""
    texts = [candidate]
    for token, values in (("{game}", game_dirs), ("{prefix}", wine_prefixes)):
        if any(token in t for t in texts):
            vals = values(g)
            if not vals:
                return []
            texts = [t.replace(token, str(v)) for t in texts for v in vals]
    out = []
    for t in texts:
        t = os.path.expanduser(t)
        if any(c in t for c in "*?["):
            hits = [pathlib.Path(h) for h in glob.glob(t, recursive=True)]
            hits.sort(key=lambda h: h.stat().st_mtime, reverse=True)
            out.append(("glob", hits))
        else:
            out.append(("path", [pathlib.Path(t)]))
    return out


def log_paths_of(yaml_path):
    """Candidats `log_paths` du bloc `game:` d'un YAML ([] s'il n'en a pas ou s'il est illisible)."""
    try:
        return rules.parse_header(tracker.read_tracker_file(yaml_path)).get("log_paths", [])
    except (OSError, ValueError):
        return []


def resolve_log(yaml_path, g):
    """Chemin du log à attacher pour ce jeu, ou None si le YAML ne permet pas de le trouver."""
    fallback = None                      # fichier pas encore écrit (jeu jamais lancé, mod neuf)
    for cand in log_paths_of(yaml_path):
        for kind, paths in _expand(cand, g):
            for p in paths:
                if p.is_file():
                    return p
            if kind == "path" and paths:
                p = paths[0]
                # un candidat dont le dossier existe (BepInEx déjà installé) passe devant
                if fallback is None or (p.parent.is_dir() and not fallback.parent.is_dir()):
                    fallback = p
    return fallback
