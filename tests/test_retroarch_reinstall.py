"""RetroArch : « Installer » remet la ROM dans sa playlist, et la fiche reste la même."""
import json
import sqlite3

import pytest

from core import importers, launch
from core.migrations import migrate


@pytest.fixture
def env(tmp_path, monkeypatch):
    base = tmp_path / "retroarch"
    pl = base / "playlists"
    pl.mkdir(parents=True)
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "Jeu.gba").write_text("x")
    (roms / "Autre.gba").write_text("x")
    core = "/cores/mgba_libretro.so"
    (pl / "Nintendo - Game Boy Advance.lpl").write_text(json.dumps({
        "version": "1.5", "default_core_path": "", "items": [
            {"path": str(roms / "Autre.gba"), "label": "Autre", "core_path": core, "core_name": "mGBA"}]}))
    (pl / "Sega - Mega Drive.lpl").write_text(json.dumps({"items": [
        {"path": "/x.md", "label": "X", "core_path": "/cores/genesis.so", "core_name": "Genesis"}]}))
    monkeypatch.setattr(launch, "RETRO_DIRS", [(0, base)])
    monkeypatch.setattr(importers, "RETRO_DIRS", [(0, base)])
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    ext = json.dumps({"f": 0, "core": core, "content": str(roms / "Jeu.gba")}, sort_keys=True)
    con.execute("INSERT INTO games (source, ext_id, name, installed, status) VALUES ('retroarch', ?, 'Jeu', 0, 'en_cours')",
                (ext,))
    return con, pl, roms


def game(con):
    return con.execute("SELECT * FROM games WHERE source='retroarch' AND name='Jeu'").fetchone()


def labels(pl, name="Nintendo - Game Boy Advance.lpl"):
    return [(i["label"], i["path"]) for i in json.loads((pl / name).read_text())["items"]]


def test_install_button_offered(env):
    con, _pl, _roms = env
    assert launch.install_command(game(con)) is not None


def test_reinstall_rom_still_there_goes_back_to_its_core_playlist(env):
    con, pl, roms = env
    assert launch.retroarch_reinstall(con, game(con))
    assert labels(pl)[-1] == ("Jeu", str(roms / "Jeu.gba"))
    item = json.loads((pl / "Nintendo - Game Boy Advance.lpl").read_text())["items"][-1]
    assert item["core_name"] == "mGBA" and item["db_name"] == "Nintendo - Game Boy Advance.lpl"
    assert game(con)["installed"] == 1
    assert launch.retroarch_reinstall(con, game(con))                 # deux fois : pas de doublon
    assert len(labels(pl)) == 2
    importers.import_retroarch(con)                                    # l'import retrouve la même fiche
    assert [(r["name"], r["installed"], r["status"]) for r in
            con.execute("SELECT * FROM games WHERE source='retroarch' ORDER BY name")] == \
        [("Autre", 1, "backlog"), ("Jeu", 1, "en_cours")]


def test_reinstall_from_another_file_follows_the_rom(env):
    con, pl, roms = env
    (roms / "Jeu.gba").rename(roms / "Jeu (déplacé).gba")
    assert not launch.retroarch_reinstall(con, game(con))             # ROM disparue : il faut un fichier
    assert launch.retroarch_reinstall(con, game(con), str(roms / "Jeu (déplacé).gba"))
    assert json.loads(game(con)["ext_id"])["content"] == str(roms / "Jeu (déplacé).gba")
    importers.import_retroarch(con)
    assert con.execute("SELECT COUNT(*) FROM games WHERE source='retroarch' AND name LIKE 'Jeu%'").fetchone()[0] == 1


def test_unknown_core_gets_a_ludodex_playlist(env):
    con, pl, _roms = env
    g = dict(game(con))
    d = json.loads(g["ext_id"])
    d["core"] = "/cores/inconnu_libretro.so"
    g["ext_id"] = json.dumps(d, sort_keys=True)
    con.execute("UPDATE games SET ext_id=? WHERE id=?", (g["ext_id"], g["id"]))
    assert launch.retroarch_reinstall(con, game(con))
    item = json.loads((pl / "Ludodex.lpl").read_text())["items"][0]
    assert (item["label"], item["core_name"]) == ("Jeu", "inconnu")
