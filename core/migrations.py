#!/usr/bin/env python3
"""migrations.py — migrations SQLite versionnées (PRAGMA user_version).

Chaque migration est une fonction `m_<n>(con)` enregistrée dans MIGRATIONS ; la base
porte la version appliquée dans `PRAGMA user_version`. Au démarrage, `migrate()` joue
dans l'ordre celles qui manquent, chacune dans sa propre transaction : un échec
l'annule en entier et la base reste à la version précédente.

Règles :
  - une migration publiée ne change jamais : on en ajoute une nouvelle ;
  - elle doit rester jouable sur une base qui contient déjà une partie du changement
    (`add_column` vérifie avant d'ajouter) : la migration 1 reprend les bases créées
    avant l'introduction du versionnage, dont `user_version` vaut 0 ;
  - avant de modifier une base existante, une copie `games.db.pre-vN-<date>` est gardée
    (les trois dernières sont conservées) ;
  - une base plus récente que ce code est refusée (`DatabaseTooNew`) plutôt que
    « migrée » à l'envers.
"""
import datetime
import pathlib
import sqlite3


class DatabaseTooNew(RuntimeError):
    """La base a été écrite par une version plus récente de Ludodex."""


def statements(script):
    """Découpe un script SQL en instructions complètes (sans `executescript`, qui
    valide la transaction en cours)."""
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                yield buf.strip()
            buf = ""
    if buf.strip():
        yield buf.strip()


def columns(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def add_column(con, table, col, ddl):
    """Ajoute une colonne si elle manque (idempotent : les bases anciennes l'ont parfois déjà)."""
    if col not in columns(con, table):
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


# ---------- migrations ----------

def m_1_baseline(con):
    """État de référence : tables d'origine + colonnes ajoutées au fil des versions
    avant le versionnage. Reprend à l'identique l'ancien code de `db()`."""
    from .db import SCHEMA
    for stmt in statements(SCHEMA):
        con.execute(stmt)
    add_column(con, "games", "playtime_min", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "games", "installed", "INTEGER NOT NULL DEFAULT 1")
    for col, ddl in (("hidden", "INTEGER NOT NULL DEFAULT 0"), ("store_tags", "TEXT NOT NULL DEFAULT ''"),
                     ("tags_fetched", "INTEGER NOT NULL DEFAULT 0"),
                     ("store_url", "TEXT NOT NULL DEFAULT ''"), ("cover_path", "TEXT NOT NULL DEFAULT ''"),
                     ("cover_fetched", "INTEGER NOT NULL DEFAULT 0"), ("sgdb_id", "INTEGER NOT NULL DEFAULT 0"),
                     ("name_locked", "INTEGER NOT NULL DEFAULT 0"), ("launch_override", "TEXT NOT NULL DEFAULT ''"),
                     ("custom_cover", "TEXT NOT NULL DEFAULT ''"), ("notes", "TEXT NOT NULL DEFAULT ''"),
                     ("cover_src", "TEXT NOT NULL DEFAULT ''")):
        add_column(con, "games", col, ddl)
    add_column(con, "collections", "kind", "TEXT NOT NULL DEFAULT 'manual'")
    add_column(con, "collections", "auto_source", "TEXT NOT NULL DEFAULT ''")
    scols = columns(con, "sessions")
    add_column(con, "sessions", "ended", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "sessions", "minutes", "INTEGER NOT NULL DEFAULT 0")
    if "ended" not in scols or "minutes" not in scols:
        con.execute("UPDATE sessions SET ended=started, minutes=0 WHERE ended=0")  # sessions héritées : clôturées
    add_column(con, "steam_achievements", "hidden", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "tracker_logs", "yaml", "TEXT NOT NULL DEFAULT ''")
    add_column(con, "achievements", "seen_patterns", "TEXT NOT NULL DEFAULT ''")


def m_2_rule_state(con):
    """État JSON des règles de succès évoluées (séquences, valeurs distinctes, sommes…)."""
    add_column(con, "achievements", "state", "TEXT NOT NULL DEFAULT ''")


def m_3_hltb(con):
    """Durées HowLongToBeat (minutes) et date de dernière tentative."""
    for col in ("hltb_id", "hltb_main", "hltb_extra", "hltb_complete", "hltb_fetched"):
        add_column(con, "games", col, "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "games", "hltb_name", "TEXT NOT NULL DEFAULT ''")


def m_4_indexes(con):
    """Index des requêtes de la rétrospective (sessions par date et par jeu)."""
    con.execute("CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions (started)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_sessions_game ON sessions (game_id, started)")


def m_5_overlay_off(con):
    """Overlay désactivé pour un jeu donné (1 = pas d'overlay à son lancement)."""
    add_column(con, "games", "overlay_off", "INTEGER NOT NULL DEFAULT 0")


def m_6_gog_achievements(con):
    """Cache des succès GOG (même forme que `steam_achievements`)."""
    con.execute("""CREATE TABLE IF NOT EXISTS gog_achievements (
        game_id INTEGER NOT NULL,
        ach_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        icon TEXT NOT NULL DEFAULT '',
        hidden INTEGER NOT NULL DEFAULT 0,
        earned_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (game_id, ach_id))""")


def m_7_early_access(con):
    """Statut « accès anticipé » du magasin Steam (1 = oui) et date de la dernière vérification."""
    add_column(con, "games", "early_access", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "games", "ea_fetched", "INTEGER NOT NULL DEFAULT 0")


def m_8_wishlist(con):
    """Listes de souhaits unifiées : une ligne par jeu et par magasin (prix en centimes, -1 = inconnu)."""
    con.execute("""CREATE TABLE IF NOT EXISTS wishlist (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,                 -- steam | gog | epic | itch | other
        ext_id TEXT NOT NULL,                 -- appid / id produit ; « m<epoch> » pour une saisie manuelle
        name TEXT NOT NULL,
        url TEXT NOT NULL DEFAULT '',
        added INTEGER NOT NULL DEFAULT 0,
        price INTEGER NOT NULL DEFAULT -1,    -- prix actuel
        regular INTEGER NOT NULL DEFAULT -1,  -- prix hors réduction
        discount INTEGER NOT NULL DEFAULT 0,  -- pourcentage de réduction
        currency TEXT NOT NULL DEFAULT '',
        fetched INTEGER NOT NULL DEFAULT 0,
        manual INTEGER NOT NULL DEFAULT 0,    -- 1 = saisi à la main : jamais retiré par la synchronisation
        UNIQUE (source, ext_id))""")


def m_9_wishlist_release(con):
    """Date de sortie prévue d'un souhait : date exacte (epoch, 0 = inconnue) ou texte libre (« Q4 2026 »)."""
    add_column(con, "wishlist", "release", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "wishlist", "release_text", "TEXT NOT NULL DEFAULT ''")


def m_10_wishlist_tags(con):
    """Tags / catégories d'un souhait (séparés par des virgules), pour filtrer la liste."""
    add_column(con, "wishlist", "tags", "TEXT NOT NULL DEFAULT ''")


def m_11_wishlist_image(con):
    """Adresse de la jaquette d'un souhait (téléchargée en petit format, hors de la base)."""
    add_column(con, "wishlist", "image", "TEXT NOT NULL DEFAULT ''")


def m_12_wishlist_demo(con):
    """Lien vers la démo d'un souhait ('' = pas encore cherchée, '-' = cherchée, aucune)."""
    add_column(con, "wishlist", "demo_url", "TEXT NOT NULL DEFAULT ''")


def m_13_wishlist_listed(con):
    """1 = vraiment dans la liste de souhaits du magasin ; 0 = prix relevé seulement, pour comparer."""
    add_column(con, "wishlist", "listed", "INTEGER NOT NULL DEFAULT 1")


def m_14_game_notes(con):
    """Plusieurs notes par jeu : table `game_notes` (titre, texte, ordre). L'ancienne note unique
    (`games.notes`) devient la première note du jeu, puis la colonne est vidée (plus lue).

    Une base peut déjà avoir une table `game_notes` d'un ANCIEN schéma (fonction « notes multiples /
    notes Steam » retirée depuis : colonnes `content`, `steam_id`, `deleted`…). Elle est renommée
    `game_notes_legacy` (rien n'est supprimé) et ses notes non supprimées sont reprises."""
    legacy = None
    if "game_notes" in tables(con) and "position" not in columns(con, "game_notes"):
        legacy = "game_notes_legacy"
        if legacy in tables(con):
            legacy = f"game_notes_legacy_{int(datetime.datetime.now().timestamp())}"
        con.execute(f"ALTER TABLE game_notes RENAME TO {legacy}")
    con.execute("""CREATE TABLE IF NOT EXISTS game_notes (
        id INTEGER PRIMARY KEY,
        game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
        title TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        position INTEGER NOT NULL DEFAULT 0,
        updated INTEGER NOT NULL DEFAULT 0)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_game_notes_game ON game_notes(game_id, position)")
    if legacy is not None:
        old = columns(con, legacy)
        body = "content" if "content" in old else ("body" if "body" in old else None)
        if body and "game_id" in old:
            title = "title" if "title" in old else "''"
            alive = "WHERE deleted=0" if "deleted" in old else ""
            stamp = "modified" if "modified" in old else "0"
            rows = con.execute(f"SELECT game_id, {title} AS title, {body} AS body, {stamp} AS stamp FROM {legacy} "
                               f"{alive} ORDER BY game_id, id").fetchall()
            pos = {}
            for r in rows:
                if not (r[1] or "").strip() and not (r[2] or "").strip():
                    continue
                if con.execute("SELECT 1 FROM games WHERE id=?", (r[0],)).fetchone() is None:
                    continue                      # jeu supprimé depuis
                n = pos[r[0]] = pos.get(r[0], -1) + 1
                con.execute("INSERT INTO game_notes (game_id, title, body, position, updated) VALUES (?,?,?,?,?)",
                            (r[0], r[1] or "", r[2] or "", n, int(r[3] or 0)))
    if "notes" in columns(con, "games"):
        # à la suite des notes éventuellement reprises de l'ancienne table : rien ne se perd
        con.execute("INSERT INTO game_notes (game_id, title, body, position, updated) "
                    "SELECT id, '', notes, COALESCE((SELECT MAX(position) + 1 FROM game_notes n "
                    "WHERE n.game_id=games.id), 0), CAST(strftime('%s','now') AS INTEGER) FROM games "
                    "WHERE TRIM(notes) != ''")
        con.execute("UPDATE games SET notes='' WHERE notes != ''")


def m_15_captures(con):
    """Captures de l'overlay (widget Rewind) : captures d'écran, extraits, replays, par jeu."""
    con.execute("""CREATE TABLE IF NOT EXISTS captures (
        id INTEGER PRIMARY KEY,
        game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,                   -- screenshot | clip | replay
        path TEXT NOT NULL,
        created INTEGER NOT NULL,
        label TEXT NOT NULL DEFAULT '')       -- titre du succès pour une capture automatique""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_captures_game ON captures(game_id, created)")


def m_16_steam_notes(con):
    """(Fonction retirée — colonne et table gardées, inutilisées, pour les bases déjà migrées.)
    Synchro avec le carnet de l'overlay Steam : chaque note retient l'id de sa jumelle Steam, et une
    note liée supprimée dans Ludodex laisse une trace jusqu'à son retrait du carnet. Les liens de
    l'ancienne synchro (table game_notes_legacy) sont repris pour les notes importées à l'identique."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(game_notes)")}
    if "steam_id" not in cols:
        con.execute("ALTER TABLE game_notes ADD COLUMN steam_id TEXT NOT NULL DEFAULT ''")
    con.execute("""CREATE TABLE IF NOT EXISTS steam_note_tombstones (
        game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
        steam_id TEXT NOT NULL,
        PRIMARY KEY (game_id, steam_id))""")
    if "game_notes_legacy" in tables(con):
        legacy_cols = {r[1] for r in con.execute("PRAGMA table_info(game_notes_legacy)")}
        if {"steam_id", "content", "title", "deleted"} <= legacy_cols:
            con.execute("""UPDATE game_notes SET steam_id = (
                SELECT l.steam_id FROM game_notes_legacy l
                WHERE l.game_id = game_notes.game_id AND l.deleted = 0 AND l.steam_id != ''
                  AND l.title = game_notes.title AND l.content = game_notes.body
                  AND l.steam_id NOT IN (SELECT steam_id FROM game_notes g2 WHERE g2.game_id = game_notes.game_id)
                LIMIT 1)
                WHERE steam_id = '' AND EXISTS (
                SELECT 1 FROM game_notes_legacy l WHERE l.game_id = game_notes.game_id AND l.deleted = 0
                  AND l.steam_id != '' AND l.title = game_notes.title AND l.content = game_notes.body)""")


def m_17_steam_notes_seen(con):
    """(Fonction retirée — colonne gardée, inutilisée.) Une note n'est supprimée dans Ludodex que si Steam LUI-MÊME l'avait écrite dans son carnet
    puis l'a retirée : Steam réécrit son fichier depuis sa mémoire et écrase ce qu'on y a ajouté
    pendant qu'il tourne — une absence n'est pas une suppression. Liens existants : venus de Steam."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(game_notes)")}
    if "steam_seen" not in cols:
        con.execute("ALTER TABLE game_notes ADD COLUMN steam_seen INTEGER NOT NULL DEFAULT 0")
    con.execute("UPDATE game_notes SET steam_seen=1 WHERE steam_id != ''")


def m_18_session_memo(con):
    """Pense-bête de session (« où j'en suis »), écrit dans l'overlay et rappelé par le récap Rewind."""
    if "memo" not in columns(con, "sessions"):
        con.execute("ALTER TABLE sessions ADD COLUMN memo TEXT NOT NULL DEFAULT ''")


def m_19_game_removed(con):
    """« Supprimer » un jeu le RETIRE de la bibliothèque sans effacer son histoire : la fiche reste,
    marquée `removed`, avec ses sessions (rétrospective), ses succès et ses notes."""
    if "removed" not in columns(con, "games"):
        con.execute("ALTER TABLE games ADD COLUMN removed INTEGER NOT NULL DEFAULT 0")


def m_20_purge_removed(con):
    """« Supprimer » efface désormais VRAIMENT un jeu (`games.delete_game`). Les fiches
    supprimées à l'ancienne — gardées, marquées `removed` — n'avaient plus aucun moyen de
    revenir, pas même par l'importation : elles sont effacées comme le sont les
    nouvelles, pour que la plateforme qui les a encore les rajoute. Les jaquettes
    restent sur le disque : un fichier orphelin ne gêne rien, et la transaction de la
    migration doit pouvoir s'annuler. (La base est sauvegardée avant toute migration.)"""
    from .games import purge_game
    if "removed" not in columns(con, "games"):
        return
    for (gid,) in con.execute("SELECT id FROM games WHERE removed != 0").fetchall():
        purge_game(con, gid)


def m_21_favorite(con):
    """Favori (1 = oui) : alimente la collection automatique « Favoris »."""
    add_column(con, "games", "favorite", "INTEGER NOT NULL DEFAULT 0")


def m_22_epic_unreleased_free(con):
    """Les prix de comparaison Epic enregistrés à 0 sont refaits : avant le correctif, un jeu pas encore sorti
    (date fictive en 2099) y passait pour « Gratuit ». Effacés, ils sont cherchés de nouveau à la synchro."""
    con.execute("DELETE FROM wishlist WHERE source='epic' AND listed=0 AND price=0")


def m_23_wishlist_early_access(con):
    """Accès anticipé d'un souhait (1 = oui) ; `ea_fetched` : dernière lecture de la page, pour itch.io."""
    add_column(con, "wishlist", "early_access", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "wishlist", "ea_fetched", "INTEGER NOT NULL DEFAULT 0")


def m_24_speedrun(con):
    """Speedruns : catégories d'un jeu (avec leur auto-splitter), splits, runs et temps de chaque split
    (millisecondes). `game_id` partout : supprimer un jeu efface tout d'un coup (`games.purge_game`)."""
    con.execute("""CREATE TABLE IF NOT EXISTS speedrun_categories (
        id INTEGER PRIMARY KEY, game_id INTEGER NOT NULL, name TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        log_path TEXT NOT NULL DEFAULT '',          -- log du mod suivi par l'auto-splitter
        start_regex TEXT NOT NULL DEFAULT '', reset_regex TEXT NOT NULL DEFAULT '',
        pause_regex TEXT NOT NULL DEFAULT '', resume_regex TEXT NOT NULL DEFAULT '')""")
    con.execute("""CREATE TABLE IF NOT EXISTS speedrun_segments (
        id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL, game_id INTEGER NOT NULL,
        position INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL, regex TEXT NOT NULL DEFAULT '')""")
    con.execute("""CREATE TABLE IF NOT EXISTS speedrun_runs (
        id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL, game_id INTEGER NOT NULL,
        started INTEGER NOT NULL, total_ms INTEGER NOT NULL DEFAULT 0)""")   # 0 = run abandonné
    con.execute("""CREATE TABLE IF NOT EXISTS speedrun_splits (
        run_id INTEGER NOT NULL, segment_id INTEGER NOT NULL, prev_segment_id INTEGER NOT NULL DEFAULT 0,
        game_id INTEGER NOT NULL, time_ms INTEGER NOT NULL, segment_ms INTEGER,
        PRIMARY KEY (run_id, segment_id))""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_speedrun_runs ON speedrun_runs (category_id, started)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_speedrun_splits ON speedrun_splits (segment_id, prev_segment_id)")


def m_25_speedrun_video(con):
    """Vidéo d'un run (chemin du fichier ; '' = pas de vidéo)."""
    add_column(con, "speedrun_runs", "video", "TEXT NOT NULL DEFAULT ''")


def m_26_speedrun_more(con):
    """Speedrun : comparaison choisie, mode de chronométrage (temps sans chargements, temps réel ou temps de jeu
    lu dans le log), record du monde (speedrun.com), groupes de splits, temps réel de chaque split et mode
    entraînement (temps d'un seul segment, rejoué en boucle)."""
    add_column(con, "speedrun_categories", "comparison", "TEXT NOT NULL DEFAULT 'pb'")
    add_column(con, "speedrun_categories", "timing", "TEXT NOT NULL DEFAULT 'loadless'")
    add_column(con, "speedrun_categories", "igt_regex", "TEXT NOT NULL DEFAULT ''")
    add_column(con, "speedrun_categories", "wr_ms", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "speedrun_categories", "src_game", "TEXT NOT NULL DEFAULT ''")
    add_column(con, "speedrun_categories", "src_category", "TEXT NOT NULL DEFAULT ''")
    add_column(con, "speedrun_segments", "grp", "TEXT NOT NULL DEFAULT ''")
    add_column(con, "speedrun_runs", "real_ms", "INTEGER NOT NULL DEFAULT 0")
    add_column(con, "speedrun_splits", "real_ms", "INTEGER")
    con.execute("""CREATE TABLE IF NOT EXISTS speedrun_practice (
        id INTEGER PRIMARY KEY, segment_id INTEGER NOT NULL, category_id INTEGER NOT NULL,
        game_id INTEGER NOT NULL, started INTEGER NOT NULL, ms INTEGER NOT NULL)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_speedrun_practice ON speedrun_practice (segment_id)")


MIGRATIONS = [(1, m_1_baseline), (2, m_2_rule_state), (3, m_3_hltb), (4, m_4_indexes), (5, m_5_overlay_off),
              (6, m_6_gog_achievements), (7, m_7_early_access), (8, m_8_wishlist), (9, m_9_wishlist_release), (10, m_10_wishlist_tags), (11, m_11_wishlist_image), (12, m_12_wishlist_demo), (13, m_13_wishlist_listed),
              (14, m_14_game_notes), (15, m_15_captures), (16, m_16_steam_notes),
              (17, m_17_steam_notes_seen), (18, m_18_session_memo),
              (19, m_19_game_removed), (20, m_20_purge_removed), (21, m_21_favorite), (22, m_22_epic_unreleased_free),
              (23, m_23_wishlist_early_access), (24, m_24_speedrun), (25, m_25_speedrun_video), (26, m_26_speedrun_more)]
LATEST = MIGRATIONS[-1][0]


# ---------- exécution ----------

def get_version(con):
    return con.execute("PRAGMA user_version").fetchone()[0]


def _has_data(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone() is not None


def _backup(con, path, version, keep=3):
    """Copie la base avant migration ; ne garde que les `keep` plus récentes."""
    path = pathlib.Path(path)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.name}.pre-v{version}-{stamp}")
    out = sqlite3.connect(dest)
    try:
        con.backup(out)
    finally:
        out.close()
    old = sorted(path.parent.glob(f"{path.name}.pre-v*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in old[keep:]:
        f.unlink(missing_ok=True)
    return dest


def pending(con):
    v = get_version(con)
    return [(n, fn) for n, fn in MIGRATIONS if n > v]


def migrate(con, path=None, backup=True):
    """Applique les migrations manquantes ; renvoie la liste des versions jouées.

    `path` (fichier de la base) active la sauvegarde préalable d'une base existante."""
    current = get_version(con)
    if current > LATEST:
        raise DatabaseTooNew(
            f"database schema v{current} is newer than this Ludodex (v{LATEST}); update Ludodex")
    todo = pending(con)
    if not todo:
        return []
    if backup and path is not None and _has_data(con):
        _backup(con, path, current)
    applied = []
    saved = con.isolation_level
    con.isolation_level = None          # transactions explicites : DDL et version vont ensemble
    try:
        for n, fn in todo:
            con.execute("BEGIN")
            try:
                fn(con)
                con.execute(f"PRAGMA user_version = {int(n)}")
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
            applied.append(n)
    finally:
        con.isolation_level = saved
    return applied
