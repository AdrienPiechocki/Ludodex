"""Bibliothèque itch : jeux possédés importés, et une seule fiche par jeu quoi qu'il arrive
(installé, désinstallé, réinstallé sous un nouveau cave)."""
import sqlite3

import pytest

from core import importers, launch
from core.migrations import migrate


@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    return c


@pytest.fixture
def butler(tmp_path, monkeypatch):
    db = tmp_path / "butler.db"
    b = sqlite3.connect(db)
    b.executescript("""
        CREATE TABLE games (id INTEGER PRIMARY KEY, url TEXT, title TEXT, classification TEXT);
        CREATE TABLE caves (id TEXT PRIMARY KEY, game_id INTEGER, seconds_run INTEGER, last_touched_at DATETIME);
        CREATE TABLE download_keys (id INTEGER PRIMARY KEY, game_id INTEGER, owner_id INTEGER);
        INSERT INTO games VALUES (1, 'https://a.itch.io/jeu', 'Jeu', 'game'),
                                 (2, 'https://a.itch.io/bd', 'BD', 'book'),
                                 (3, 'https://a.itch.io/autre', 'Autre', 'game');
        INSERT INTO download_keys VALUES (10, 1, 7), (11, 2, 7), (12, 3, 7);
    """)
    b.commit()
    b.close()
    monkeypatch.setattr(importers, "ITCH_DBS", [db])
    monkeypatch.setattr(launch, "ITCH_DBS", [db])

    def run(sql=""):
        if sql:
            b = sqlite3.connect(db)
            b.executescript(sql)
            b.commit()
            b.close()
    return run


def itch(con):
    return {r["ext_id"]: (r["name"], r["installed"], r["status"])
            for r in con.execute("SELECT * FROM games WHERE source='itch'")}


def test_owned_games_imported_not_installed_and_installable(con, butler, monkeypatch):
    importers.import_itch(con)
    assert itch(con) == {"game:1": ("Jeu", 0, "backlog"), "game:3": ("Autre", 0, "backlog")}  # pas le livre
    monkeypatch.setattr(launch, "uri_command", lambda uri: [uri])
    g = con.execute("SELECT * FROM games WHERE ext_id='game:1'").fetchone()
    assert launch.install_command(g) == ["itch://install?game_id=1"]


def test_one_entry_through_install_uninstall_reinstall(con, butler):
    importers.import_itch(con)
    con.execute("UPDATE games SET status='en_cours' WHERE ext_id='game:1'")  # l'utilisateur l'a classé
    butler("INSERT INTO caves VALUES ('cave-a', 1, 600, NULL)")
    importers.import_itch(con)
    assert itch(con) == {"cave-a": ("Jeu", 1, "en_cours"), "game:3": ("Autre", 0, "backlog")}
    butler("DELETE FROM caves")                       # désinstallé : la fiche reste, non installée
    importers.import_itch(con)
    assert itch(con) == {"cave-a": ("Jeu", 0, "en_cours"), "game:3": ("Autre", 0, "backlog")}
    butler("INSERT INTO caves VALUES ('cave-b', 1, 0, NULL)")  # réinstallé : nouveau cave, même fiche
    importers.import_itch(con)
    assert itch(con) == {"cave-b": ("Jeu", 1, "en_cours"), "game:3": ("Autre", 0, "backlog")}
