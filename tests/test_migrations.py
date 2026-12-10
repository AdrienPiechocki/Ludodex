import sqlite3

import pytest

from core import migrations as M
from core.db import SCHEMA


def _con(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def test_fresh_db_reaches_latest(tmp_path):
    p = tmp_path / "games.db"
    con = _con(p)
    assert M.migrate(con, p) == [n for n, _ in M.MIGRATIONS]
    assert M.get_version(con) == M.LATEST
    assert {"hltb_main", "hltb_id"} <= M.columns(con, "games")
    assert "state" in M.columns(con, "achievements")
    assert not list(tmp_path.glob("games.db.pre-v*"))      # base neuve : rien à sauvegarder


def test_idempotent(tmp_path):
    p = tmp_path / "games.db"
    con = _con(p)
    M.migrate(con, p)
    assert M.migrate(con, p) == []


def test_legacy_db_is_upgraded_and_backed_up(tmp_path):
    """Base d'avant le versionnage : schéma d'origine, user_version = 0, données présentes."""
    p = tmp_path / "games.db"
    con = _con(p)
    for stmt in M.statements(SCHEMA):
        con.execute(stmt)
    con.execute("INSERT INTO games (source, ext_id, name) VALUES ('steam', '1', 'Old game')")
    con.commit()
    assert M.get_version(con) == 0
    assert M.migrate(con, p)[0] == 1
    assert con.execute("SELECT name FROM games").fetchone()["name"] == "Old game"
    assert {"cover_src", "hltb_main", "playtime_min"} <= M.columns(con, "games")
    assert len(list(tmp_path.glob("games.db.pre-v0-*"))) == 1


def test_failed_migration_rolls_back(tmp_path, monkeypatch):
    p = tmp_path / "games.db"
    con = _con(p)
    M.migrate(con, p)
    before = M.LATEST

    def boom(c):
        c.execute("ALTER TABLE games ADD COLUMN zzz TEXT")
        raise RuntimeError("boom")

    monkeypatch.setattr(M, "MIGRATIONS", M.MIGRATIONS + [(99, boom)])
    monkeypatch.setattr(M, "LATEST", 99)
    with pytest.raises(RuntimeError):
        M.migrate(con, p)
    assert M.get_version(con) == before
    assert "zzz" not in M.columns(con, "games")


def test_newer_db_refused(tmp_path):
    p = tmp_path / "games.db"
    con = _con(p)
    con.execute("PRAGMA user_version = 999")
    with pytest.raises(M.DatabaseTooNew):
        M.migrate(con, p)


def test_backups_pruned(tmp_path):
    p = tmp_path / "games.db"
    con = _con(p)
    con.execute("CREATE TABLE t (x)")
    for i in range(5):
        M._backup(con, p, i)
    assert len(list(tmp_path.glob("games.db.pre-v*"))) == 3


def test_single_note_becomes_first_of_game_notes(tmp_path):
    """m_14 : l'ancienne note unique (`games.notes`) devient la première note du jeu."""
    p = tmp_path / "games.db"
    con = _con(p)
    for n, fn in M.MIGRATIONS:
        if n > 13:
            break
        fn(con)
    con.execute("PRAGMA user_version = 13")
    con.execute("INSERT INTO games (source, ext_id, name, notes) VALUES ('custom', 'a', 'A', 'mes notes')")
    con.execute("INSERT INTO games (source, ext_id, name, notes) VALUES ('custom', 'b', 'B', '  ')")
    con.commit()
    assert M.migrate(con, p) == list(range(14, M.LATEST + 1))
    rows = con.execute("SELECT g.name, n.body, n.title FROM game_notes n JOIN games g ON g.id=n.game_id").fetchall()
    assert [(r["name"], r["body"], r["title"]) for r in rows] == [("A", "mes notes", "")]
    assert con.execute("SELECT COUNT(*) FROM games WHERE notes != ''").fetchone()[0] == 0   # colonne vidée (plus lue)
    assert "captures" in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_legacy_game_notes_table_is_kept_and_imported(tmp_path):
    """Base portant la table `game_notes` de l'ancienne fonction (retirée) : renommée, notes reprises."""
    p = tmp_path / "games.db"
    con = _con(p)
    for n, fn in M.MIGRATIONS:
        if n > 13:
            break
        fn(con)
    con.execute("PRAGMA user_version = 13")
    con.execute("""CREATE TABLE game_notes (id INTEGER PRIMARY KEY, game_id INTEGER NOT NULL, steam_id TEXT NOT NULL
        DEFAULT '', title TEXT NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '', modified INTEGER NOT NULL
        DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, migrated INTEGER NOT NULL DEFAULT 0)""")
    gid = con.execute("INSERT INTO games (source, ext_id, name, notes) VALUES ('custom', 's', 'S', 'unique')").lastrowid
    con.executemany("INSERT INTO game_notes (game_id, title, content, deleted) VALUES (?,?,?,?)",
                    [(gid, "Un", "texte 1", 0), (gid, "Effacée", "x", 1), (gid, "Deux", "texte 2", 0), (999, "orphelin", "y", 0)])
    con.commit()
    assert M.migrate(con, p) == list(range(14, M.LATEST + 1))
    rows = con.execute("SELECT title, body, position FROM game_notes WHERE game_id=? ORDER BY position", (gid,)).fetchall()
    assert [tuple(r) for r in rows] == [("Un", "texte 1", 0), ("Deux", "texte 2", 1), ("", "unique", 2)]
    assert con.execute("SELECT COUNT(*) FROM game_notes_legacy").fetchone()[0] == 4    # ancienne table intacte


def test_legacy_soft_deleted_games_are_really_deleted(tmp_path):
    """Les fiches supprimées à l'ancienne (`removed=1`) sont effacées, pour que
    l'importation puisse rajouter le jeu ; les autres restent intactes."""
    p = tmp_path / "games.db"
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    M.migrate(con, p)
    con.execute("INSERT INTO games (id, source, ext_id, name, removed) VALUES (1, 'itch', 'c1', 'Type Help', 1)")
    con.execute("INSERT INTO games (id, source, ext_id, name) VALUES (2, 'itch', 'c2', 'Gardé')")
    con.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (1, 10, 70, 1), (2, 10, 70, 1)")
    con.execute("INSERT INTO settings (key, value) VALUES ('ra_game_1', '5')")
    con.execute("PRAGMA user_version = 19")
    con.commit()
    assert M.migrate(con, p) == list(range(20, M.LATEST + 1))
    assert [r["name"] for r in con.execute("SELECT name FROM games")] == ["Gardé"]
    assert [r["game_id"] for r in con.execute("SELECT game_id FROM sessions")] == [2]
    assert con.execute("SELECT COUNT(*) FROM settings WHERE key='ra_game_1'").fetchone()[0] == 0


def test_favorites_auto_collection(tmp_path):
    from core import db as D, game_collections as GC
    p = tmp_path / "games.db"
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    M.migrate(con, p)
    D.ensure_auto_collections(con)
    con.execute("INSERT INTO games (id, source, ext_id, name) VALUES (1, 'itch', 'a', 'A'), (2, 'itch', 'b', 'B')")
    cid = con.execute("SELECT id FROM collections WHERE auto_source='favorite'").fetchone()["id"]
    assert GC.collection_game_ids(con, cid) == set()
    GC.set_favorite(con, 1, True)
    assert GC.collection_game_ids(con, cid) == {1}
    GC.set_favorite(con, 1, False)
    assert GC.collection_game_ids(con, cid) == set()
