"""Désinstallation des jeux RetroArch (ROM + playlists) et itch (démon butler de l'app)."""
import json
import sqlite3
import subprocess
import sys

from core import launch


def _retro_setup(tmp_path, monkeypatch):
    base = tmp_path / "retroarch"
    pl = base / "playlists"
    pl.mkdir(parents=True)
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "Jeu CD.cue").write_text('FILE "Jeu CD (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n'
                                     'FILE "Jeu CD (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n')
    for n in ("Jeu CD (Track 1).bin", "Jeu CD (Track 2).bin", "Autre.sfc"):
        (roms / n).write_text("x")
    cue, autre = str(roms / "Jeu CD.cue"), str(roms / "Autre.sfc")
    items = [{"path": cue, "label": "Jeu CD"}, {"path": autre, "label": "Autre"}]
    (pl / "Sony - PlayStation.lpl").write_text(json.dumps({"version": "1.5", "items": items}))
    (pl / "content_history.lpl").write_text(json.dumps({"version": "1.5", "items": [{"path": cue}]}))
    monkeypatch.setattr(launch, "RETRO_DIRS", [(0, base)])
    return pl, roms, cue


def _run(cmd):
    assert cmd[:2] == ["python3", "-c"]
    subprocess.run([sys.executable, *cmd[1:]], check=True, timeout=30)


def test_retroarch_removes_cd_tracks_and_playlist_entries(tmp_path, monkeypatch):
    pl, roms, cue = _retro_setup(tmp_path, monkeypatch)
    ext = json.dumps({"f": 0, "core": "/cores/x.so", "content": cue}, sort_keys=True)
    _run(launch.uninstall_command({"source": "retroarch", "ext_id": ext}))
    assert sorted(p.name for p in roms.iterdir()) == ["Autre.sfc"]
    items = json.loads((pl / "Sony - PlayStation.lpl").read_text())["items"]
    assert [i["label"] for i in items] == ["Autre"]
    assert json.loads((pl / "content_history.lpl").read_text())["items"] == []


def test_retroarch_archive_entry_removes_the_archive(tmp_path, monkeypatch):
    pl, roms, _cue = _retro_setup(tmp_path, monkeypatch)
    (roms / "Jeu.zip").write_text("zip")
    content = str(roms / "Jeu.zip") + "#Jeu.sfc"
    (pl / "SNES.lpl").write_text(json.dumps({"items": [{"path": content}]}))
    _run(launch.uninstall_command({"source": "retroarch", "ext_id": json.dumps({"f": 0, "core": "c", "content": content})}))
    assert not (roms / "Jeu.zip").exists() and (roms / "Autre.sfc").exists()
    assert json.loads((pl / "SNES.lpl").read_text())["items"] == []


def test_retroarch_missing_rom_has_no_uninstall(tmp_path, monkeypatch):
    _retro_setup(tmp_path, monkeypatch)
    ext = json.dumps({"f": 0, "core": "c", "content": str(tmp_path / "absent.sfc")})
    assert launch.uninstall_command({"source": "retroarch", "ext_id": ext}) is None
    assert launch.uninstall_command({"source": "retroarch", "ext_id": "pas du json"}) is None


FAKE_BUTLER = r'''#!{py}
import json, socket, sys
log = {log!r}
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
print(json.dumps({{"type": "log", "message": "hello"}}))
print(json.dumps({{"type": "butlerd/listen-notification", "secret": "s3cr3t",
                  "tcp": {{"address": "127.0.0.1:%d" % srv.getsockname()[1]}}}}), flush=True)
c, _ = srv.accept(); f = c.makefile("rw")
calls = []
for line in f:
    r = json.loads(line)
    if "method" not in r:
        continue
    calls.append([r["method"], r["params"], sys.argv[1:]])
    if r["method"] == "Uninstall.Perform":
        f.write(json.dumps({{"jsonrpc": "2.0", "method": "Progress", "params": {{"progress": 0.5}}}}) + "\n")
        f.write(json.dumps({{"jsonrpc": "2.0", "id": 99, "method": "Ask", "params": {{}}}}) + "\n")
        f.flush()
        rep = json.loads(f.readline())
        calls.append(["reply", rep.get("error", {{}}).get("code")])
    with open(log, "w") as h:  # avant la réponse : le client nous termine dès qu'il l'a
        h.write(json.dumps(calls))
    ok = r["method"] != "Meta.Authenticate" or r["params"].get("secret") == "s3cr3t"
    f.write(json.dumps({{"jsonrpc": "2.0", "id": r["id"], **({{"result": {{}}}} if ok else {{"error": {{}}}})}}) + "\n")
    f.flush()
'''


def _itch_setup(tmp_path, monkeypatch, version="15.32.0"):
    itch = tmp_path / "itch"
    (itch / "db").mkdir(parents=True)
    db = itch / "db" / "butler.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE caves (id TEXT PRIMARY KEY, game_id INTEGER)")
    con.execute("INSERT INTO caves VALUES ('cave-1', 42)")
    con.commit()
    con.close()
    log = tmp_path / "calls.json"
    for v in ("9.0.0", version):
        d = itch / "broth" / "butler" / "versions" / v
        d.mkdir(parents=True)
        b = d / "butler"
        b.write_text(FAKE_BUTLER.format(py=sys.executable, log=str(log)) if v == version else "#!/bin/sh\nexit 1\n")
        b.chmod(0o755)
    monkeypatch.setattr(launch, "ITCH_DBS", [tmp_path / "absent.db", db])
    return db, log


def test_itch_uninstall_through_butler(tmp_path, monkeypatch):
    db, log = _itch_setup(tmp_path, monkeypatch)
    cmd = launch.uninstall_command({"source": "itch", "ext_id": "cave-1"})
    assert cmd[-2:] == [str(db), "cave-1"] and cmd[-3].endswith("15.32.0/butler")
    _run(cmd)
    calls = json.loads(log.read_text())
    assert calls[0][0] == "Meta.Authenticate"
    assert calls[0][2][:4] == ["--json", "--dbpath", str(db), "daemon"]
    assert calls[1] == ["Uninstall.Perform", {"caveId": "cave-1"}, calls[0][2]]
    assert calls[2] == ["reply", -32601]  # une question de butler reçoit une erreur, pas un silence


def test_itch_unknown_cave_or_no_butler(tmp_path, monkeypatch):
    db, _log = _itch_setup(tmp_path, monkeypatch)
    assert launch.uninstall_command({"source": "itch", "ext_id": "cave-absent"}) is None
    import shutil
    shutil.rmtree(db.parent.parent / "broth")
    assert launch.uninstall_command({"source": "itch", "ext_id": "cave-1"}) is None


def test_itch_butler_prefers_chosen_version(tmp_path, monkeypatch):
    db, _log = _itch_setup(tmp_path, monkeypatch)
    (db.parent.parent / "broth" / "butler" / ".chosen-version").write_text("9.0.0\n")
    assert launch.itch_butler(db).endswith("9.0.0/butler")


def test_itch_install_by_game_page(tmp_path, monkeypatch):
    # Cave retiré : l'installation retrouve l'id du jeu par sa page, dans le cache de butler.
    db, _log = _itch_setup(tmp_path, monkeypatch)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE games (id INTEGER PRIMARY KEY, url TEXT)")
    con.execute("INSERT INTO games VALUES (3268593, 'https://william-rous.itch.io/type-help')")
    con.commit()
    con.close()
    monkeypatch.setattr(launch, "uri_command", lambda uri: ["xdg-open", uri])
    g = {"source": "itch", "ext_id": "cave-parti", "store_url": "https://william-rous.itch.io/type-help"}
    assert launch.install_command(g) == ["xdg-open", "itch://install?game_id=3268593"]
    assert launch.install_command({**g, "store_url": "https://x.itch.io/inconnu"}) is None
    assert launch.install_command({**g, "store_url": ""}) is None
