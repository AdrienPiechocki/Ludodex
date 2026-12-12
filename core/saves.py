#!/usr/bin/env python3
"""saves.py — versions des sauvegardes de parties : Ludusavi (dépendance optionnelle), ou `file_saves` pour
les jeux RetroArch et ceux dont le dossier de sauvegarde est indiqué à la main.

Ludusavi sait où chaque jeu range ses sauvegardes ; Ludodex ne fait que l'appeler. Les copies vont dans
`<données de Ludodex>/saves` (à part des sauvegardes que Ludusavi ferait de lui-même), `kept_limit` versions
par jeu.
La configuration de Ludusavi (dossiers des lanceurs, jeux ajoutés à la main) reste celle de l'utilisateur.
"""
import datetime, json, pathlib, subprocess, threading, zipfile

from i18n import tr

from . import file_saves, launch, platform, retro_saves
from .db import get_setting, set_setting
from .gog import gog_product_id

KEEP = 10                  # versions gardées par jeu, par défaut (réglage `saves_keep`)
KEEP_MIN, KEEP_MAX = 2, 100    # à 1, Ludusavi range la version autrement (« . »)
FLATPAK_APP = "com.github.mtkennerly.ludusavi"
TIMEOUT_SEC = 600          # premier appel : téléchargement de la liste des jeux ; grosses sauvegardes
SHRINK_RATIO = 0.5         # sous la moitié de la taille précédente : on prévient

_lock = threading.Lock()   # une seule copie ou restauration à la fois


class SaveError(Exception):
    pass


def backup_dir():
    return platform.data_dir() / "saves"


def command():
    """La commande Ludusavi de l'hôte (native, sinon Flatpak) ; None si elle n'est pas installée."""
    if launch.which_bin("ludusavi"):
        return ["ludusavi"]
    if launch.which_bin("flatpak"):
        try:
            if subprocess.run(platform.host_argv(["flatpak", "info", FLATPAK_APP]), stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=15).returncode == 0:
                return ["flatpak", "run", FLATPAK_APP]
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _run(args):
    """Appelle Ludusavi et rend `(code, réponse JSON)`. L'entrée standard est fermée : sans nom de jeu,
    Ludusavi les y attend et ne rendrait jamais la main."""
    cmd = command()
    if cmd is None:
        raise SaveError(tr("Ludusavi is not installed"))
    try:
        r = subprocess.run(platform.host_argv([*cmd, "--try-manifest-update", *args]), stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=TIMEOUT_SEC)
    except (OSError, subprocess.SubprocessError) as e:
        raise SaveError(tr("Ludusavi failed: {e}", e=e)) from e
    try:
        return r.returncode, json.loads(r.stdout)
    except ValueError:
        err = r.stderr.decode("utf-8", "replace").strip()[-300:]
        raise SaveError(tr("Ludusavi failed: {e}", e=err or r.returncode)) from None


def custom_dir(con, gid):
    return get_setting(con, f"saves_dir_{gid}")


def set_custom_dir(con, gid, path):
    """Dossier de sauvegarde indiqué à la main ('' : automatique). Refuse le dossier personnel, ses parents et
    tout dossier qui contient les copies de Ludodex."""
    path = path.strip()
    if path:
        p = pathlib.Path(path).expanduser()
        if not p.is_dir():
            raise SaveError(tr("Folder not found: {path}", path=p))
        real = p.resolve()
        if pathlib.Path.home().resolve().is_relative_to(real) or backup_dir().resolve().is_relative_to(real):
            raise SaveError(tr("This folder is too wide: choose the one that holds the saves only"))
        path = str(p.absolute())
    set_setting(con, f"saves_dir_{gid}", path)
    set_setting(con, f"saves_size_{gid}", "0")     # une autre origine : les tailles ne se comparent pas


def is_retro(g):
    return g["source"] == "retroarch"


def _source(con, g):
    """La source de fichiers du jeu (`file_saves`), ou None : c'est alors l'affaire de Ludusavi."""
    path = custom_dir(con, g["id"])
    if path:
        return file_saves.FolderSource(g, path)
    return retro_saves.source(g) if is_retro(g) else None


def available(con, g):
    """Vrai si les sauvegardes de CE jeu peuvent être copiées."""
    return bool(custom_dir(con, g["id"])) or is_retro(g) or command() is not None


def kept_limit(con):
    """Nombre de versions gardées par jeu."""
    try:
        n = int(get_setting(con, "saves_keep") or KEEP)
    except ValueError:
        return KEEP
    return min(max(n, KEEP_MIN), KEEP_MAX)


# ---------- nom du jeu ----------

def custom_name(con, gid):
    return get_setting(con, f"saves_name_{gid}")


def set_custom_name(con, gid, name):
    set_setting(con, f"saves_name_{gid}", name.strip())


def game_name(con, g):
    """Nom du jeu chez Ludusavi : celui saisi à la main, sinon cherché par identifiant de boutique puis par
    titre. None si Ludusavi ne le connaît pas."""
    name = custom_name(con, g["id"])
    if name:
        return name
    args = ["find", "--api", "--normalized"]
    if g["source"] == "steam" and str(g["ext_id"]).isdigit():
        args += ["--steam-id", str(g["ext_id"])]
    elif gog_product_id(g):
        args += ["--gog-id", gog_product_id(g)]
    code, data = _run([*args, "--", g["name"]])
    games = data.get("games") or {}
    return next(iter(games), None) if code == 0 else None


# ---------- versions ----------

def _size(path):
    try:
        if path.is_dir():
            return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        return path.stat().st_size
    except OSError:
        return 0


def _versions(name):
    code, data = _run(["backups", "--api", "--path", str(backup_dir()), "--", name])
    if code != 0:
        return []
    entry = (data.get("games") or {}).get(name) or {}
    folder = entry.get("backupPath", "")
    out = []
    for b in entry.get("backups", []):
        # Ludusavi écrit des nanosecondes : seules les secondes servent
        when = datetime.datetime.strptime(b["when"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        size = _size(platform.clean_path(folder) / b["name"]) if folder else 0
        out.append({"id": b["name"], "when": int(when.timestamp()), "size": size})
    return sorted(out, key=lambda v: v["when"], reverse=True)


def versions(con, g):
    """Versions gardées, la plus récente d'abord : [{id, when (epoch), size (octets)}]."""
    src = _source(con, g)
    if src:
        return file_saves.versions(backup_dir(), src)
    if is_retro(g):                     # `ext_id` illisible
        return []
    name = game_name(con, g)
    return _versions(name) if name else []


def _backup(con, g, name, keep):
    code, data = _run(["backup", "--api", "--force", "--no-cloud-sync", "--path", str(backup_dir()),
                       "--full-limit", str(keep), "--differential-limit", "0", "--", name])
    errors = data.get("errors") or {}
    if errors.get("unknownGames"):
        return "unknown"
    if code != 0 or errors:
        raise SaveError(tr("Ludusavi failed: {e}", e=", ".join(errors) or code))
    overall = data.get("overall") or {}
    if not overall.get("totalGames"):          # aucun fichier trouvé
        return "missing" if _versions(name) else "none"
    changed = overall.get("changedGames") or {}
    result = "new" if changed.get("new") or changed.get("different") else "same"
    return _check_size(con, g, result, overall.get("totalBytes", 0))


def _check_size(con, g, result, size):
    """Retient la taille copiée ; « shrunk » si elle a chuté."""
    before = int(get_setting(con, f"saves_size_{g['id']}") or 0)
    set_setting(con, f"saves_size_{g['id']}", str(size))
    return "shrunk" if size < before * SHRINK_RATIO else result


def _file_backup(con, g, src, keep):
    try:
        result, size = file_saves.backup(backup_dir(), src, keep)
    except OSError as e:
        raise SaveError(tr("Backup failed: {e}", e=e)) from e
    return _check_size(con, g, result, size) if result in ("new", "same") else result


def backup(con, g):
    """Copie les sauvegardes du jeu. Rend « new » (nouvelle version), « same » (rien n'a changé), « shrunk »
    (copiées, mais bien plus petites qu'avant), « missing » (disparues, les versions restent), « none »
    (aucune trouvée) ou « unknown » (jeu inconnu de Ludusavi)."""
    with _lock:
        src = _source(con, g)
        if src:
            return _file_backup(con, g, src, kept_limit(con))
        name = None if is_retro(g) else game_name(con, g)
        return _backup(con, g, name, kept_limit(con)) if name else "unknown"


def is_running(con, g):
    """Une session ouverte, ou un processus du dossier du jeu."""
    if con.execute("SELECT 1 FROM sessions WHERE game_id=? AND ended=0", (g["id"],)).fetchone():
        return True
    try:
        motifs = launch.motifs_jeu(g)
    except (OSError, ValueError):
        return False
    return bool(motifs and launch._pids_sous(motifs))


def restore(con, g, version):
    """Remet la version `version` en place, après avoir copié l'état actuel. Les fichiers créés depuis
    cette version restent sur le disque."""
    if is_running(con, g):
        raise SaveError(tr("The game is running (or its session is still open): close it first"))
    with _lock:
        src = _source(con, g)
        name = None if src or is_retro(g) else game_name(con, g)
        kept = file_saves.versions(backup_dir(), src) if src else _versions(name) if name else []
        if version not in [v["id"] for v in kept]:
            raise SaveError(tr("This version no longer exists"))
        # une place de plus : la copie de sécurité ne doit pas chasser la version qu'on restaure
        keep = min(max(kept_limit(con), len(kept)) + 1, 255)
        if src:
            _file_backup(con, g, src, keep)
            try:
                size = file_saves.restore(backup_dir(), src, version)
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
                raise SaveError(tr("Restore failed: {e}", e=e)) from e
            set_setting(con, f"saves_size_{g['id']}", str(size))
            return
        if _backup(con, g, name, keep) == "unknown":
            raise SaveError(tr("Unknown to Ludusavi"))
        code, data = _run(["restore", "--api", "--force", "--no-cloud-sync", "--path", str(backup_dir()),
                           "--backup", version, "--", name])
        overall = data.get("overall") or {}
        if code != 0 or data.get("errors") or not overall.get("totalGames"):
            raise SaveError(tr("Restore failed"))
        set_setting(con, f"saves_size_{g['id']}", str(overall.get("totalBytes", 0)))


# ---------- fin de session ----------

def auto_enabled(con):
    return get_setting(con, "saves_auto") != "0"


def after_session(con, sid):
    """Copie à la fin d'une session. Rend `(jeu, résultat)`, ou None si rien n'était à faire."""
    g = con.execute("SELECT g.* FROM games g JOIN sessions s ON s.game_id=g.id WHERE s.id=?", (sid,)).fetchone()
    if not g or not auto_enabled(con) or not available(con, g):
        return None
    return g, backup(con, g)


def message(result):
    """Le résultat d'une copie, en une phrase."""
    return {"new": tr("Save backed up"),
            "same": tr("Save unchanged since the last version"),
            "shrunk": tr("Warning: the save is much smaller than before. Older versions are kept."),
            "missing": tr("Warning: the save files have disappeared. Older versions are kept."),
            "none": tr("No save files found"),
            "unknown": tr("Unknown to Ludusavi")}[result]
