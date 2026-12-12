import json

from core import importers


def test_runtime_file_is_found_from_the_installation_flag(tmp_path, monkeypatch):
    """`ext_id["f"]` est le drapeau natif / Flatpak posé par l'importation, pas un chemin."""
    log = tmp_path / "playlists/logs/mGBA/Jeu.lrtl"
    log.parent.mkdir(parents=True)
    log.write_text("{}")
    monkeypatch.setattr(importers, "RETRO_DIRS", [(1, tmp_path)])
    ext = {"f": 1, "core": "mgba_libretro.so", "content": "/roms/Jeu.gba"}
    assert importers.runtime_path_for(json.dumps(ext)) == str(log)
    assert importers.runtime_path_for(json.dumps({**ext, "f": 0})) is None
    assert importers.runtime_path_for("illisible") is None
