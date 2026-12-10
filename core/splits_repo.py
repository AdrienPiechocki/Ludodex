#!/usr/bin/env python3
"""splits_repo.py — dépôt communautaire d'auto-splitters (dossier `speedrun/` du dépôt).

Même principe que les succès (`community`) : un dossier par jeu, `speedrun/<jeu>/`, avec un YAML
par catégorie, le mod qui écrit le log s'il y en a un, et `speedrun/index.json` généré par
`tools/build_index.py` (vérifié en CI). Rien n'est exécuté ; un fichier n'est installé qu'après
contrôle de son empreinte et de sa validité.

Source : `LUDODEX_SPLITS_REPO` (URL du dossier `speedrun/`, ou chemin local), sinon GitHub."""
import hashlib
import os
import pathlib

from i18n import tr

from . import community, rules, speedrun
from .community import CommunityError, match_game, search   # même recherche que pour les succès
from .platform import data_dir

DEFAULT_SOURCE = "https://raw.githubusercontent.com/AdrienPiechocki/Ludodex/main/speedrun/"


def source():
    return os.environ.get("LUDODEX_SPLITS_REPO", "").strip() or DEFAULT_SOURCE


def install_dir():
    return data_dir() / "speedrun"


def load_index(base=None):
    """[{id, name (le jeu), category, aliases, count, auto, yaml, sha256, extras, achievements_pack, …}]"""
    return community.load_index(base or source())


def _local(rel):
    """Destination locale d'un fichier du dépôt : <dossier>/<jeu>/<fichier>, jamais ailleurs."""
    p = pathlib.PurePosixPath(rel)
    if len(p.parts) != 2 or ".." in p.parts or p.is_absolute():
        raise CommunityError(tr("Community index unreadable or from a newer Ludodex"))
    return install_dir() / p.parts[0] / p.parts[1]


def install(entry, base=None):
    """Télécharge et vérifie le YAML ; renvoie son chemin (à passer à `speedrun.import_preset`)."""
    base = base or source()
    target = _local(entry["yaml"])
    data = community._verified(entry["yaml"], entry["sha256"], base)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    tmp.write_bytes(data)
    try:
        speedrun.read_preset(tmp)
    except (OSError, ValueError) as e:
        tmp.unlink(missing_ok=True)
        raise CommunityError(tr("Invalid auto-splitter in the repository: {e}", e=e))
    tmp.replace(target)
    return target


def has_mod(entry):
    return bool(entry.get("achievements_pack") or entry.get("extras"))


def install_mod(entry, base=None, achievements_base=None):
    """Télécharge le mod qui écrit le log ; renvoie le dossier où il est. `achievements_pack` : le
    mod est celui d'un pack de succès, pris dans leur dépôt (il n'est pas recopié ici)."""
    pack = entry.get("achievements_pack")
    if pack:
        found = next((e for e in community.load_index(achievements_base) if e["id"] == pack), None)
        if found is None:
            raise CommunityError(tr("The mod's pack “{id}” is not in the achievements repository", id=pack))
        return community.install(found, with_extras=True, base=achievements_base).parent
    base = base or source()
    folder = _local(entry["yaml"]).parent
    folder.mkdir(parents=True, exist_ok=True)
    for ex in entry.get("extras", []):
        target = _local(ex["path"])
        target.write_bytes(community._verified(ex["path"], ex["sha256"], base))
    return folder


# ---------- construction de l'index (tools/build_index.py) ----------
def entries_for(folder, root):
    """Entrées d'index d'un dossier `speedrun/<jeu>/` (une par YAML) ; ValueError s'il est invalide."""
    folder = pathlib.Path(folder)
    yamls = sorted([*folder.glob("*.yaml"), *folder.glob("*.yml")])
    if not yamls:
        raise ValueError(f"{folder.name}: aucun fichier .yaml")
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    rel = lambda p: p.relative_to(root).as_posix()
    extras = [{"path": rel(p), "sha256": sha(p)} for p in sorted(folder.iterdir())
              if p.is_file() and p not in yamls and p.name.lower() not in ("readme.md", "readme")]
    out = []
    for y in yamls:
        try:
            preset = speedrun.read_preset(y)
            raw = speedrun.read_yaml(y)
        except ValueError as e:
            raise ValueError(f"{folder.name}/{y.name}: {e}") from e
        head = rules.parse_header(raw)
        if not head.get("name"):
            raise ValueError(f"{folder.name}/{y.name}: « game: name: » manque")
        game = raw["game"]
        e = {"id": f"{folder.name}/{y.stem}", "name": head["name"], "category": preset["name"],
             "aliases": head.get("aliases", []), "author": head.get("author", ""),
             "version": head.get("version", ""), "description": head.get("description", ""),
             "mod": head.get("mod", ""), "achievements_pack": str(game.get("achievements_pack") or ""),
             "count": len(preset["splits"]), "auto": sum(1 for _n, m in preset["splits"] if m),
             "yaml": rel(y), "sha256": sha(y), "extras": extras}
        if "steam_appid" in head:
            e["steam_appid"] = head["steam_appid"]
        out.append(e)
    return out


def build_index(root):
    root = pathlib.Path(root)
    games = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        games += entries_for(folder, root)
    return {"schema": community.SCHEMA, "games": games}
