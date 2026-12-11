#!/usr/bin/env python3
"""finish.py — statut « Terminé » assisté.

Ludodex ne change jamais seul le statut d'un jeu : il PROPOSE « Terminé » quand les données le suggèrent —
tous les succès suivis sont obtenus, ou un run de speedrun est allé jusqu'au bout. L'utilisateur accepte ou
écarte ; un refus est mémorisé (par jeu, avec la raison) et ne revient que si une raison NOUVELLE apparaît.

Seuls les jeux « À jouer », « En cours » et « En pause » sont proposés : un jeu abandonné ou déjà terminé a
reçu son statut d'une décision humaine.
"""
from i18n import tr

from . import tracker
from .db import get_setting, set_setting
from .games import set_status_many

CANDIDATE_STATUSES = ("en_cours", "backlog", "pause")
DISMISS_KEY = "finish_dismissed_"           # + id du jeu ; voir games._REGLAGES_DU_JEU


def reasons(con, gid, completions=None):
    """Raisons de proposer « Terminé » : [("achievements", total), ("speedrun", nombre de runs terminés)]."""
    out = []
    done, total = (completions.get(gid, (0, 0)) if completions is not None else tracker.completion(con, gid))
    if total and done >= total - 1e-9:
        out.append(("achievements", total))
    n = con.execute("SELECT COUNT(*) FROM speedrun_runs WHERE game_id=? AND total_ms>0", (gid,)).fetchone()[0]
    if n:
        out.append(("speedrun", n))
    return out


def signature(why):
    """Ce qui est refusé quand on écarte la proposition : les raisons, sans le nombre de runs (qui grandit)."""
    return ",".join(sorted(f"{k}:{v}" if k == "achievements" else k for k, v in why))


def describe(why):
    """Phrase qui dit pourquoi, pour la proposition."""
    parts = []
    for kind, n in why:
        parts.append(tr("all {n} achievements are unlocked", n=n) if kind == "achievements"
                     else tr("you finished a speedrun"))
    return tr(" and ").join(parts)


def suggestion(con, gid, completions=None):
    """{id, name, reasons, text} si « Terminé » est à proposer pour ce jeu, sinon None."""
    g = con.execute("SELECT id, name, status, hidden, removed FROM games WHERE id=?", (gid,)).fetchone()
    if g is None or g["hidden"] or g["removed"] or g["status"] not in CANDIDATE_STATUSES:
        return None
    why = reasons(con, gid, completions)
    if not why or get_setting(con, f"{DISMISS_KEY}{gid}") == signature(why):
        return None
    return {"id": g["id"], "name": g["name"], "reasons": why, "text": describe(why)}


def pending(con):
    """Propositions en attente pour toute la bibliothèque : [{id, name, reasons, text}], par nom."""
    comp = tracker.completions(con)
    out = []
    for g in con.execute("SELECT id FROM games WHERE hidden=0 AND removed=0 AND status IN (?,?,?) "
                         "ORDER BY name COLLATE NOCASE", CANDIDATE_STATUSES).fetchall():
        s = suggestion(con, g["id"], comp)
        if s:
            out.append(s)
    return out


def accept(con, gid):
    """Passe le jeu en « Terminé » ; True s'il a changé."""
    return set_status_many(con, [gid], "termine") > 0


def dismiss(con, gid):
    """Écarte la proposition actuelle (elle ne reviendra que pour une raison nouvelle)."""
    why = reasons(con, gid)
    if why:
        set_setting(con, f"{DISMISS_KEY}{gid}", signature(why))
