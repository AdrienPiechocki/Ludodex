#!/usr/bin/env python3
"""games.py — opérations groupées sur les fiches de jeu (retrait, statut, masquage)."""


def delete_game(con, gid):
    """Retire un jeu de la bibliothèque SANS effacer son histoire.

    La fiche reste, marquée `removed=1` : bibliothèque, tirage, collections et compteurs
    l'ignorent, mais ses sessions nourrissent toujours la rétrospective, et ses succès
    (journal suivi, RetroAchievements, Steam, GOG), notes et captures restent en place.
    Une resynchronisation de la plateforme ne la fait PAS revenir (l'upsert ne touche pas
    `removed`) ; `restore_game` (« Corbeille » ou `ludodex restore <nom>`) la remet dans la bibliothèque.

    Ne plus effacer la ligne évite aussi que SQLite RÉUTILISE l'id libéré : la jaquette
    `{id}.jpg` et les réglages `tracker_*_{id}` d'un jeu supprimé passaient au suivant.

    Renvoie False si ce `gid` n'existe pas.
    """
    cur = con.execute("UPDATE games SET removed=1 WHERE id=?", (gid,))
    con.commit()
    return cur.rowcount > 0


def deleted_games(con):
    """Fiches retirées par `delete_game`, par nom — ce que la « Corbeille » propose."""
    return con.execute("SELECT * FROM games WHERE removed != 0 ORDER BY name COLLATE NOCASE").fetchall()


def restore_game(con, gid):
    """Remet une fiche supprimée dans la bibliothèque — démasquée aussi : « restaurer »
    promet de la revoir, et une fiche masquée resterait invisible. False si rien n'a changé."""
    cur = con.execute("UPDATE games SET removed=0, hidden=0 WHERE id=? AND removed != 0", (gid,))
    con.commit()
    return cur.rowcount > 0


def set_status_many(con, gids, status):
    """Statut de plusieurs jeux d'un seul commit ; renvoie le nombre RÉELLEMENT modifié.

    Déjà à ce statut : la clause `status != ?` épargne la ligne — le retour dit
    la nouveauté, pas la présence, pour que le toast de la bibliothèque ne mente
    pas (`total_changes` compte les vraies modifications)."""
    gids = list(gids)
    if not gids:
        return 0
    avant = con.total_changes
    con.execute(f"UPDATE games SET status=? WHERE status != ? "
                f"AND id IN ({','.join('?' * len(gids))})", [status, status, *gids])
    n = con.total_changes - avant
    con.commit()
    return n


def set_hidden_many(con, gids, hidden):
    """Masquage de plusieurs jeux d'un seul commit ; renvoie le nombre RÉELLEMENT modifié.

    Même contrat que `set_status_many` : déjà dans l'état voulu ne compte pas,
    pour que le toast (« masqué » / « démasqué ») ne mente pas."""
    gids = list(gids)
    if not gids:
        return 0
    avant = con.total_changes
    val = int(hidden)
    con.execute(f"UPDATE games SET hidden=? WHERE hidden != ? "
                f"AND id IN ({','.join('?' * len(gids))})", [val, val, *gids])
    n = con.total_changes - avant
    con.commit()
    return n
