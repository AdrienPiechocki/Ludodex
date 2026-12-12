#!/usr/bin/env python3
"""games.py — opérations groupées sur les fiches de jeu (retrait, statut, masquage)."""


# Ce qu'un jeu laisse derrière lui hors de `games` : les tables sans `ON DELETE
# CASCADE` (succès, journaux suivis) et celles qui en ont une — effacées ici aussi,
# la cascade n'agissant que si `PRAGMA foreign_keys` est actif sur la connexion.
_TABLES_DU_JEU = ("sessions", "collection_games", "game_notes", "game_notes_legacy", "captures",
                  "steam_note_tombstones", "tracker_logs", "achievements", "ra_achievements",
                  "steam_achievements", "gog_achievements", "speedrun_splits", "speedrun_runs", "speedrun_segments",
                  "speedrun_categories", "speedrun_practice")
# Réglages au nom suffixé de l'id du jeu (suivi YAML, RetroAchievements, succès absents).
_REGLAGES_DU_JEU = ("tracker_yaml_", "tracker_log_", "ra_game_", "ra_title_", "gog_noach_", "steam_noach_",
                    "speedrun_cat_", "finish_dismissed_",
                    "saves_name_", "saves_size_", "saves_dir_")


def delete_game(con, gid):
    """Supprime VRAIMENT un jeu de Ludodex : sa fiche, ses sessions (et donc sa place
    dans la rétrospective), ses notes, ses succès, ses collections, ses réglages et ses
    jaquettes. Les fichiers de l'utilisateur — jeu installé, captures — ne sont pas
    touchés. Si le jeu est encore chez une plateforme, la prochaine importation le
    rajoute comme un jeu neuf.

    Tout ce qui porte l'id part avec la fiche : SQLite peut réattribuer cet id au
    prochain jeu ajouté, qui n'héritera ainsi ni d'une jaquette ni d'un réglage.

    Renvoie False si ce `gid` n'existe pas."""
    fichiers = purge_game(con, gid)
    if fichiers is None:
        return False
    con.commit()
    remove_cover_files(fichiers)
    return True


def purge_game(con, gid):
    """Le cœur de `delete_game`, SANS commit — pour qu'une migration l'emploie dans sa
    transaction. Renvoie les jaquettes à effacer une fois validé (voir
    `remove_cover_files`), ou None si ce `gid` n'existe pas."""
    from .covers import covers_dir, custom_covers_dir   # import local : covers dépend de db
    g = con.execute("SELECT cover_path, custom_cover FROM games WHERE id=?", (gid,)).fetchone()
    if g is None:
        return None
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in _TABLES_DU_JEU:
        if t in tables:
            con.execute(f"DELETE FROM {t} WHERE game_id=?", (gid,))
    con.executemany("DELETE FROM settings WHERE key=?", [(f"{k}{gid}",) for k in _REGLAGES_DU_JEU])
    con.execute("DELETE FROM games WHERE id=?", (gid,))
    return [d / name for d, name in ((covers_dir(), g["cover_path"]), (custom_covers_dir(), g["custom_cover"]))
            if name]


def remove_cover_files(fichiers):
    for f in fichiers:
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass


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
