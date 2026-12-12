#!/usr/bin/env python3
"""retro_saves.py — quels fichiers sont les sauvegardes et états d'un jeu RetroArch.

RetroArch nomme ses fichiers d'après la ROM (`<rom>.srm`, `.rtc`, `.state1`…) dans les dossiers de
`retroarch.cfg`, avec au besoin un sous-dossier par core. 
Les versions elles-mêmes sont l'affaire de `file_saves`.
"""
import json, pathlib, re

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


class RetroSource:
    """Les fichiers d'un jeu RetroArch (voir `file_saves`)."""

    def __init__(self, g):
        self.g = g
        flat, core_file, content = _game(g)
        self.folder = pathlib.Path("retroarch") / f"{safe_name(_stem(content), 'game')}@{core_file.stem}"

    def files(self):
        return current_files(self.g)

    def target(self, kind, rel):
        if kind not in ("save", "state"):
            raise ValueError(kind)
        flat, _core, content = _game(self.g)
        base = _base(flat)
        return _root(_config(base), base, content, kind) / rel

    def stale(self, path):
        """Un état automatique absent de la version : RetroArch le chargerait par-dessus la sauvegarde
        restaurée (l'état actuel a été copié avant)."""
        return bool(_AUTO.search(path.name))


def source(g):
    """La source du jeu ; None si son `ext_id` est illisible."""
    return RetroSource(g) if _game(g) else None
