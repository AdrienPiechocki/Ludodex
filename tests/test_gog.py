"""Succès GOG : connexion propre, client_id du jeu, lecture et stockage (réseau simulé)."""
import sqlite3
import urllib.parse

import pytest

from core import gog, keystore, tracker
from core.migrations import migrate


@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    gog._TOKEN.clear()
    yield c
    gog.gog_logout(c)


def _game(con, ext, name="Jeu", installed=1, playtime=0):
    cur = con.execute("INSERT INTO games (source, ext_id, name, installed, playtime_min) "
                      "VALUES ('heroic', ?, ?, ?, ?)", (ext, name, installed, playtime))
    con.commit()
    return cur.lastrowid


ITEMS = [
    {"achievement_key": "WIN", "name": "Victoire", "description": "Finir le jeu",
     "image_url_unlocked": "u.png", "visible": True, "date_unlocked": "2024-05-01T12:00:00+0000"},
    {"achievement_key": "SECRET", "name": "Secret", "description": "…",
     "visible": False, "date_unlocked": None},
]


class FakeGog:
    """Répond comme auth.gog.com, content-system et gameplay.gog.com."""

    def __init__(self, items=ITEMS, client="CID"):
        self.items, self.client, self.calls = items, client, []

    def __call__(self, url, headers=None):
        self.calls.append((url, dict(headers or {})))
        u = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(u.query)
        if u.netloc == "auth.gog.com":
            if q.get("grant_type") == ["authorization_code"]:
                assert q["code"] == ["ABC"]
            return {"access_token": "AT", "refresh_token": "RT2", "expires_in": 3600, "user_id": "42"}
        if "/builds" in u.path:
            return {"items": [{"link": "https://cdn/manifest"}]} if self.client else {"items": []}
        if url == "https://cdn/manifest":
            return {"clientId": self.client}
        if u.netloc == "gameplay.gog.com":
            assert headers["Authorization"] == "Bearer AT"
            return {"total_count": len(self.items), "items": self.items}
        raise AssertionError(url)


def test_code_from_pasted_address():
    assert gog.gog_code_from("https://embed.gog.com/on_login_success?origin=client&code=XYZ") == "XYZ"
    assert gog.gog_code_from("  XYZ ") == "XYZ"
    assert gog.gog_code_from("https://embed.gog.com/on_login_success?origin=client") == ""


def test_login_stores_refresh_token_privately(con):
    f = FakeGog()
    gog.gog_login(con, "https://embed.gog.com/on_login_success?origin=client&code=ABC", fetch=f)
    assert gog.gog_logged_in(con) and gog.gog_user_id(con) == "42"
    assert keystore.read("gog_refresh") == "RT2"
    assert "RT2" not in [r[1] for r in con.execute("SELECT * FROM settings")]


def test_sync_game_reads_and_stores(con):
    f = FakeGog()
    gog.gog_login(con, "ABC", fetch=f)
    gid = _game(con, "1207658924")
    assert gog.sync_gog_game(con, gid, fetch=f) == 2
    rows = {a["ach_id"]: a for a in gog.gog_achievements(con, gid)}
    assert rows["WIN"]["earned_at"] == 1714564800 and rows["WIN"]["icon"] == "u.png"
    assert rows["SECRET"]["earned_at"] == 0 and rows["SECRET"]["hidden"] == 1
    # le client_id est mis en cache : pas de second passage par content-system
    n = sum("/builds" in u for u, _ in f.calls)
    gog.sync_gog_game(con, gid, fetch=f)
    assert sum("/builds" in u for u, _ in f.calls) == n
    assert tracker.completion(con, gid) == (1.0, 2)
    assert any(r[0] == gid and r[5] for r in tracker.achievement_games(con))
    assert tracker.filter_sort_game_rows(tracker.achievement_games(con), {}, source="gog")


def test_epic_games_are_not_gog(con):
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('heroic', 'Fennec', 'X')").lastrowid
    with pytest.raises(gog.GogError):
        gog.sync_gog_game(con, gid, fetch=FakeGog())


def test_sync_all_keeps_games_never_installed(con):
    f = FakeGog(items=[dict(ITEMS[1])])          # rien de débloqué
    gog.gog_login(con, "ABC", fetch=f)
    joue = _game(con, "1", "Installé", installed=1)
    jamais = _game(con, "2", "Jamais lancé", installed=0)
    assert gog.sync_gog_games(con, fetch=f) == 2
    assert gog.has_gog(con, joue) and gog.has_gog(con, jamais)


def test_sync_all_remembers_games_without_achievements(con):
    f = FakeGog(items=[])
    gog.gog_login(con, "ABC", fetch=f)
    _game(con, "5", "Sans succès", installed=0)
    assert gog.sync_gog_games(con, fetch=f) == 0
    avant = len(f.calls)
    assert gog.sync_gog_games(con, fetch=f) == 0
    assert len(f.calls) - avant <= 2               # session seulement, plus le jeu


def test_game_without_build_has_no_achievements(con):
    f = FakeGog(client="")
    gog.gog_login(con, "ABC", fetch=f)
    gid = _game(con, "3")
    assert gog.sync_gog_game(con, gid, fetch=f) == 0
    assert con.execute("SELECT value FROM settings WHERE key='gog_client_3'").fetchone()[0] == gog.NO_CLIENT


def test_no_session_is_an_auth_error(con):
    gid = _game(con, "4")
    with pytest.raises(gog.GogAuthError):
        gog.sync_gog_game(con, gid, fetch=FakeGog())
