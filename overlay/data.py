"""data.py — lectures de la base Ludodex utiles à l'overlay (sans GTK, testables).

L'overlay ne scanne rien lui-même : l'application principale relit déjà les logs
toutes les 5 s et écrit les succès en base. L'overlay observe seulement ces tables."""
from core import tracker

TROPHY = "🏆"


def game(con, gid):
    return con.execute("SELECT id, name FROM games WHERE id=?", (gid,)).fetchone()


def open_session(con, gid):
    """(id, début) de la session ouverte du jeu, ou None."""
    r = con.execute("SELECT id, started FROM sessions WHERE game_id=? AND ended=0 "
                    "ORDER BY started DESC, id DESC LIMIT 1", (gid,)).fetchone()
    return (r["id"], r["started"]) if r else None


def session_is_open(con, sid):
    return con.execute("SELECT 1 FROM sessions WHERE id=? AND ended=0", (sid,)).fetchone() is not None


def unlocked(con, gid):
    """{(source, id): {title, description, icon}} des succès acquis, trois sources
    confondues (suivi YAML, RetroAchievements, Steam)."""
    out = {}
    defs = {}
    cfg = tracker.tracker_paths(con, gid)
    if cfg:
        defs = {d["id"]: d for d in (tracker._cached_defs(cfg[0]) or [])}
    for r in con.execute("SELECT ach_id FROM achievements WHERE game_id=? AND unlocked_at>0", (gid,)):
        d = defs.get(r["ach_id"], {})
        out[("log", r["ach_id"])] = {"title": d.get("name") or r["ach_id"],
                                     "description": d.get("description") or "",
                                     "icon": d.get("icon") or TROPHY}
    for src, table, col in (("ra", "ra_achievements", "earned_at"),
                            ("steam", "steam_achievements", "earned_at"),
                            ("gog", "gog_achievements", "earned_at")):
        for r in con.execute(f"SELECT ach_id, title, description FROM {table} "
                             f"WHERE game_id=? AND {col}>0", (gid,)):
            out[(src, r["ach_id"])] = {"title": r["title"] or r["ach_id"],
                                       "description": r["description"] or "", "icon": TROPHY}
    return out


def achievement_list(con, gid):
    """Tous les succès du jeu (verrouillés compris), trois sources confondues, lus EN BASE
    seulement (aucun scan de log). Chaque entrée : {title, description, icon, done,
    unlocked_at, progress, target, hidden, points}. Ordre : YAML, puis RA, puis Steam ;
    sources RA/Steam coupées dans les réglages = absentes (comme dans l'application)."""
    from core import ra, steam, gog
    out = []
    cfg = tracker.tracker_paths(con, gid)
    defs = (tracker._cached_defs(cfg[0]) or []) if cfg else []
    if defs:
        rows = {r["ach_id"]: r for r in con.execute(
            "SELECT ach_id, count, unlocked_at FROM achievements WHERE game_id=?", (gid,))}
        for d in defs:
            r = rows.get(d["id"])
            at = r["unlocked_at"] if r else 0
            target = max(1, d["target"])
            out.append({"title": d["name"] or d["id"], "description": d["description"] or "",
                        "icon": d["icon"] or TROPHY, "done": bool(at), "unlocked_at": at,
                        "progress": target if at else min(r["count"] if r else 0, target),
                        "target": target, "hidden": bool(d["hidden"]), "points": None})
    if ra.ra_enabled(con):
        for a in ra.ra_achievements(con, gid):
            out.append({"title": a["title"] or a["ach_id"], "description": a["description"],
                        "icon": TROPHY, "done": bool(a["earned_at"]), "unlocked_at": a["earned_at"],
                        "progress": 0, "target": 1, "hidden": False, "points": a["points"]})
    for on, rows in ((steam.steam_enabled(con), steam.steam_achievements),
                     (gog.gog_enabled(con), gog.gog_achievements)):
        if not on:
            continue
        for a in rows(con, gid):
            out.append({"title": a["title"] or a["ach_id"], "description": a["description"],
                        "icon": TROPHY, "done": bool(a["earned_at"]), "unlocked_at": a["earned_at"],
                        "progress": 0, "target": 1, "hidden": bool(a["hidden"]), "points": None})
    return out


def list_summary(items):
    """(débloqués, total, fraction de complétion) — un compteur 3/5 compte pour 0,6,
    comme la barre de complétion de l'application (core.tracker.completion)."""
    total = len(items)
    done = sum(1 for a in items if a["done"])
    frac = sum(1.0 if a["done"] else a["progress"] / a["target"] for a in items) / total if total else 0.0
    return done, total, frac


def new_unlocks(known, current):
    """Succès présents dans `current` et absents de `known`, dans un ordre stable."""
    return [current[k] for k in sorted(current) if k not in known]


def motifs(con, gid):
    """Repères /proc du jeu (dossier d'installation…) — [] si inconnus (voir core.launch.motifs_jeu)."""
    from core import launch
    try:
        g = con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        return launch.motifs_jeu(g) if g else []
    except Exception:
        return []


def pids_of(patterns):
    """PIDs des processus portant l'un des repères (liste vide si inconnu ou illisible)."""
    from core import launch
    try:
        return set(launch._pids_sous(patterns) or ()) if patterns else set()
    except Exception:
        return set()
