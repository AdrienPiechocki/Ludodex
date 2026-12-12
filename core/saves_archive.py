#!/usr/bin/env python3
"""saves_archive.py — export et import de toutes les versions de sauvegardes en un `.zip`.

L'archive reprend le dossier `saves/` (voir `saves.backup_dir`) : `saves/<jeu>/mapping.yaml` et ses versions
(Ludusavi), `saves/{retroarch,folders}/<jeu>/backup-*.zip` (copies de Ludodex). L'import AJOUTE les versions absentes ; il
n'écrase ni ne supprime rien.
"""
import json, pathlib, re, shutil, zipfile

import yaml

from . import saves

MARKER = "ludodex-saves.json"
_VERSION = re.compile(r"backup-\d{8}T\d{12}Z\.zip")
_FILES = ("retroarch", "folders")     # copies faites par Ludodex (`file_saves`)


def export(path):
    """Écrit l'archive ; rend (jeux, versions). Aucune version : (0, 0), rien n'est écrit."""
    root, path = saves.backup_dir(), pathlib.Path(path)
    with saves._lock:
        files, games, versions = [], 0, 0
        for folder in sorted(f for kind in _FILES for f in root.glob(f"{kind}/*")):
            kept = [f for f in sorted(folder.iterdir()) if _VERSION.fullmatch(f.name)]
            files += kept
            games, versions = games + bool(kept), versions + len(kept)
        for mapping in sorted(root.glob("*/mapping.yaml")):
            kept = _mapping(mapping.read_text(encoding="utf-8"))["backups"]
            files += [f for f in sorted(mapping.parent.rglob("*")) if f.is_file()]
            games, versions = games + bool(kept), versions + len(kept)
        if not versions:
            return 0, 0
        partial = path.with_name(path.name + ".part")
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
                z.writestr(MARKER, json.dumps({"format": 1}))
                for f in files:
                    z.write(f, f"saves/{f.relative_to(root).as_posix()}")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
    return games, versions


def _mapping(text):
    """Le `mapping.yaml` d'un jeu chez Ludusavi ; ValueError s'il n'en est pas un."""
    try:
        data = yaml.safe_load(text)
        if not isinstance(data["name"], str) or not all(isinstance(b["name"], str) for b in data["backups"]):
            raise ValueError("mapping.yaml")
    except (yaml.YAMLError, KeyError, TypeError) as e:
        raise ValueError("mapping.yaml") from e
    return data


def _members(z):
    """{(parties du chemin sous saves/): membre} ; un chemin qui sortirait du dossier fait refuser l'archive."""
    out = {}
    for info in z.infolist():
        if info.is_dir() or info.filename == MARKER:
            continue
        parts = tuple(info.filename.split("/"))
        if parts[0] != "saves" or len(parts) < 3 or any(p in ("", ".", "..") for p in parts):
            raise ValueError(info.filename)
        out[parts[1:]] = info
    return out


def _extract(z, info, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    with z.open(info) as src, open(partial, "wb") as dst:
        shutil.copyfileobj(src, dst)
    partial.replace(target)


def restore_archive(path):
    """Ajoute les versions de l'archive. Rend {added, present, ignored, games} : versions ajoutées, déjà là,
    écartées (dossier incompatible), et jeux complétés. ValueError si ce n'est pas une archive Ludodex."""
    root = saves.backup_dir()
    r = {"added": 0, "present": 0, "ignored": 0, "games": 0}
    try:
        with zipfile.ZipFile(path) as z, saves._lock:
            if MARKER not in z.namelist():
                raise ValueError(MARKER)
            members = _members(z)
            # tous les mapping.yaml sont lus avant la première écriture : une archive abîmée ne laisse rien
            mappings = {key[0]: _mapping(z.read(info).decode("utf-8")) for key, info in members.items()
                        if len(key) == 2 and key[1] == "mapping.yaml" and key[0] not in _FILES}
            touched = set()
            for key, info in members.items():
                if len(key) != 3 or key[0] not in _FILES or not _VERSION.fullmatch(key[2]):
                    continue
                target = root.joinpath(*key)
                if target.exists():
                    r["present"] += 1
                else:
                    _extract(z, info, target)
                    r["added"] += 1
                    touched.add(key[:2])
            for folder, theirs in mappings.items():
                _merge(z, root, folder, theirs, members, r, touched)
            r["games"] = len(touched)
    except zipfile.BadZipFile as e:
        raise ValueError(e) from e
    return r


def _merge(z, root, folder, theirs, members, r, touched):
    target = root / folder
    mine_of = {key[1:]: info for key, info in members.items() if key[0] == folder}
    if not target.exists():                       # jeu inconnu ici : son dossier est repris tel quel
        staging = root.parent / "saves-import.tmp"
        shutil.rmtree(staging, ignore_errors=True)
        for key, info in mine_of.items():
            _extract(z, info, staging.joinpath(*key))
        root.mkdir(parents=True, exist_ok=True)
        staging.rename(target)
        r["added"] += len(theirs["backups"])
        touched.add(folder)
        return
    try:
        mine = _mapping((target / "mapping.yaml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        mine = None
    drives, other = (mine or {}).get("drives") or {}, theirs.get("drives") or {}
    if (mine is None or mine["name"] != theirs["name"]
            or any(drives.get(k, v) != v for k, v in other.items())):
        r["ignored"] += len(theirs["backups"])
        return
    names = {b["name"] for b in mine["backups"]}
    added = []
    for b in theirs["backups"]:
        name = b["name"]
        if name in names:
            r["present"] += 1
            continue
        files = {key: info for key, info in mine_of.items() if key[0] == name}   # dossier ou zip
        if not files or name == "mapping.yaml" or (target / name).exists():
            r["ignored"] += 1
            continue
        for key, info in files.items():
            _extract(z, info, target.joinpath(*key))
        added.append(b)
    if added:
        mine["drives"] = {**other, **drives}
        mine["backups"] = sorted(mine["backups"] + added, key=lambda b: str(b.get("when", "")))
        partial = target / "mapping.yaml.part"
        partial.write_text(yaml.safe_dump(mine, sort_keys=False, allow_unicode=True), encoding="utf-8")
        partial.replace(target / "mapping.yaml")
        r["added"] += len(added)
        touched.add(folder)
