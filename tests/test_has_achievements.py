"""Lien « Succès » de la fiche : un suivi configuré suffit, même sans progression."""
import sqlite3

from core import tracker
from core.db import has_achievements, set_setting
from core.migrations import migrate


def _con():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    return c


def _game(con):
    cur = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'x', 'Jeu')")
    return con.execute("SELECT * FROM games WHERE id=?", (cur.lastrowid,)).fetchone()


def test_nothing_means_no_link():
    con = _con()
    assert not has_achievements(con, _game(con))


def test_tracker_without_progress_has_link():
    con = _con()
    g = _game(con)
    tracker.set_tracker(con, g["id"], "/x/jeu-achievements.yaml", "/x/ludodex.log")
    assert has_achievements(con, g)


def test_ra_link_without_cache_has_link():
    con = _con()
    g = _game(con)
    set_setting(con, f"ra_game_{g['id']}", "1234")
    assert has_achievements(con, g)


def test_cached_rows_still_count():
    con = _con()
    g = _game(con)
    con.execute("INSERT INTO steam_achievements (game_id, ach_id) VALUES (?, 'A')", (g["id"],))
    assert has_achievements(con, g)


def _src_game(con, source, ext):
    cur = con.execute("INSERT INTO games (source, ext_id, name) VALUES (?, ?, 'Jeu')", (source, ext))
    return con.execute("SELECT * FROM games WHERE id=?", (cur.lastrowid,)).fetchone()


def test_remote_source_needs_credentials(monkeypatch):
    from core import gog, steam
    con = _con()
    s, g, e = _src_game(con, "steam", "1020470"), _src_game(con, "heroic", "1744110647"), _src_game(con, "heroic", "Fortnite")
    monkeypatch.setattr(steam, "steam_api_key", lambda con=None: "")
    monkeypatch.setattr(gog, "gog_logged_in", lambda con: False)
    assert tracker.remote_achievement_source(con, s) is None
    assert tracker.remote_achievement_source(con, g) is None
    monkeypatch.setattr(steam, "steam_api_key", lambda con=None: "k")
    monkeypatch.setattr(steam, "steam_id64", lambda con: "765")
    monkeypatch.setattr(gog, "gog_logged_in", lambda con: True)
    assert tracker.remote_achievement_source(con, s) == "steam"
    assert tracker.remote_achievement_source(con, g) == "gog"
    assert tracker.remote_achievement_source(con, e) is None      # Epic : pas de succès GOG


def test_fetch_remote_stores_gog_achievements(monkeypatch):
    from core import gog
    con = _con()
    g = _src_game(con, "heroic", "1744110647")
    monkeypatch.setattr(gog, "gog_logged_in", lambda con: True)
    monkeypatch.setattr(gog, "fetch_gog_achievements", lambda con, pid, fetch=None: [
        {"ach_id": "A", "title": "Catch", "description": "", "icon": "", "hidden": 0, "earned_at": 0}])
    assert tracker.fetch_remote_achievements(con, g["id"]) == 1
    assert has_achievements(con, g)
