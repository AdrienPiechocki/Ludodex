#!/usr/bin/env python3
"""game_collections.py — collections manuelles et automatiques (par plateforme).

Le nom évite `collections.py`, qui masquerait le module standard du même nom.
"""
import time

from i18n import tr
from .db import get_setting, set_setting, AUTO_SOURCES, AUTO_FEATURES, ensure_auto_collections  # noqa: F401 (surface publique)
from .covers import is_demo
from .sources import source_cond, source_enabled

_FEATURES = {src for src, _ in AUTO_FEATURES}


def _auto_rows(con, src, alias=""):
    """[(id, hidden, installed)] des jeux d'une collection automatique : une plateforme, ou une nature
    (démos d'après le nom, accès anticipé d'après le magasin). Les plateformes désactivées sont exclues."""
    cond = source_cond(con)
    where = " AND removed=0" + (f" AND {cond}" if cond else "")  # jeux retirés : hors bibliothèque
    if src == "demo":
        return [(r["id"], r["hidden"], r["installed"]) for r in
                con.execute(f"SELECT id, name, hidden, installed FROM games WHERE 1{where}") if is_demo(r["name"])]
    if src == "favorite":
        return [(r["id"], r["hidden"], r["installed"]) for r in
                con.execute(f"SELECT id, hidden, installed FROM games WHERE favorite=1{where}")]
    if src == "early_access":
        return [(r["id"], r["hidden"], r["installed"]) for r in
                con.execute(f"SELECT id, hidden, installed FROM games WHERE early_access=1{where}")]
    return [(r["id"], r["hidden"], r["installed"]) for r in
            con.execute(f"SELECT id, hidden, installed FROM games WHERE source=?{where}", (src,))]

def set_favorite(con, gid, on):
    """Met un jeu en favori (ou l'en retire) ; la collection automatique « Favoris » le suit."""
    con.execute("UPDATE games SET favorite=? WHERE id=?", (1 if on else 0, gid))
    con.commit()

# ---------- collections ----------
def _collection_row(con, cid):
    return con.execute("SELECT * FROM collections WHERE id=?", (cid,)).fetchone()

def _reject_auto(con, cid, msg):
    r = _collection_row(con, cid)
    if r and r["kind"] == "auto":
        raise ValueError(tr(msg))

def collection_count(con, c, include_hidden=False, include_not_installed=True):
    """Nombre de jeux d'une collection ; masqués/non-installés ne comptent que s'ils sont affichés."""
    ni = "" if include_not_installed else " AND installed=1"
    if c["kind"] == "auto":
        return sum(1 for _i, hid, inst in _auto_rows(con, c["auto_source"])
                   if (include_hidden or not hid) and (include_not_installed or inst))
    where = "cg.collection_id=? AND g.removed=0" + ("" if include_hidden else " AND g.hidden=0") \
            + ("" if include_not_installed else " AND g.installed=1")
    cond = source_cond(con, "g")  # plateformes désactivées : leurs jeux n'apparaissent pas non plus
    if cond:
        where += f" AND {cond}"
    return con.execute(f"SELECT COUNT(*) FROM collection_games cg JOIN games g ON g.id = cg.game_id "
                       f"WHERE {where}", (c["id"],)).fetchone()[0]

def list_collections(con, include_disabled=False, include_hidden=False, include_not_installed=True):
    """[dict] : manuelles (triées par nom) puis automatiques (ordre fixe), avec leur nombre de jeux."""
    manual, auto = [], []
    for c in con.execute("SELECT * FROM collections"):
        if c["kind"] == "auto":
            if include_disabled or auto_collection_enabled(con, c["auto_source"]):
                auto.append(c)
        else:
            manual.append(c)
    order = {src: i for i, (src, _) in enumerate(AUTO_SOURCES + AUTO_FEATURES)}
    manual.sort(key=lambda c: c["name"].casefold())
    auto.sort(key=lambda c: order[c["auto_source"]])
    return [{"id": c["id"], "name": c["name"],
             "n": collection_count(con, c, include_hidden, include_not_installed),
             "kind": c["kind"], "auto_source": c["auto_source"]} for c in manual + auto]

def auto_collection_enabled(con, source):
    if source not in _FEATURES and not source_enabled(con, source):  # plateforme désactivée → sa collection auto disparaît aussi
        return False
    return get_setting(con, f"auto_off_{source}") != "1"

def set_auto_collection_enabled(con, source, on):
    set_setting(con, f"auto_off_{source}", "0" if on else "1")

def find_collection(con, name):
    key = name.strip().casefold()
    rows = [r for r in con.execute("SELECT * FROM collections") if r["name"].strip().casefold() == key]
    if len(rows) != 1:
        raise SystemExit(tr("{n} collections for '{name}': ", n=len(rows), name=name) + ", ".join(r["name"] for r in rows))
    return rows[0]

def _collection_name_taken(con, name, exclude_id=None):
    key = name.strip().casefold()
    for r in con.execute("SELECT id, name FROM collections"):
        if r["id"] != exclude_id and r["name"].strip().casefold() == key:
            return True
    return False

def add_collection(con, name):
    name = name.strip()
    if not name:
        raise ValueError(tr("empty name"))
    if _collection_name_taken(con, name):
        raise ValueError(tr("a collection with this name already exists"))
    cur = con.execute("INSERT INTO collections (name, created) VALUES (?, ?)", (name, int(time.time())))
    con.commit()
    return cur.lastrowid

def rename_collection(con, cid, name):
    _reject_auto(con, cid, "automatic collections can't be renamed")
    name = name.strip()
    if not name:
        raise ValueError(tr("empty name"))
    if _collection_name_taken(con, name, exclude_id=cid):
        raise ValueError(tr("a collection with this name already exists"))
    con.execute("UPDATE collections SET name=? WHERE id=?", (name, cid))
    con.commit()

def delete_collection(con, cid):
    _reject_auto(con, cid, "automatic collections can't be deleted")
    con.execute("DELETE FROM collections WHERE id=?", (cid,))
    con.commit()

def collections_of_game(con, gid):
    """ids des collections (manuelles + auto) contenant ce jeu."""
    manual = {r["collection_id"] for r in con.execute("SELECT collection_id FROM collection_games WHERE game_id=?", (gid,))}
    auto = {r["id"] for r in con.execute("SELECT id, auto_source FROM collections WHERE kind='auto'")
            if gid in {i for i, _h, _n in _auto_rows(con, r["auto_source"])}}
    return manual | auto

def collection_game_ids(con, cid):
    """ids des jeux d'une collection (dynamique pour les collections automatiques)."""
    c = _collection_row(con, cid)
    if c and c["kind"] == "auto":
        return {i for i, _h, _n in _auto_rows(con, c["auto_source"])}
    return {r["game_id"] for r in con.execute("SELECT cg.game_id FROM collection_games cg JOIN games g "
                                              "ON g.id = cg.game_id WHERE cg.collection_id=? AND g.removed=0", (cid,))}

def set_game_collections(con, gid, cids):
    for cid in cids:
        _reject_auto(con, cid, "automatic collections can't be edited")
    con.execute("DELETE FROM collection_games WHERE game_id=?", (gid,))
    con.executemany("INSERT OR IGNORE INTO collection_games (collection_id, game_id) VALUES (?, ?)",
                    [(cid, gid) for cid in cids])
    con.commit()

def add_game_to_collection(con, cid, gid):
    _reject_auto(con, cid, "automatic collections can't be edited")
    con.execute("INSERT OR IGNORE INTO collection_games (collection_id, game_id) VALUES (?, ?)", (cid, gid))
    con.commit()

def add_games_to_collection(con, cid, gids):
    """Ajoute plusieurs jeux d'un seul commit ; renvoie le nombre RÉELLEMENT ajouté.

    Déjà membres : `INSERT OR IGNORE` ne les recompte pas — le retour dit la
    nouveauté, pas la présence, pour que le toast de la bibliothèque ne mente
    pas. `total_changes` compte les vraies insertions, ignorées exclues."""
    _reject_auto(con, cid, "automatic collections can't be edited")
    gids = list(gids)
    if not gids:
        return 0
    avant = con.total_changes
    con.executemany("INSERT OR IGNORE INTO collection_games (collection_id, game_id) VALUES (?, ?)",
                    [(cid, gid) for gid in gids])
    n = con.total_changes - avant
    con.commit()
    return n

def remove_game_from_collection(con, cid, gid):
    _reject_auto(con, cid, "automatic collections can't be edited")
    con.execute("DELETE FROM collection_games WHERE collection_id=? AND game_id=?", (cid, gid))
    con.commit()

def remove_games_from_collection(con, cid, gids):
    """Retire plusieurs jeux d'un seul commit ; renvoie le nombre RÉELLEMENT retiré.

    Déjà dehors : `DELETE` ne les recompte pas — le retour dit la nouveauté, pas
    la présence, pour que le toast de la bibliothèque ne mente pas
    (`total_changes` compte les vraies lignes supprimées). Même refus des
    collections automatiques que l'ajout."""
    _reject_auto(con, cid, "automatic collections can't be edited")
    gids = list(gids)
    if not gids:
        return 0
    avant = con.total_changes
    con.execute(f"DELETE FROM collection_games WHERE collection_id=? AND game_id IN "
                f"({','.join('?' * len(gids))})", [cid, *gids])
    n = con.total_changes - avant
    con.commit()
    return n
