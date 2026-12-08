"""Désinstallation des jeux Heroic : GOG (comme Heroic, faute de commande gogdl) et Epic."""
import json
import subprocess
import sys

from core import launch, platform


def _gog_setup(tmp_path, monkeypatch):
    heroic = tmp_path / "heroic"
    (heroic / "gog_store").mkdir(parents=True)
    jeux = tmp_path / "Jeux" / "Heroic"
    for nom in ("TUNIC", "Inscryption"):
        (jeux / nom).mkdir(parents=True)
        (jeux / nom / "game.bin").write_text("x")
    f = heroic / "gog_store" / "installed.json"
    f.write_text(json.dumps({"installed": [
        {"appName": "1716751705", "install_path": str(jeux / "TUNIC"), "is_dlc": False},
        {"appName": "1224800338", "install_path": str(jeux / "Inscryption"), "is_dlc": False}]}))
    monkeypatch.setattr(platform, "heroic_dirs", lambda *a, **k: [heroic])
    monkeypatch.setattr(platform, "legendary_dirs", lambda *a, **k: [tmp_path / "nolegendary"])
    return f, jeux


def test_gog_uninstall_removes_folder_and_entry(tmp_path, monkeypatch):
    f, jeux = _gog_setup(tmp_path, monkeypatch)
    cmd = launch.uninstall_command({"source": "heroic", "ext_id": "1716751705"})
    assert cmd[:2] == ["python3", "-c"] and cmd[-2:] == [str(f), "1716751705"]
    subprocess.run([sys.executable, *cmd[1:]], check=True)
    assert not (jeux / "TUNIC").exists()
    assert (jeux / "Inscryption" / "game.bin").exists()
    assert [g["appName"] for g in json.loads(f.read_text())["installed"]] == ["1224800338"]


def test_gog_not_installed_has_no_uninstall(tmp_path, monkeypatch):
    _gog_setup(tmp_path, monkeypatch)
    assert launch.uninstall_command({"source": "heroic", "ext_id": "1453298883"}) is None


def test_gog_uninstall_never_removes_home(tmp_path, monkeypatch):
    f, _jeux = _gog_setup(tmp_path, monkeypatch)
    home = tmp_path / "home"
    (home / "keep").mkdir(parents=True)
    f.write_text(json.dumps({"installed": [{"appName": "1", "install_path": str(home)}]}))
    monkeypatch.setenv("HOME", str(home))
    cmd = launch.uninstall_command({"source": "heroic", "ext_id": "1"})
    subprocess.run([sys.executable, *cmd[1:]], check=True)
    assert (home / "keep").exists()


def test_epic_uses_heroic_bundled_legendary(tmp_path, monkeypatch):
    leg = tmp_path / "legendary"
    leg.mkdir()
    (leg / "installed.json").write_text(json.dumps({"Fennec": {"app_name": "Fennec", "title": "Rocket"}}))
    monkeypatch.setattr(platform, "legendary_dirs", lambda *a, **k: [leg])
    monkeypatch.setattr(launch, "which_bin", lambda nom: False)
    binaire = tmp_path / "bin" / "legendary"
    binaire.parent.mkdir()
    binaire.write_text("#!/bin/sh\n")
    binaire.chmod(0o755)
    monkeypatch.setattr(launch, "HEROIC_BIN_DIRS", (str(binaire.parent),))
    cmd = launch.uninstall_command({"source": "heroic", "ext_id": "Fennec"})
    assert cmd == [f"LEGENDARY_CONFIG_PATH={leg}", str(binaire), "-y", "uninstall", "--skip-uninstaller", "Fennec"]


def test_install_opens_heroic_window_not_the_broken_prompt(monkeypatch):
    # Le « Oui » de `heroic://launch` (jeu absent) ne fait rien dans Heroic 2.22 :
    # « Installer » ouvre la fenêtre de Heroic.
    monkeypatch.setattr(launch, "uri_command", lambda uri: ["xdg-open", uri])
    assert launch.install_command({"source": "heroic", "ext_id": "1207659209"}) == ["xdg-open", "heroic://"]
