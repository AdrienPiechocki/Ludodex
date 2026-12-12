"""Sauvegardes de parties : la logique autour de Ludusavi (simulé ici)."""
import json
import pathlib
import zipfile

import pytest
import yaml

import picker as P
from core import saves
from core import saves_archive as archive_mod


class Fake:
    """Ludusavi en mémoire : `size` est la taille actuelle des sauvegardes (0 = fichiers disparus)."""

    def __init__(self):
        self.size, self.kept, self.calls, self.n = 100, [], [], 0

    def __call__(self, args):
        self.calls.append(args)
        action, name = args[0], args[-1]
        if action == "find":
            return (0, {"games": {"Jeu": {}}}) if name == "Jeu" else (1, {"games": {}})
        if action == "backups":
            return 0, {"games": {name: {"backups": [{"name": i, "when": "2026-01-02T03:04:05.123456789Z"}
                                                    for i, _ in self.kept]}} if self.kept else {}}
        if action == "backup":
            if not self.size:
                return 0, {"overall": {"totalGames": 0}}
            same = bool(self.kept) and self.kept[-1][1] == self.size
            if not same:
                self.n += 1
                self.kept = (self.kept + [(f"b{self.n}", self.size)])[-int(args[args.index("--full-limit") + 1]):]
            return 0, {"overall": {"totalGames": 1, "totalBytes": self.size,
                                   "changedGames": {"different": int(not same)}}}
        self.size = dict(self.kept)[args[args.index("--backup") + 1]]
        return 0, {"overall": {"totalGames": 1, "totalBytes": self.size}}


@pytest.fixture
def env(monkeypatch):
    con = P.db()
    con.execute("DELETE FROM games")
    con.execute("DELETE FROM sessions")
    con.execute("DELETE FROM settings WHERE key LIKE 'saves_%'")
    con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'jeu', 'Jeu')")
    con.commit()
    fake = Fake()
    monkeypatch.setattr(saves, "_run", fake)
    monkeypatch.setattr(saves.launch, "motifs_jeu", lambda g: [])
    yield con, con.execute("SELECT * FROM games").fetchone(), fake
    con.close()


def test_backup_reports_new_same_shrunk_and_missing(env):
    con, g, fake = env
    assert saves.backup(con, g) == "new"
    assert saves.backup(con, g) == "same"
    fake.size = 10
    assert saves.backup(con, g) == "shrunk"
    fake.size = 0
    assert saves.backup(con, g) == "missing"
    fake.kept = []
    assert saves.backup(con, g) == "none"


def test_restore_keeps_the_target_when_the_history_is_full(env):
    con, g, fake = env
    for size in range(100, 100 + saves.KEEP):
        fake.size = size
        saves.backup(con, g)
    fake.size = 500
    saves.restore(con, g, "b1")
    assert fake.size == 100
    assert [i for i, _ in fake.kept][0] == "b1" and fake.kept[-1][1] == 500


def test_restore_refused_while_a_session_is_open(env):
    con, g, fake = env
    saves.backup(con, g)
    con.execute("INSERT INTO sessions (game_id, started) VALUES (?, 1)", (g["id"],))
    with pytest.raises(saves.SaveError):
        saves.restore(con, g, "b1")
    assert not any(c[0] == "restore" for c in fake.calls)


def test_unknown_game_is_not_backed_up(env):
    con, g, fake = env
    assert saves.backup(con, dict(g, name="Autre")) == "unknown"
    assert not any(c[0] == "backup" for c in fake.calls)


def test_custom_name_wins(env):
    con, g, fake = env
    saves.set_custom_name(con, g["id"], " Autre Nom ")
    assert saves.game_name(con, g) == "Autre Nom"
    assert not fake.calls


def test_retroarch_saves_and_states(env, tmp_path, monkeypatch):
    con, g, fake = env
    base = tmp_path / "retroarch"
    saves_dir, states = base / "saves/mGBA", base / "states/mGBA"
    for d in (saves_dir, states, base / "cores"):
        d.mkdir(parents=True)
    (base / "retroarch.cfg").write_text(f'savefile_directory = "{base}/saves"\n'
                                        f'savestate_directory = "{base}/states"\n'
                                        'sort_savefiles_enable = "true"\n')
    (base / "cores/mgba_libretro.info").write_text('corename = "mGBA"\n')
    monkeypatch.setattr(saves.retro_saves.platform, "retro_dirs", lambda: [(0, base)])
    monkeypatch.setattr(saves.platform, "data_dir", lambda: tmp_path / "data")
    stem = "Jeu [!]-3.2"
    ext = json.dumps({"f": 0, "core": "/x/mgba_libretro.so", "content": f"/roms/{stem}.gba"})
    row = dict(g, source="retroarch", ext_id=ext)
    assert saves.backup(con, row) == "none"
    srm, state, auto = saves_dir / f"{stem}.srm", states / f"{stem}.state1", states / f"{stem}.state.auto"
    other = saves_dir / f"{stem}.3.srm"                       # sauvegarde d'une autre ROM
    srm.write_bytes(b"a" * 100), state.write_bytes(b"s"), other.write_bytes(b"autre")
    assert saves.backup(con, row) == "new"
    assert saves.backup(con, row) == "same"
    first = saves.versions(con, row)[0]["id"]
    srm.write_bytes(b"b" * 120), auto.write_bytes(b"auto"), other.write_bytes(b"neuf")
    saves.restore(con, row, first)
    assert srm.read_bytes() == b"a" * 100 and state.read_bytes() == b"s"
    assert not auto.exists() and other.read_bytes() == b"neuf"
    assert len(saves.versions(con, row)) == 2                 # la copie de sécurité
    srm.unlink(), state.unlink()
    assert saves.backup(con, row) == "missing"
    assert not fake.calls                                     # Ludusavi n'intervient pas


def test_retroarch_writes_through_the_host_in_flatpak(tmp_path, monkeypatch):
    """Le bac à sable voit RetroArch en lecture seule : l'écriture passe par une commande de l'hôte (jouée ici
    sans `flatpak-spawn`)."""
    retro = saves.file_saves
    monkeypatch.setattr(retro.platform, "in_flatpak", lambda: True)
    monkeypatch.setattr(retro.platform, "host_argv", lambda argv: argv)
    target = tmp_path / "saves/melonDS DS/Jeu [!] (En,Fr).srm"
    retro._write(target, b"\x00\xffdata")
    assert target.read_bytes() == b"\x00\xffdata" and list(target.parent.iterdir()) == [target]
    retro._remove(target)
    assert not target.exists()
    (tmp_path / "fichier").write_text("")
    with pytest.raises(OSError):
        retro._write(tmp_path / "fichier/jeu.srm", b"x")   # l'échec de l'hôte remonte


def test_kept_limit_setting(env):
    con, g, fake = env
    assert saves.kept_limit(con) == saves.KEEP
    for value, expected in (("3", 3), ("1", 2), ("500", 100), ("x", saves.KEEP)):
        P.set_setting(con, "saves_keep", value)
        assert saves.kept_limit(con) == expected
    P.set_setting(con, "saves_keep", "3")
    for size in (100, 101, 102, 103):
        fake.size = size
        saves.backup(con, g)
    assert len(fake.kept) == 3


def _ludusavi_game(root, names):
    folder = root / "Jeu"
    for n in names:
        (folder / n).mkdir(parents=True)
        (folder / n / "slot.sav").write_text(n)
    (folder / "mapping.yaml").write_text(yaml.safe_dump(
        {"name": "Jeu", "drives": {"drive-0": ""}, "backups": [{"name": n, "when": n} for n in names]}))


def test_export_then_import_merges_without_overwriting(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(saves.platform, "data_dir", lambda: data)
    archive = tmp_path / "s.zip"
    assert archive_mod.export(archive) == (0, 0) and not archive.exists()
    root = saves.backup_dir()
    _ludusavi_game(root, ["backup-1", "backup-2"])
    retro = root / "retroarch/Rom@core/backup-20260101T000000000000Z.zip"
    retro.parent.mkdir(parents=True)
    retro.write_bytes(b"zip")
    assert archive_mod.export(archive) == (2, 3)

    data = tmp_path / "ailleurs"                                    # autre machine, vide
    assert archive_mod.restore_archive(archive) == {"added": 3, "present": 0, "ignored": 0, "games": 2}
    assert archive_mod.restore_archive(archive) == {"added": 0, "present": 3, "ignored": 0, "games": 0}

    data = tmp_path / "troisieme"                                   # le jeu y a déjà une autre version
    _ludusavi_game(saves.backup_dir(), ["backup-3"])
    assert archive_mod.restore_archive(archive)["added"] == 3
    merged = yaml.safe_load((saves.backup_dir() / "Jeu/mapping.yaml").read_text())
    assert [b["name"] for b in merged["backups"]] == ["backup-1", "backup-2", "backup-3"]
    assert (saves.backup_dir() / "Jeu/backup-3/slot.sav").read_text() == "backup-3"


def test_import_refuses_foreign_or_escaping_archives(tmp_path, monkeypatch):
    monkeypatch.setattr(saves.platform, "data_dir", lambda: tmp_path / "data")
    for names in (["saves/Jeu/x"], [archive_mod.MARKER, "saves/../../dehors"]):
        archive = tmp_path / "s.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for n in names:
                z.writestr(n, "x")
        with pytest.raises(ValueError):
            archive_mod.restore_archive(archive)
    assert not (tmp_path / "data").exists() and not (tmp_path / "dehors").exists()


def test_custom_folder_replaces_ludusavi(env, tmp_path, monkeypatch):
    con, g, fake = env
    monkeypatch.setattr(saves.platform, "data_dir", lambda: tmp_path / "data")
    folder = tmp_path / "openmw/saves"
    (folder / "Héros").mkdir(parents=True)
    save = folder / "Héros/Quicksave - 1.omwsave"
    save.write_bytes(b"a" * 100)
    for wide in (tmp_path, pathlib.Path.home(), tmp_path / "absent"):
        with pytest.raises(saves.SaveError):                 # contient les copies, trop large ou introuvable
            saves.set_custom_dir(con, g["id"], str(wide))
    saves.set_custom_dir(con, g["id"], str(folder))
    assert saves.backup(con, g) == "new" and saves.backup(con, g) == "same"
    first = saves.versions(con, g)[0]["id"]
    save.write_bytes(b"b" * 120)
    (folder / "Héros/nouveau.omwsave").write_bytes(b"n")
    saves.restore(con, g, first)
    assert save.read_bytes() == b"a" * 100 and (folder / "Héros/nouveau.omwsave").exists()
    assert len(saves.versions(con, g)) == 2
    archive = tmp_path / "s.zip"
    assert archive_mod.export(archive) == (1, 2)
    monkeypatch.setattr(saves.platform, "data_dir", lambda: tmp_path / "ailleurs")
    assert archive_mod.restore_archive(archive)["added"] == 2
    assert not fake.calls                                    # Ludusavi n'intervient pas
