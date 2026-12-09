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


def test_notes_backup_zip(tmp_path):
    import zipfile
    from core import notes_backup as NB
    con = P.db()
    con.execute("DELETE FROM game_notes")
    con.commit()
    a, b, c = _game(con, "Hades: <v2>"), _game(con, "Celeste"), _game(con, "Vide")
    P.save_note(con, a, None, "premier")
    n2 = P.add_note(con, a, "Boss/Phase")
    P.save_note(con, a, n2, "# phase 2")
    P.add_note(con, a, "Boss_Phase", "doublon")                  # même nom de fichier après nettoyage
    P.save_note(con, b, None, "é\nnote")
    P.add_note(con, c, "", "   ")                                # vierge : ignorée
    path = tmp_path / "notes.zip"
    assert NB.backup(con, path) == (2, 4)
    with zipfile.ZipFile(path) as z:
        assert sorted(z.namelist()) == ["Celeste/Note 1.md", "Hades_ _v2_/Boss_Phase (2).md",
                                        "Hades_ _v2_/Boss_Phase.md", "Hades_ _v2_/Note 1.md"]
        assert z.read("Hades_ _v2_/Boss_Phase.md").decode() == "# phase 2"
        assert z.read("Celeste/Note 1.md").decode() == "é\nnote"
    assert NB.safe_name("CON", "x") == "_CON" and NB.safe_name("...", "x") == "x"
    con.execute("DELETE FROM game_notes")
    con.commit()
    assert NB.backup(con, tmp_path / "vide.zip") == (0, 0) and not (tmp_path / "vide.zip").exists()


def test_notes_restore_is_additive(tmp_path):
    import zipfile
    from core import notes_backup as NB
    from i18n import tr
    con = P.db()
    con.execute("DELETE FROM game_notes")
    con.commit()
    a, b = _game(con, "Restore: <A>"), _game(con, "Restore B")
    P.save_note(con, a, None, "premier")
    n2 = P.add_note(con, a, "Boss/Phase", "# phase 2")
    P.save_note(con, b, None, "é\nnote")
    path = tmp_path / "notes.zip"
    NB.backup(con, path)
    # même base : rien de nouveau
    assert NB.restore(con, path) == {"added": 0, "skipped": 3, "games": 0, "unknown": 0}
    assert len(P.notes_of(con, a)) == 2
    # base vidée : tout revient, titres compris ; « Note 1 » redevient une note sans titre
    con.execute("DELETE FROM game_notes")
    con.commit()
    r = NB.restore(con, path)
    assert r == {"added": 3, "skipped": 0, "games": 2, "unknown": 0}
    notes = P.notes_of(con, a)
    assert [(n["title"], n["body"]) for n in notes] == [("", "premier"), ("Boss_Phase", "# phase 2")]
    # note modifiée depuis : l'ancienne version est ajoutée à côté, jamais écrasée
    P.save_note(con, a, notes[1]["id"], "édité")
    assert NB.restore(con, path)["added"] == 1
    assert [n["title"] for n in P.notes_of(con, a)] == ["", "Boss_Phase", f"Boss_Phase ({tr('backup')})"]
    # dossier inconnu, fichier étranger et archive invalide
    odd = tmp_path / "odd.zip"
    with zipfile.ZipFile(odd, "w") as z:
        z.writestr("Inconnu/Note 1.md", "x")
        z.writestr("readme.txt", "x")
        z.writestr("../../evil/Note 1.md", "x")
    assert NB.restore(con, odd) == {"added": 0, "skipped": 0, "games": 0, "unknown": 1}
    bad = tmp_path / "bad.zip"
    bad.write_text("pas un zip")
    import pytest
    with pytest.raises(ValueError):
        NB.restore(con, bad)
