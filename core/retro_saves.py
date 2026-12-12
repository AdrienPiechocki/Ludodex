#!/usr/bin/env python3
"""retro_saves.py — versions des sauvegardes et états d'un jeu RetroArch, sans Ludusavi.

RetroArch nomme ses fichiers d'après la ROM (`<rom>.srm`, `.rtc`, `.state1`…) dans les dossiers de
`retroarch.cfg`, avec au besoin un sous-dossier par core. Une version est un `.zip` de ces fichiers, avec un
`manifest.json` : `{files: [{kind: save|state, rel, sha1}]}`, `rel` relatif au dossier configuré.
"""
import datetime, hashlib, json, os, pathlib, re, subprocess, zipfile

from . import platform
from .notes_backup import safe_name

# Extension courte (`.srm`, `.rtc`…), ou carte mémoire numérotée (`.1.mcr`). Pas `.3.srm` : ce serait la
# sauvegarde d'une autre ROM (`jeu-3.2` et `jeu-3.2.3`).
_SAVE = re.compile(r"(\.\d\.(mcr|mcd)|\.(?!state)[A-Za-z0-9]{2,5})")
_STATE = re.compile(r"\.state(\d*|\.auto)(\.png)?")
_ROMS = {".zip", ".7z", ".cue", ".bin", ".iso", ".chd", ".m3u", ".pbp", ".gb", ".gbc", ".gba", ".nds", ".nes",
         ".sfc", ".smc", ".n64", ".z64", ".v64", ".md", ".gen", ".sms", ".gg", ".pce", ".png", ".jpg", ".txt"}
_AUTO = re.compile(r"\.state\.auto(\.png)?$")


def _game(g):
    """(drapeau flatpak, fichier du core, contenu) d'après `ext_id` ; None s'il est illisible."""
    try:
        d = json.loads(g["ext_id"])
        return int(d["f"]), pathlib.Path(d["core"]), str(d["content"])
    except (ValueError, KeyError, TypeError):
        return None


def _stem(content):
    return pathlib.Path(content.split("#")[-1]).stem


def _base(flat):
    return next((b for f, b in platform.retro_dirs() if f == flat), None)


def _config(base):
    out = {}
    try:
        text = (base / "retroarch.cfg").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip()] = value.strip().strip('"')
    return out


def _info_dirs(flat, base, cfg):
    home = pathlib.Path.home()
    dirs = [base / "cores", base / "info"]
    path = cfg.get("libretro_info_path", "")
    if flat:   # le chemin de la configuration est celui du bac à sable de RetroArch
        app = "app/org.libretro.RetroArch/current/active/files/share/libretro/info"
        dirs += [home / ".local/share/flatpak" / app, pathlib.Path("/var/lib/flatpak") / app]
    else:
        dirs += [pathlib.Path(path).expanduser()] if path else []
        dirs += [pathlib.Path("/usr/share/libretro/info")]
    return dirs


def core_name(flat, core, base, cfg):
    """Nom du sous-dossier du core (`corename` de son fichier .info), ou None."""
    for d in _info_dirs(flat, base, cfg):
        try:
            text = (d / f"{core.stem}.info").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        m = re.search(r'^corename\s*=\s*"([^"]+)"', text, re.M)
        if m:
            return m.group(1)
    return None


def _root(cfg, base, content, kind):
    """Dossier racine des sauvegardes (`kind` = « save ») ou des états (« state »)."""
    rom = pathlib.Path(content.split("#")[0]).parent
    word = "savefile" if kind == "save" else "savestate"
    if cfg.get(f"{word}s_in_content_dir") == "true":
        return rom
    value = cfg.get(f"{word}_directory", "")
    if value == "default":
        return rom
    return pathlib.Path(value).expanduser() if value else base / f"{kind}s"


def _search_dirs(root, cfg, content, core, kind):
    """Les dossiers où chercher : la racine, les sous-dossiers par contenu puis par core. Sans nom de core
    connu, tous les sous-dossiers."""
    word = "savefiles" if kind == "save" else "savestates"
    bases = [root]
    if cfg.get(f"sort_{word}_by_content_enable") == "true":
        bases.append(root / pathlib.Path(content.split("#")[0]).parent.name)
    if core:
        return bases + [b / core for b in bases]
    subs = [d for b in bases if b.is_dir() for d in b.iterdir() if d.is_dir()]
    return bases + subs


def current_files(g):
    """{(kind, rel): chemin} des fichiers du jeu présents sur le disque."""
    game = _game(g)
    if not game:
        return {}
    flat, core_file, content = game
    base = _base(flat)
    if base is None:
        return {}
    cfg, stem = _config(base), _stem(content)
    core = core_name(flat, core_file, base, cfg)
    out = {}
    for kind, pattern in (("save", _SAVE), ("state", _STATE)):
        root = _root(cfg, base, content, kind)
        for d in _search_dirs(root, cfg, content, core, kind):
            if not d.is_dir():
                continue
            for f in d.iterdir():
                rest = f.name[len(stem):]
                if (f.name.startswith(stem) and pattern.fullmatch(rest) and f.suffix.lower() not in
                        (_ROMS - ({".png"} if kind == "state" else set())) and f.is_file()):
                    out[(kind, f.relative_to(root).as_posix())] = f
    return out


# ---------- versions ----------

def _folder(store, g):
    flat, core_file, content = _game(g)
    return store / "retroarch" / f"{safe_name(_stem(content), 'game')}@{core_file.stem}"


def _manifest(path):
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read("manifest.json"))


def versions(store, g):
    """[{id, when, size}], la plus récente d'abord."""
    if not _game(g):
        return []
    out = []
    for f in sorted(_folder(store, g).glob("backup-*.zip"), reverse=True):
        try:
            when = datetime.datetime.strptime(f.stem, "backup-%Y%m%dT%H%M%S%fZ")
        except ValueError:
            continue
        out.append({"id": f.stem, "when": int(when.replace(tzinfo=datetime.timezone.utc).timestamp()),
                    "size": f.stat().st_size})
    return out


def backup(store, g, keep):
    """Rend (résultat, octets copiés) : « new », « same », « missing » (fichiers disparus) ou « none »."""
    files = current_files(g)
    kept = versions(store, g)
    if not files:
        return ("missing" if kept else "none"), 0
    data = {key: path.read_bytes() for key, path in sorted(files.items())}
    entries = [{"kind": k, "rel": rel, "sha1": hashlib.sha1(blob).hexdigest()} for (k, rel), blob in data.items()]
    size = sum(len(b) for b in data.values())
    folder = _folder(store, g)
    if kept:
        try:
            if _manifest(folder / f"{kept[0]['id']}.zip")["files"] == entries:
                return "same", size
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            pass                                # dernière version illisible : en refaire une
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    final = folder / f"backup-{stamp}.zip"
    partial = final.with_suffix(".part")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
        for (kind, rel), blob in data.items():
            z.writestr(f"{kind}/{rel}", blob)
        z.writestr("manifest.json", json.dumps({"files": entries}))
    partial.replace(final)
    for old in versions(store, g)[keep:]:
        (folder / f"{old['id']}.zip").unlink(missing_ok=True)
    return "new", size


# Dans le Flatpak, le dossier de RetroArch est monté en LECTURE SEULE (voir le manifeste) : on écrit par l'hôte,
# comme pour les playlists.
_HOST_WRITE = ('mkdir -p -- "$(dirname -- "$1")" && cat > "$1.ludodex-part" && '
               'mv -f -- "$1.ludodex-part" "$1"')


def _host(argv, blob=None):
    try:
        r = subprocess.run(platform.host_argv(argv), input=blob, capture_output=True, timeout=60)
    except subprocess.SubprocessError as e:
        raise OSError(e) from e
    if r.returncode != 0:
        raise OSError(r.stderr.decode("utf-8", "replace").strip()[-300:] or f"code {r.returncode}")


def _write(target, blob):
    if platform.in_flatpak():
        return _host(["sh", "-c", _HOST_WRITE, "sh", str(target)], blob)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".ludodex-part")
    partial.write_bytes(blob)
    os.replace(partial, target)


def _remove(path):
    if platform.in_flatpak():
        return _host(["rm", "-f", "--", str(path)])
    path.unlink()


def restore(store, g, version):
    """Remet les fichiers de `version` ; rend le nombre d'octets écrits. Tout est lu et vérifié avant la
    première écriture. Un état automatique absent de la version est retiré : RetroArch le chargerait par-dessus
    la sauvegarde restaurée (l'appelant a copié l'état actuel)."""
    flat, _core, content = _game(g)
    base = _base(flat)
    cfg = _config(base)
    todo, size = [], 0
    with zipfile.ZipFile(_folder(store, g) / f"{version}.zip") as z:
        for e in json.loads(z.read("manifest.json"))["files"]:
            rel = pathlib.PurePosixPath(e["rel"])
            if e["kind"] not in ("save", "state") or rel.is_absolute() or ".." in rel.parts:
                raise ValueError(e["rel"])
            blob = z.read(f"{e['kind']}/{e['rel']}")
            if hashlib.sha1(blob).hexdigest() != e["sha1"]:
                raise ValueError(e["rel"])
            todo.append((e["kind"], e["rel"], blob))
            size += len(blob)
    wanted = {(kind, rel) for kind, rel, _ in todo}
    for key, path in current_files(g).items():
        if key not in wanted and _AUTO.search(path.name):
            _remove(path)
    for kind, rel, blob in todo:
        _write(_root(cfg, base, content, kind) / rel, blob)
    return size
