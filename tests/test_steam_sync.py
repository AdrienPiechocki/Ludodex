"""Synchro Steam groupée : tous les jeux, installés ou non (réseau simulé)."""
import sqlite3

from core import steam
from core.migrations import migrate


def _con(monkeypatch, succes):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    monkeypatch.setattr(steam, "steam_api_key", lambda con=None: "KEY")
    monkeypatch.setattr(steam, "steam_id64", lambda con=None: "765")
    appels = []

    def faux(con, gid, fetch=None):
        appels.append(gid)
        achs = [{"ach_id": "A", "title": "A", "description": "", "earned_at": 0}] if succes.get(gid) else []
        steam.save_steam_achievements(con, gid, achs)
        return len(achs)
    monkeypatch.setattr(steam, "sync_steam_game", faux)
    return c, appels


def _game(con, ext, installed=0, playtime=0, removed=0):
    cur = con.execute("INSERT INTO games (source, ext_id, name, installed, playtime_min, removed) "
                      "VALUES ('steam', ?, ?, ?, ?, ?)", (ext, ext, installed, playtime, removed))
    con.commit()
    return cur.lastrowid


def test_never_installed_game_is_fetched(monkeypatch):
    succes = {}
    con, appels = _con(monkeypatch, succes)
    jamais = _game(con, "599140")
    succes[jamais] = True
    assert steam.sync_steam_games(con) == 1
    assert appels == [jamais]


def test_game_without_achievements_is_asked_once(monkeypatch):
    con, appels = _con(monkeypatch, {})
    gid = _game(con, "10")
    assert steam.sync_steam_games(con) == 0
    assert steam.sync_steam_games(con) == 0
    assert appels == [gid]


def test_removed_game_is_skipped(monkeypatch):
    con, appels = _con(monkeypatch, {})
    _game(con, "20", removed=1)
    steam.sync_steam_games(con)
    assert appels == []
