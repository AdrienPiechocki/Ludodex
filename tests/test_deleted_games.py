"""Corbeille : la liste des jeux supprimés, et « Restaurer » qui les remet (démasqués) dans la bibliothèque."""
import sqlite3

from core import games
from core.migrations import migrate


def test_deleted_games_listed_and_restored_unhidden():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    for name, hidden in (("zeta", 1), ("Alpha", 0), ("Gardé", 0)):
        con.execute("INSERT INTO games (source, ext_id, name, hidden) VALUES ('retroarch', ?, ?, ?)", (name, name, hidden))
    ids = {r["name"]: r["id"] for r in con.execute("SELECT id, name FROM games")}
    games.delete_game(con, ids["zeta"])
    games.delete_game(con, ids["Alpha"])
    assert [g["name"] for g in games.deleted_games(con)] == ["Alpha", "zeta"]
    assert games.restore_game(con, ids["zeta"])
    assert not games.restore_game(con, ids["zeta"])          # déjà là : rien à faire
    assert not games.restore_game(con, ids["Gardé"])
    g = con.execute("SELECT removed, hidden FROM games WHERE id=?", (ids["zeta"],)).fetchone()
    assert (g["removed"], g["hidden"]) == (0, 0)
    assert [g["name"] for g in games.deleted_games(con)] == ["Alpha"]
