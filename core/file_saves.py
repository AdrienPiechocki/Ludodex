#!/usr/bin/env python3
"""file_saves.py — versions de sauvegardes que Ludodex copie lui-même (jeux RetroArch, dossier choisi à la main).

Une version est un `.zip` des fichiers, avec un `manifest.json` : `{files: [{kind, rel, sha1}]}`. Une « source »
dit quels fichiers copier et où les remettre :

    folder          chemin de ses versions sous `saves/` (pathlib relatif)
    files()         {(kind, rel): chemin} des fichiers présents
    target(kind, rel)  où remettre ce fichier (ValueError si `kind` est inconnu)
    stale(chemin)   fichier à retirer s'il est absent de la version restaurée

Les fichiers sont lus par morceaux : un dossier de sauvegardes peut peser des centaines de Mo.
"""
import datetime, hashlib, json, os, pathlib, shutil, subprocess, zipfile

from . import platform
from .notes_backup import safe_name

PART = ".ludodex-part"
_CHUNK = 1 << 20


class FolderSource:
    """Tout le contenu d'un dossier."""

    def __init__(self, g, path):
        self.path = pathlib.Path(path)
        ext = str(g["ext_id"])
        key = hashlib.sha1(ext.encode()).hexdigest()[:8]
        self.folder = pathlib.Path("folders") / f"{g['source']}-{safe_name(ext, 'game')[:40]}-{key}"

    def files(self):
        if not self.path.is_dir():
            return {}
        return {("dir", f.relative_to(self.path).as_posix()): f for f in self.path.rglob("*")
                if f.is_file() and not f.name.endswith(PART)}

    def target(self, kind, rel):
        if kind != "dir":
            raise ValueError(kind)
        return self.path / rel

    def stale(self, path):
        return False


# ---------- versions ----------

def _digest(stream):
    h = hashlib.sha1()
    while chunk := stream.read(_CHUNK):
        h.update(chunk)
    return h.hexdigest()


def versions(store, src):
    """[{id, when, size}], la plus récente d'abord."""
    out = []
    for f in sorted((store / src.folder).glob("backup-*.zip"), reverse=True):
        try:
            when = datetime.datetime.strptime(f.stem, "backup-%Y%m%dT%H%M%S%fZ")
        except ValueError:
            continue
        out.append({"id": f.stem, "when": int(when.replace(tzinfo=datetime.timezone.utc).timestamp()),
                    "size": f.stat().st_size})
    return out


def backup(store, src, keep):
    """Rend (résultat, octets copiés) : « new », « same », « missing » (fichiers disparus) ou « none »."""
    files = sorted(src.files().items())
    kept = versions(store, src)
    if not files:
        return ("missing" if kept else "none"), 0
    entries, size = [], 0
    for (kind, rel), path in files:
        with open(path, "rb") as f:
            entries.append({"kind": kind, "rel": rel, "sha1": _digest(f)})
        size += path.stat().st_size
    folder = store / src.folder
    if kept:
        try:
            with zipfile.ZipFile(folder / f"{kept[0]['id']}.zip") as z:
                if json.loads(z.read("manifest.json"))["files"] == entries:
                    return "same", size
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            pass                                # dernière version illisible : en refaire une
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    final = folder / f"backup-{stamp}.zip"
    partial = final.with_suffix(".part")
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            for (kind, rel), path in files:
                z.write(path, f"{kind}/{rel}")
            z.writestr("manifest.json", json.dumps({"files": entries}))
        partial.replace(final)
    finally:
        partial.unlink(missing_ok=True)
    for old in versions(store, src)[keep:]:
        (folder / f"{old['id']}.zip").unlink(missing_ok=True)
    return "new", size


# ---------- écriture des fichiers du jeu ----------

# Dans le Flatpak, certains dossiers sont montés en LECTURE SEULE (RetroArch, voir le manifeste) : on écrit par
# l'hôte, comme pour les playlists.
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
    partial = target.with_name(target.name + PART)
    partial.write_bytes(blob)
    os.replace(partial, target)


def _remove(path):
    if platform.in_flatpak():
        return _host(["rm", "-f", "--", str(path)])
    path.unlink()


def restore(store, src, version):
    """Remet les fichiers de `version` ; rend le nombre d'octets écrits. Tout est lu et vérifié avant la
    première écriture ; les fichiers créés depuis restent, sauf ceux que la source juge gênants (`stale`)."""
    with zipfile.ZipFile(store / src.folder / f"{version}.zip") as z:
        entries = json.loads(z.read("manifest.json"))["files"]
        todo, size = [], 0
        for e in entries:
            rel = pathlib.PurePosixPath(e["rel"])
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(e["rel"])
            member = f"{e['kind']}/{e['rel']}"
            with z.open(member) as f:
                if _digest(f) != e["sha1"]:
                    raise ValueError(e["rel"])
            todo.append((member, src.target(e["kind"], e["rel"])))
            size += z.getinfo(member).file_size
        wanted = {(e["kind"], e["rel"]) for e in entries}
        for key, path in src.files().items():
            if key not in wanted and src.stale(path):
                _remove(path)
        for member, target in todo:
            _write(target, z.read(member))      # un fichier à la fois en mémoire
    return size
