"""notes_backup.py — sauvegarde des notes en archive .zip : un dossier par jeu, une note Markdown par fichier.

    Hades/Note 1.md
    Hades/Boss.md
    Celeste/Note 1.md

Toutes les notes non vides sont sauvegardées, quel que soit l'état du jeu (masqué, non installé, retiré).

La restauration (`restore`) ne détruit jamais rien : elle AJOUTE les notes de l'archive aux jeux de la
bibliothèque (un dossier = un jeu, reconnu par son nom). Une note identique à une note existante est
ignorée ; une note de même titre mais de texte différent est ajoutée sous « titre (sauvegarde) » ; un
dossier sans jeu correspondant est ignoré.
"""
import re
import zipfile

from i18n import tr

from .db import add_note, note_label, notes_of

_BAD = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
MAX_NAME = 80


def safe_name(name, fallback):
    """Nom utilisable comme dossier ou fichier sur tous les systèmes : sans caractère interdit, point ni
    espace en bout, ni nom réservé de Windows."""
    s = _BAD.sub("_", (name or "").strip()).strip(" .")[:MAX_NAME].rstrip(" .")
    if not s or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", s):
        return fallback if not s else "_" + s
    return s


def _unique(name, used):
    """`name`, ou `name (2)`… s'il est déjà pris (sans tenir compte de la casse : certains disques l'ignorent)."""
    base, n = name, 1
    while name.casefold() in used:
        n += 1
        name = f"{base} ({n})"
    used.add(name.casefold())
    return name


def collect(con):
    """[(dossier, [(fichier, texte)])] : un dossier par jeu ayant au moins une note non vide."""
    out, folders = [], set()
    for g in con.execute("SELECT id, name FROM games ORDER BY name COLLATE NOCASE, id"):
        notes = [(i, n) for i, n in enumerate(notes_of(con, g["id"])) if n["body"].strip()]
        if not notes:
            continue
        folder = _unique(safe_name(g["name"], f"game-{g['id']}"), folders)
        files, used = [], set()
        for i, n in notes:
            files.append((_unique(safe_name(note_label(n, i), f"note-{i + 1}"), used) + ".md", n["body"]))
        out.append((folder, files))
    return out


def backup(con, path):
    """Écrit l'archive ; rend (nombre de jeux, nombre de notes). Aucune note : (0, 0), rien n'est écrit."""
    data = collect(con)
    if not data:
        return 0, 0
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, files in data:
            for fname, body in files:
                z.writestr(f"{folder}/{fname}", body)
    return len(data), sum(len(f) for _d, f in data)


# ---------- restauration ----------
MAX_NOTE_BYTES = 5 * 1024 * 1024
MAX_ENTRIES = 50_000
_SUFFIX = re.compile(r"^(.*) \((\d+)\)$")


def _untitled(stem):
    """Vrai si le nom de fichier est celui d'une note sans titre (« Note 3 », dans la langue de la
    sauvegarde ou en anglais) : elle est restaurée sans titre."""
    pat = re.escape(tr("Note {n}", n=0)).replace("0", r"\d+")
    return bool(re.fullmatch(pat, stem) or re.fullmatch(r"Note \d+", stem))


def _game_index(con):
    """{nom de dossier sans casse: [id de jeu, …]} dans l'ordre de la sauvegarde (nom puis id)."""
    out = {}
    for g in con.execute("SELECT id, name FROM games ORDER BY name COLLATE NOCASE, id"):
        out.setdefault(safe_name(g["name"], f"game-{g['id']}").casefold(), []).append(g["id"])
    return out


def _find_game(index, folder):
    """Jeu d'un dossier : son nom exact ; « Nom (2) » désigne le 2e jeu de même nom, s'il existe."""
    ids = index.get(folder.casefold())
    if ids:
        return ids[0]
    m = _SUFFIX.match(folder)
    if m:
        ids = index.get(m[1].casefold())
        if ids and 2 <= int(m[2]) <= len(ids):
            return ids[int(m[2]) - 1]
    return None


def restore(con, path):
    """Restaure une sauvegarde ; rend {"added", "skipped", "games", "unknown"} : notes ajoutées, notes déjà
    présentes (identiques), jeux touchés, dossiers sans jeu correspondant. ValueError si ce n'est pas une
    archive valide."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ValueError(str(e)) from e
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError(tr("too many files"))
        index = _game_index(con)
        added = skipped = 0
        touched, unknown = set(), set()
        for info in infos:                       # ordre de l'archive = ordre des notes
            parts = info.filename.split("/")
            if info.is_dir() or len(parts) != 2 or not parts[0] or not parts[1].lower().endswith(".md") \
                    or info.file_size > MAX_NOTE_BYTES:
                continue
            folder, stem = parts[0], parts[1][:-3]
            gid = _find_game(index, folder)
            if gid is None:
                unknown.add(folder)
                continue
            body = z.read(info).decode("utf-8", "replace")
            if not body.strip():
                continue
            title = "" if _untitled(stem) else stem
            existing = notes_of(con, gid)
            if any(n["body"] == body for n in existing):
                skipped += 1
                continue
            taken = {note_label(n, i).casefold() for i, n in enumerate(existing)}
            label = title or stem
            if label.casefold() in taken:
                title = f"{label} ({tr('backup')})"
                n = 1
                while title.casefold() in taken:
                    n += 1
                    title = f"{label} ({tr('backup')} {n})"
            add_note(con, gid, title, body)
            added += 1
            touched.add(gid)
    return {"added": added, "skipped": skipped, "games": len(touched), "unknown": len(unknown)}
