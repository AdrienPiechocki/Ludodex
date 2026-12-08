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


def test_deleting_game_really_deletes_it():
    """Supprimer efface tout : fiche, notes, sessions, succès, collections, réglages, jaquette."""
    con = P.db()
    gid = _game(con, "notes-del")
    P.add_note(con, gid, body="z")
    con.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?, 1000, 4600, 60)", (gid,))
    con.execute("INSERT INTO tracker_logs (game_id, log_path) VALUES (?, '/l')", (gid,))
    P.set_setting(con, f"ra_game_{gid}", "123")
    P.set_setting(con, f"ra_game_{gid}0", "garde")                 # un autre jeu (id gid*10)
    jaquette = P.covers_dir() / f"{gid}.jpg"
    jaquette.parent.mkdir(parents=True, exist_ok=True)
    jaquette.write_bytes(b"x")
    con.execute("UPDATE games SET cover_path=? WHERE id=?", (jaquette.name, gid))
    con.commit()
    assert P.delete_game(con, gid)
    for t in ("games WHERE id", "game_notes WHERE game_id", "sessions WHERE game_id", "tracker_logs WHERE game_id"):
        assert con.execute(f"SELECT COUNT(*) FROM {t}=?", (gid,)).fetchone()[0] == 0, t
    assert P.get_setting(con, f"ra_game_{gid}") == "" and P.get_setting(con, f"ra_game_{gid}0") == "garde"
    assert not jaquette.exists()
    assert not P.delete_game(con, gid)
