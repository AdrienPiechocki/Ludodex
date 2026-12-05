"""Liens « Voir dans le magasin » des jeux Epic et GOG importés par Heroic."""
import urllib.error

import pytest

from core import db, pick, tags


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "games.db")
    c = db.db()
    yield c
    c.close()


def _game(con, ext, name="Jeu", url=""):
    gid = con.execute("INSERT INTO games (source, ext_id, name, store_url) VALUES ('heroic', ?, ?, ?)",
                      (ext, name, url)).lastrowid
    return con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()


def test_epic_page_ignores_heroic_guess(con):
    url = pick.store_page(_game(con, "huddle", "Les Sims™ 4",
                                "https://www.epicgames.com/store/product/les-sims-4"))
    assert url.startswith("https://store.epicgames.com/")
    assert "/browse?q=Les%20Sims%204&" in url


def test_gog_page_before_and_after_resolution(con):
    g = _game(con, "1207658682", "Gothic")
    assert pick.store_page(g).endswith("/games?query=Gothic")
    epic = _game(con, "huddle")
    asked = []

    def fetch(pid):
        asked.append(pid)
        return "https://www.gog.com/game/gothic"

    assert tags.fetch_gog_links(con, delay=0, fetch=fetch) == 1
    assert asked == [g["ext_id"]] and epic["ext_id"] not in asked
    g = con.execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
    assert pick.store_page(g) == "https://www.gog.com/game/gothic"
    assert tags.fetch_gog_links(con, delay=0, fetch=fetch) == 0  # une seule fois


def test_gog_links_stop_when_offline(con):
    _game(con, "1")
    _game(con, "2")
    asked = []

    def fetch(pid):
        asked.append(pid)
        raise urllib.error.URLError("offline")

    assert tags.fetch_gog_links(con, delay=0, fetch=fetch) == 0
    assert len(asked) == 1
