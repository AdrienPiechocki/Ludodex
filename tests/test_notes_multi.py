"""Plusieurs notes par jeu (table game_notes) : API de core.db."""
import picker as P


def _game(con, name="N"):
    cur = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', ?, ?)", (name, name))
    con.commit()
    return cur.lastrowid


def test_notes_crud_and_order():
    con = P.db()
    gid = _game(con, "notes-crud")
    assert P.notes_of(con, gid) == [] and not P.has_note(con, gid) and P.get_note(con, gid) == ""
    assert P.save_note(con, gid, None, "   ") is None          # note vierge non créée
    a = P.save_note(con, gid, None, "premier")
    b = P.add_note(con, gid, "Boss")
    assert [n["id"] for n in P.notes_of(con, gid)] == [a, b]
    assert P.has_note(con, gid)
    P.save_note(con, gid, b, "phase 2")
    P.rename_note(con, a, "  Quêtes ")
    notes = P.notes_of(con, gid)
    assert [(n["title"], n["body"]) for n in notes] == [("Quêtes", "premier"), ("Boss", "phase 2")]
    assert P.get_note(con, gid) == "## Quêtes\n\npremier\n\n## Boss\n\nphase 2"
    P.delete_note(con, a)
    assert [n["id"] for n in P.notes_of(con, gid)] == [b]
    assert P.get_note(con, gid) == "phase 2"


def test_set_note_writes_first_note_and_label():
    con = P.db()
    gid = _game(con, "notes-set")
    P.set_note(con, gid, "x")
    P.set_note(con, gid, "y")
    notes = P.notes_of(con, gid)
    assert len(notes) == 1 and notes[0]["body"] == "y"
    assert P.note_label({"title": ""}, 1) == P.tr("Note {n}", n=2)
    assert P.note_label({"title": "Carte"}, 0) == "Carte"


def test_deleting_game_keeps_its_history():
    """Supprimer retire de la bibliothèque, mais notes et sessions restent (rétro, succès)."""
    con = P.db()
    gid = _game(con, "notes-del")
    P.add_note(con, gid, body="z")
    con.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?, 1000, 4600, 60)", (gid,))
    assert P.delete_game(con, gid)
    assert con.execute("SELECT removed FROM games WHERE id=?", (gid,)).fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM game_notes WHERE game_id=?", (gid,)).fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM sessions WHERE game_id=?", (gid,)).fetchone()[0] == 1
