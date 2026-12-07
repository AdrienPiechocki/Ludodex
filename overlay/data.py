"""data.py — lectures de la base Ludodex utiles à l'overlay (sans GTK, testables).

L'overlay ne scanne rien lui-même : l'application principale relit déjà les logs
toutes les 5 s et écrit les succès en base. L'overlay observe seulement ces tables."""
from core import tracker

TROPHY = "🏆"
RA_BADGE = "https://media.retroachievements.org/Badge/{}.png"


def icon_url(icon):
    """Adresse d'une icône de succès (Steam / GOG : URL ; RetroAchievements : nom de badge) ;
    '' si c'est un emoji (YAML) ou s'il n'y en a pas."""
    icon = (icon or "").strip()
    if icon.startswith(("http://", "https://")):
        return icon
    return RA_BADGE.format(icon) if icon.isdigit() else ""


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
                                     "icon": d.get("icon") or TROPHY, "icon_url": "", "points": None}
    for src, table, icon, points in (("ra", "ra_achievements", "badge", "points"),
                                     ("steam", "steam_achievements", "icon", "NULL"),
                                     ("gog", "gog_achievements", "icon", "NULL")):
        for r in con.execute(f"SELECT ach_id, title, description, {icon} AS icon, {points} AS points "
                             f"FROM {table} WHERE game_id=? AND earned_at>0", (gid,)):
            out[(src, r["ach_id"])] = {"title": r["title"] or r["ach_id"],
                                       "description": r["description"] or "", "icon": TROPHY,
                                       "icon_url": icon_url(r["icon"]), "points": r["points"] or None}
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
                        "target": target, "hidden": bool(d["hidden"]), "points": None,
                        "source": "log", "key": f"log:{d['id']}", "icon_url": ""})
    if ra.ra_enabled(con):
        for a in ra.ra_achievements(con, gid):
            out.append({"title": a["title"] or a["ach_id"], "description": a["description"],
                        "icon": TROPHY, "done": bool(a["earned_at"]), "unlocked_at": a["earned_at"],
                        "progress": 0, "target": 1, "hidden": False, "points": a["points"],
                        "source": "ra", "key": f"ra:{a['ach_id']}", "icon_url": icon_url(a["badge"])})
    for src, on, rows in (("steam", steam.steam_enabled(con), steam.steam_achievements),
                          ("gog", gog.gog_enabled(con), gog.gog_achievements)):
        if not on:
            continue
        for a in rows(con, gid):
            out.append({"title": a["title"] or a["ach_id"], "description": a["description"],
                        "icon": TROPHY, "done": bool(a["earned_at"]), "unlocked_at": a["earned_at"],
                        "progress": 0, "target": 1, "hidden": bool(a["hidden"]), "points": None,
                        "source": src, "key": f"{src}:{a['ach_id']}", "icon_url": icon_url(a["icon"])})
    return out


def sources_of(items):
    """Sources présentes dans la liste, dans l'ordre canonique (pour n'afficher que les filtres utiles)."""
    have = {a["source"] for a in items}
    return [s for s in ("log", "ra", "steam", "gog") if s in have]


def _frac(a):
    return 1.0 if a["done"] else a["progress"] / a["target"]


def sort_items(items, mode="origin"):
    """Copie triée : « recent » (derniers débloqués d'abord, puis les autres dans l'ordre d'origine),
    « progress » (verrouillés les plus avancés d'abord, débloqués à la fin), « points »
    (RetroAchievements, les plus chers d'abord). Tris stables : à égalité, l'ordre d'origine reste."""
    if mode == "recent":
        return sorted(items, key=lambda a: -(a["unlocked_at"] or 0) if a["done"] else 1)
    if mode == "progress":
        return sorted(items, key=lambda a: (a["done"], -_frac(a)))
    if mode == "points":
        return sorted(items, key=lambda a: -(a["points"] or 0))
    return list(items)


def visible_items(items, status="all", query="", source="all", reveal=False, revealed=()):
    """Succès affichés selon le filtre, la source et la recherche. `revealed` : clés des succès
    secrets révélés un par un ; un succès encore masqué ne se trouve QUE par son libellé
    générique (même règle que l'application : la recherche ne doit pas trahir un spoiler)."""
    out = []
    for a in items:
        if source != "all" and a["source"] != source:
            continue
        if tracker.filter_achievements([a], status, query, show_hidden=reveal or a["key"] in revealed):
            out.append(a)
    return out


def tracked_items(items, keys, auto=True, count=3):
    """Succès du widget « suivis » : ceux épinglés (dans l'ordre d'épinglage), sinon — si `auto` —
    les `count` verrouillés à compteur les plus avancés (progression > 0)."""
    by_key = {a["key"]: a for a in items}
    pinned = [by_key[k] for k in keys if k in by_key]
    if pinned or not auto:
        return pinned, False
    near = [a for a in items if not a["done"] and a["target"] > 1 and a["progress"] > 0]
    near.sort(key=lambda a: -_frac(a))
    return near[:count], True


# ---------- session précédente et captures (widget Rewind) ----------
def previous_session(con, gid, before):
    """Dernière session CLOSE du jeu commencée avant `before` : {id, started, ended, minutes} ou None."""
    r = con.execute("SELECT id, started, ended, minutes FROM sessions WHERE game_id=? AND ended>0 "
                    "AND started<? ORDER BY started DESC, id DESC LIMIT 1", (gid, before)).fetchone()
    return dict(r) if r else None


def captures_between(con, gid, start, end):
    """Captures du jeu prises entre `start` et `end` (epoch, inclus), les plus anciennes d'abord."""
    return [dict(r) for r in con.execute(
        "SELECT id, kind, path, created, label FROM captures WHERE game_id=? AND created BETWEEN ? AND ? "
        "ORDER BY created, id", (gid, start, end))]


def unlocks_between(con, gid, start, end):
    """Titres des succès débloqués entre `start` et `end`, toutes sources confondues, dans l'ordre."""
    found = []
    cfg = tracker.tracker_paths(con, gid)
    defs = {d["id"]: d for d in (tracker._cached_defs(cfg[0]) or [])} if cfg else {}
    for r in con.execute("SELECT ach_id, unlocked_at FROM achievements WHERE game_id=? "
                         "AND unlocked_at BETWEEN ? AND ?", (gid, start, end)):
        found.append((r["unlocked_at"], (defs.get(r["ach_id"]) or {}).get("name") or r["ach_id"]))
    for table in ("ra_achievements", "steam_achievements", "gog_achievements"):
        for r in con.execute(f"SELECT ach_id, title, earned_at FROM {table} WHERE game_id=? "
                             "AND earned_at BETWEEN ? AND ?", (gid, start, end)):
            found.append((r["earned_at"], r["title"] or r["ach_id"]))
    return [{"at": at, "title": t} for at, t in sorted(found)]


LINK_WINDOW_SEC = 300   # une capture automatique suit son succès de quelques secondes (détection + délai)


def link_unlocks(unlocks, captures):
    """Associe chaque succès à la capture qui le montre : une capture automatique porte le(s) titre(s)
    du succès dans son libellé et est prise peu après lui. Rend ([{at, title, capture|None}], autres
    captures) ; une capture n'est associée qu'à un lot de succès (ceux qu'elle nomme)."""
    linked, used = [], set()
    for u in unlocks:
        best = None
        for c in captures:
            names = [n.strip() for n in (c.get("label") or "").split(", ")]
            if u["title"] not in names and u["title"] != (c.get("label") or ""):
                continue
            delta = c["created"] - u["at"]
            if -60 <= delta <= LINK_WINDOW_SEC and (best is None or abs(delta) < abs(best["created"] - u["at"])):
                best = c
        if best is not None:
            used.add(id(best))
        linked.append({**u, "capture": best})
    return linked, [c for c in captures if id(c) not in used]


RECAP_MIN_MINUTES = 30     # sans rien d'autre à montrer, une session plus courte ne mérite pas de récap
EXCERPT_CHARS = 90


def note_excerpt(body, limit=EXCERPT_CHARS):
    """Première ligne utile d'une note (marques Markdown de tête retirées), tronquée à `limit`."""
    for line in (body or "").splitlines():
        line = line.strip().lstrip("#>-*+ ").strip()
        if line.startswith("[") and "]" in line[:4]:        # case à cocher « [ ] » / « [x] »
            line = line[line.index("]") + 1:].strip()
        if line:
            return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"
    return ""


def notes_between(con, gid, start, end):
    """Notes du jeu modifiées entre `start` et `end` : [{id, label, excerpt}], dans l'ordre des onglets."""
    from core.db import note_label
    out = []
    rows = con.execute("SELECT id, title, body, position, updated FROM game_notes WHERE game_id=? "
                       "ORDER BY position, id", (gid,)).fetchall()
    for i, r in enumerate(rows):
        if start <= (r["updated"] or 0) <= end and (r["body"] or "").strip():
            out.append({"id": r["id"], "label": note_label(dict(r), i), "excerpt": note_excerpt(r["body"])})
    return out


def progress_between(items, start, end):
    """Succès acquis avant `start` et à `end` (`items` : achievement_list) : {before, after, total}
    ou None sans succès. Un succès acquis APRÈS la session ne compte ni avant ni après."""
    if not items:
        return None
    done_at = [a["unlocked_at"] or 0 for a in items if a["done"]]
    return {"before": sum(1 for t in done_at if 0 < t < start),
            "after": sum(1 for t in done_at if 0 < t <= end), "total": len(items)}


def get_memo(con, sid):
    r = con.execute("SELECT memo FROM sessions WHERE id=?", (sid,)).fetchone()
    return (r["memo"] or "") if r else ""


def set_memo(con, sid, text):
    """Pense-bête de la session `sid` (« où j'en suis »), une ligne."""
    con.execute("UPDATE sessions SET memo=? WHERE id=?", (" ".join((text or "").split()), sid))
    con.commit()


def last_memo(con, gid, before):
    """Dernier pense-bête non vide d'une session close du jeu commencée avant `before` : {text, started} ou None."""
    r = con.execute("SELECT memo, started FROM sessions WHERE game_id=? AND ended>0 AND started<? "
                    "AND TRIM(memo) != '' ORDER BY started DESC, id DESC LIMIT 1", (gid, before)).fetchone()
    return {"text": r["memo"], "started": r["started"]} if r else None


def recap(con, gid, now, min_hours, exists=None, items=None):
    """Récap de la session précédente, ou None s'il n'est pas pertinent : il faut qu'au moins
    `min_hours` heures se soient écoulées depuis sa fin ET qu'il y ait quelque chose à montrer
    (captures encore présentes, succès, notes modifiées, pense-bête — ou une session assez longue).
    `items` : achievement_list du jeu (progression avant / après), lue ici si absente.
    {session, captures, unlocks, notes, memo, progress}."""
    import os
    exists = exists or os.path.exists
    prev = previous_session(con, gid, now)
    if prev is None or now - prev["ended"] < min_hours * 3600:
        return None
    start, end = prev["started"], prev["ended"]
    caps = [c for c in captures_between(con, gid, start, end + 60) if exists(c["path"])]
    unlocks = unlocks_between(con, gid, start, end)
    notes = notes_between(con, gid, start, end + 60)
    memo = last_memo(con, gid, now)
    minutes = prev["minutes"] or max(0, (end - start) // 60)
    if not (caps or unlocks or notes or memo) and minutes < RECAP_MIN_MINUTES:
        return None
    if items is None:
        try:
            items = achievement_list(con, gid)
        except Exception:
            items = []
    return {"session": prev, "captures": caps, "unlocks": unlocks, "notes": notes, "memo": memo,
            "progress": progress_between(items, start, end) if unlocks else None}


def add_capture(con, gid, kind, path, created, label=""):
    con.execute("INSERT INTO captures (game_id, kind, path, created, label) VALUES (?,?,?,?,?)",
                (gid, kind, str(path), int(created), label or ""))
    con.commit()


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
