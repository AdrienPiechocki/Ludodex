"""speedrun_backup.py — export et import des speedruns en archive .zip.

L'archive contient un seul fichier, `speedrun.json` : pour chaque jeu, ses catégories (splits et
auto-splitter) et tous leurs runs. Les vidéos n'y sont pas, seulement leur chemin.

L'import ne détruit jamais rien. Le jeu est reconnu par sa plateforme et son identifiant, sinon par son
nom. Une catégorie de même nom avec les mêmes splits reçoit les runs qui lui manquent (importer deux
fois ne double rien) ; sinon elle est créée, sous « nom (2) » si le nom est pris.
"""
import json
import os
import re
import time
import zipfile

from i18n import tr

from . import live
from . import speedrun as SR

FILE = "speedrun.json"
FORMAT = "ludodex-speedrun"
VERSION = 1
MAX_BYTES = 50 * 1024 * 1024
VIDEO_EXTENSIONS = (".mp4", ".mkv", ".webm", ".mov")


def _short(path):
    """Chemin avec « ~ » à la place du dossier personnel : l'archive ne porte pas le nom de session."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


# ---------- export ----------
def collect(con):
    games = []
    rows = con.execute("SELECT id, name, source, ext_id FROM games WHERE id IN "
                       "(SELECT game_id FROM speedrun_categories) ORDER BY name COLLATE NOCASE, id").fetchall()
    for g in rows:
        cats = []
        for c in SR.categories(con, g["id"]):
            segs = SR.segments(con, c["id"])
            rank = {s["id"]: i for i, s in enumerate(segs)}
            runs = []
            for r in reversed(SR.runs(con, c["id"])):                 # du plus ancien au plus récent
                splits = []
                for s in con.execute("SELECT * FROM speedrun_splits WHERE run_id=? ORDER BY time_ms", (r["id"],)):
                    if s["segment_id"] not in rank:
                        continue
                    # `prev` : rang du split précédent ; -1 = le départ, null = un split supprimé depuis
                    prev = -1 if s["prev_segment_id"] == 0 else rank.get(s["prev_segment_id"])
                    splits.append({"split": rank[s["segment_id"]], "prev": prev,
                                   "time_ms": s["time_ms"], "segment_ms": s["segment_ms"]})
                splits.sort(key=lambda s: s["split"])
                runs.append({"started": r["started"], "total_ms": r["total_ms"], "video": _short(r["video"]),
                             "splits": splits})
            auto = {k: c[k] for k in SR.AUTO_FIELDS}
            auto["log_path"] = _short(auto["log_path"])
            cats.append({"name": c["name"], "auto": auto,
                         "timing": c["timing"], "wr_ms": c["wr_ms"],
                         "splits": [{"name": s["name"], "match": s["regex"], "group": s["grp"]} for s in segs],
                         "runs": runs})
        games.append({"name": g["name"], "source": g["source"], "ext_id": g["ext_id"], "categories": cats})
    return games


def _count(games):
    cats = [c for g in games for c in g["categories"]]
    return len(games), len(cats), sum(len(c["runs"]) for c in cats)


def backup(con, path, now=None):
    """Écrit l'archive ; rend (jeux, catégories, runs). Aucune catégorie : (0, 0, 0), rien n'est écrit."""
    games = collect(con)
    if games:
        data = {"format": FORMAT, "version": VERSION, "exported": int(now or time.time()), "games": games}
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(FILE, json.dumps(data, ensure_ascii=False, indent=1))
    return _count(games)


# ---------- import ----------
def read(path):
    """Les jeux d'une archive ; ValueError si ce n'est pas un export de speedruns."""
    wrong = tr("this is not a Ludodex speedrun export")
    try:
        with zipfile.ZipFile(path) as z:
            if z.getinfo(FILE).file_size > MAX_BYTES:
                raise ValueError(tr("the file is too large"))
            data = json.loads(z.read(FILE).decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(wrong) from e
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("games"), list):
        raise ValueError(wrong)
    if data.get("version") != VERSION:
        raise ValueError(tr("this export comes from a newer version of Ludodex"))
    return data["games"]


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < 2 ** 62:
        raise ValueError(tr("this is not a Ludodex speedrun export"))
    return v


def _find_game(con, g):
    r = con.execute("SELECT id FROM games WHERE source=? AND ext_id=?",
                    (str(g.get("source") or ""), str(g.get("ext_id") or ""))).fetchone()
    if r is None:
        name = str(g.get("name") or "").casefold()
        r = next((x for x in con.execute("SELECT id, name FROM games ORDER BY installed DESC, id")
                  if x["name"].casefold() == name), None)
    return None if r is None else r["id"]


def _base(name):
    return re.sub(r" \(\d+\)$", "", name)


def _category_for(con, gid, cat):
    """(id, [ids des splits]) de la catégorie qui recevra les runs ; elle est créée s'il le faut."""
    name = str(cat.get("name") or "Any%")
    splits = [(str(s.get("name") or ""), str(s.get("match") or "")) for s in cat["splits"]]
    existing = SR.categories(con, gid)
    for c in sorted(existing, key=lambda c: c["name"] != name):       # le nom exact d'abord
        segs = SR.segments(con, c["id"])
        if _base(c["name"]) == _base(name) and [s["name"] for s in segs] == [n for n, _m in splits]:
            return c["id"], [s["id"] for s in segs], False
    taken, new, n = {c["name"] for c in existing}, name, 2
    while new in taken:
        new, n = f"{name} ({n})", n + 1
    auto = cat.get("auto") if isinstance(cat.get("auto"), dict) else {}
    pos = max((c["position"] for c in existing), default=-1) + 1
    cid = con.execute(
        f"INSERT INTO speedrun_categories (game_id, name, position, {', '.join(SR.AUTO_FIELDS)}) "
        f"VALUES (?,?,?,{','.join('?' * len(SR.AUTO_FIELDS))})",
        (gid, new, pos, *(str(auto.get(k) or "") for k in SR.AUTO_FIELDS))).lastrowid
    timing = str(cat.get("timing") or "loadless")
    con.execute("UPDATE speedrun_categories SET timing=?, wr_ms=? WHERE id=?",
                (timing if timing in SR.TIMINGS else "loadless", _int(cat.get("wr_ms") or 0), cid))
    groups = [str(s.get("group") or "") for s in cat["splits"]]
    ids = [con.execute("INSERT INTO speedrun_segments (category_id, game_id, position, name, regex, grp) "
                       "VALUES (?,?,?,?,?,?)", (cid, gid, i, n, m, groups[i])).lastrowid
           for i, (n, m) in enumerate(splits)]
    return cid, ids, True


def _signature(started, total, times):
    return started, total, tuple(sorted(times))


def _video(path):
    """Le chemin d'une vidéo présente sur cette machine, sinon ''. Seul un fichier vidéo est retenu :
    l'application l'ouvre avec le programme par défaut."""
    full = os.path.expanduser(str(path or ""))
    return full if full.lower().endswith(VIDEO_EXTENSIONS) and os.path.isfile(full) else ""


def _add_runs(con, gid, cid, ids, runs):
    known = {_signature(r["started"], r["total_ms"], [s[0] for s in con.execute(
        "SELECT time_ms FROM speedrun_splits WHERE run_id=?", (r["id"],))]) for r in SR.runs(con, cid)}
    added = skipped = 0
    for run in runs:
        started, total = _int(run["started"]), _int(run["total_ms"])
        splits = {}
        for s in run["splits"]:
            i, prev, seg = _int(s["split"]), s.get("prev"), s.get("segment_ms")
            if i >= len(ids):
                raise ValueError(tr("this is not a Ludodex speedrun export"))
            # -1 : le départ (0 en base) ; split précédent disparu : -1, qui ne correspond à aucun
            prev_id = -1 if prev is None else 0 if prev == -1 else ids[prev] if _int(prev) < len(ids) else -1
            splits[i] = (ids[i], prev_id, _int(s["time_ms"]), None if seg is None else _int(seg))
        sig = _signature(started, total, [s[2] for s in splits.values()])
        if sig in known:
            skipped += 1
            continue
        known.add(sig)
        rid = con.execute("INSERT INTO speedrun_runs (category_id, game_id, started, total_ms, video) "
                          "VALUES (?,?,?,?,?)", (cid, gid, started, total, _video(run.get("video")))).lastrowid
        con.executemany("INSERT INTO speedrun_splits (run_id, segment_id, prev_segment_id, game_id, time_ms, "
                        "segment_ms) VALUES (?,?,?,?,?,?)",
                        [(rid, sid, prev, gid, t, seg) for sid, prev, t, seg in splits.values()])
        added += 1
    return added, skipped


def restore(con, path):
    """Importe un export ; rend {"runs", "skipped", "categories", "unknown"} : runs ajoutés, runs déjà
    présents, catégories créées, noms des jeux absents de la bibliothèque. ValueError si l'archive est
    invalide : rien n'est alors modifié."""
    games = read(path)
    added = skipped = created = 0
    unknown = []
    try:
        for g in games:
            gid = _find_game(con, g)
            if gid is None:
                unknown.append(str(g.get("name") or "?"))
                continue
            for cat in g["categories"]:
                cid, ids, new = _category_for(con, gid, cat)
                created += new
                a, s = _add_runs(con, gid, cid, ids, cat["runs"])
                added, skipped = added + a, skipped + s
        con.commit()
    except (KeyError, TypeError, AttributeError, IndexError) as e:
        con.rollback()
        raise ValueError(tr("this is not a Ludodex speedrun export")) from e
    except Exception:
        con.rollback()
        raise
    live.notify(con, "speedrun")
    return {"runs": added, "skipped": skipped, "categories": created, "unknown": unknown}
