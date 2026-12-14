"""Speedrun : splits, chronomètre, statistiques, auto-splitter (sans GTK)."""
import json
import pathlib
import zipfile
import time

import pytest

import picker as P
from core import achievements_web, community, live, speedrun_backup, speedrun_web, splits_repo
from core import speedrun as SR
from overlay import config, runvideo

ROOT = pathlib.Path(__file__).resolve().parent.parent
PRESET = ROOT / "speedrun" / "openmw" / "any-percent.yaml"


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def con():
    c = P.db()
    for table in ("speedrun_splits", "speedrun_runs", "speedrun_segments", "speedrun_categories", "games"):
        c.execute(f"DELETE FROM {table}")
    c.commit()
    yield c
    c.close()


def _game(con, name="Jeu"):
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', ?, ?)", (name, name)).lastrowid
    con.commit()
    return gid


def _category(con, *names, gid=None):
    cid = SR.add_category(con, gid or _game(con), "Any%")
    for n in names:
        SR.add_segment(con, cid, n, regex=f"EVENT {n}$")
    return cid


def _play(run, clock, *durations):
    """Démarre puis prend un split après chaque durée (secondes)."""
    assert run.split()
    for d in durations:
        clock.t += d
        assert run.split()


def test_format_time():
    assert SR.format_time(5370) == "5.37"
    assert SR.format_time(125300, 1) == "2:05.3"
    assert SR.format_time(3725004, 3) == "1:02:05.004"
    assert SR.format_time(3725004, 0) == "1:02:05"
    assert SR.format_time(None) == "—"
    assert SR.format_delta(-1250) == "−1.2" and SR.format_delta(63400) == "+1:03.4"


def test_pb_best_segments_and_deltas(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = SR.Run(con, cid, clock=clock)
    _play(run, clock, 10, 20)                    # 30 s
    assert run.timer.state == "finished" and run.timer.elapsed() == 30000
    run.reset()
    _play(run, clock, 15, 10)                    # 25 s : PB, record sur B seulement
    run.reset()
    st = SR.stats(con, cid)
    assert (st["pb"], st["attempts"], st["finished"]) == (25000, 2, 2)
    assert [s["best"] for s in st["segments"]] == [10000, 10000]
    assert [s["average"] for s in st["segments"]] == [12500, 15000]
    assert [s["pb_segment"] for s in st["segments"]] == [15000, 10000]
    assert st["sum_of_best"] == 20000

    run.reload()
    run.split()
    clock.t += 9
    run.split()
    assert run.delta(0) == -6000 and run.is_gold(0)
    assert run.best_possible() == 9000 + 10000


def test_pause_and_load_removal_are_independent(con):
    run = SR.Run(con, _category(con, "A"), clock=(clock := Clock()))
    run.split()
    clock.t += 5
    run.pause()
    assert not run.split()                       # pas de split en pause manuelle
    run.timer.hold("load", True)
    clock.t += 100
    run.pause()                                  # pause levée, le chargement continue
    clock.t += 100
    assert run.timer.paused and run.timer.elapsed() == 5000
    run.timer.hold("load", False)
    clock.t += 2
    assert run.timer.elapsed() == 7000


def test_undo_after_finish_removes_the_saved_run(con):
    cid = _category(con, "A", "B")
    run = SR.Run(con, cid, clock=(clock := Clock()))
    _play(run, clock, 10, 10)
    assert len(SR.runs(con, cid)) == 1
    clock.t += 3
    assert run.undo()
    assert SR.runs(con, cid) == []
    assert run.timer.state == "running" and run.timer.elapsed() == 23000   # le temps a continué
    run.split()
    assert SR.stats(con, cid)["pb"] == 23000


def test_abandoned_and_skipped(con):
    cid = _category(con, "A", "B", "C")
    run = SR.Run(con, cid, clock=(clock := Clock()))
    run.split()
    assert run.skip()                            # A passé
    clock.t += 8
    run.split()                                  # B : durée inconnue
    assert not run.skip()                        # le dernier ne se passe pas
    run.reset()
    st = SR.stats(con, cid)
    assert (st["attempts"], st["finished"], st["pb"], st["total_ms"]) == (1, 0, None, 8000)
    assert [s["best"] for s in st["segments"]] == [None, None, None]
    assert SR.runs(con, cid)[0]["reached"] == 1


def test_best_segment_forgotten_when_the_split_order_changes(con):
    cid = _category(con, "A", "B", "C")
    run = SR.Run(con, cid, clock=(clock := Clock()))
    _play(run, clock, 10, 10, 10)
    b = SR.segments(con, cid)[1]["id"]
    SR.delete_segment(con, b)                    # C couvre maintenant aussi l'ancien B
    st = SR.stats(con, cid)
    assert [s["best"] for s in st["segments"]] == [10000, None]
    assert st["sum_of_best"] is None and st["pb"] == 30000


def test_editing_splits_waits_for_the_run_to_end(con):
    cid = _category(con, "A")
    run = SR.Run(con, cid, clock=Clock())
    run.split()
    SR.add_segment(con, cid, "B")
    assert not run.reload() and len(run.segments) == 1
    run.reset()
    assert len(run.segments) == 2


def test_log_tail_only_reads_new_complete_lines(tmp_path):
    log = tmp_path / "mod.log"
    log.write_text("old line\n")
    tail = SR.LogTail(str(log))
    assert tail.read() == []
    with open(log, "a") as f:
        f.write("one\ntw")
    assert tail.read() == ["one"]
    with open(log, "a") as f:
        f.write("o\r\n")
    assert tail.read() == ["two"]
    log.write_text("new\n")                      # fichier réécrit au lancement du jeu
    assert tail.read() == ["new"]


def test_log_tail_file_created_later(tmp_path):
    tail = SR.LogTail(str(tmp_path / "later.log"))
    assert tail.read() == []
    (tmp_path / "later.log").write_text("hello\n")
    assert tail.read() == ["hello"]


def test_auto_splitter(con, tmp_path):
    cid = _category(con, "A", "B")
    log = tmp_path / "mod.log"
    log.write_text("")
    SR.set_auto(con, cid, log_path=str(log), start_regex="NEW GAME", reset_regex="NEW GAME|MENU",
                pause_regex="LOAD START", resume_regex="LOAD END")
    run = SR.Run(con, cid, clock=(clock := Clock()))
    auto = SR.AutoSplitter(run)

    def write(*lines):
        with open(log, "a") as f:
            f.writelines(f"{x}\n" for x in lines)
        return auto.poll()

    assert not write("EVENT A")                  # pas encore parti
    assert write("NEW GAME") and run.timer.state == "running"
    clock.t += 4
    assert not write("EVENT B")                  # seul le split en cours est surveillé
    assert write("EVENT A") and run.timer.times == [4000]
    write("LOAD START")
    clock.t += 50
    write("LOAD END")
    clock.t += 1
    write("EVENT B")
    assert run.timer.state == "finished" and run.timer.elapsed() == 5000
    assert write("NEW GAME")                     # remise à zéro et nouveau départ sur la même ligne
    assert run.timer.state == "running" and run.timer.times == []
    assert write("MENU") and run.timer.state == "idle"
    assert SR.stats(con, cid)["attempts"] == 2


def test_shipped_preset_imports(con):
    gid = _game(con, "Morrowind")
    cid = SR.import_preset(con, gid, PRESET)
    cat = SR.category(con, cid)
    assert cat["start_regex"] == "MOVEMENT GAINED" and cat["log_path"].endswith("openmw.log")
    assert len(SR.segments(con, cid)) == 4
    assert SR.current_category(con, gid)["id"] == cid
    again = SR.import_preset(con, gid, PRESET)
    assert SR.category(con, again)["name"] == "Any% (2)"


@pytest.mark.parametrize("text", ["[]", "splits: []", "splits: [{match: x}]",
                                  "splits: [{name: a, match: '('}]", "a: [unclosed"])
def test_bad_preset_creates_nothing(con, tmp_path, text):
    path = tmp_path / "bad.yaml"
    path.write_text(text)
    gid = _game(con)
    with pytest.raises(ValueError):
        SR.import_preset(con, gid, path)
    assert SR.categories(con, gid) == []


def test_deleting_the_game_deletes_its_speedruns(con):
    gid = _game(con)
    cid = _category(con, "A", gid=gid)
    _play(SR.Run(con, cid, clock=(clock := Clock())), clock, 1)
    assert P.delete_game(con, gid)
    for table in ("speedrun_splits", "speedrun_runs", "speedrun_segments", "speedrun_categories"):
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert P.get_setting(con, f"speedrun_cat_{gid}") == ""


def test_run_events_drive_the_video(con):
    seen = []
    run = SR.Run(con, _category(con, "A"), clock=(clock := Clock()),
                 listener=lambda event, **info: seen.append((event, info)))
    _play(run, clock, 10)
    rid = run.saved_id
    assert seen == [("start", {}), ("finish", {"run_id": rid, "total": 10000, "pb": True})]
    run.undo()
    run.reset()
    assert [e for e, _i in seen[2:]] == ["unfinish", "abandon"]
    _play(run, clock, 20)
    run.reset()
    _play(run, clock, 30)                        # plus lent que le PB de 20 s
    assert seen[-1][1]["pb"] is False
    run.reset()
    assert seen[-1] == ("close", {})


@pytest.mark.parametrize("mode, kept", [("off", []), ("pb", ["pb"]), ("finished", ["pb", "slow"]),
                                        ("all", ["pb", "slow", "abandoned"])])
def test_which_videos_are_kept(mode, kept):
    cases = {"pb": (True, True), "slow": (True, False), "abandoned": (False, False)}
    assert [name for name, (done, pb) in cases.items() if runvideo.keep(mode, done, pb)] == kept


def test_video_file_name(tmp_path):
    path = runvideo.video_file(tmp_path, "A - B", "Any%", 0, 3725004)
    assert path.parent == tmp_path / "Ludodex" / "A - B"
    assert path.name.startswith("A - B ") and path.name.endswith(" run - Any% 1'02'05.00.mp4")
    assert runvideo.video_file(tmp_path, "G", "100%", 0).name.endswith(" run - 100% abandoned.mp4")


def test_recording_is_stopped_then_kept_or_dropped(tmp_path):
    """Un faux enregistreur : écrit le fichier puis attend SIGINT, comme gpu-screen-recorder."""
    def fake(dest):
        return ["sh", "-c", 'echo video > "$1"; exec sleep 30', "sh", str(dest)]
    for dest in (tmp_path / "out" / "kept.mp4", None):
        rec = runvideo.RunRecording(tmp_path / "tmp", fake)
        for _ in range(200):
            if rec.tmp.exists() and rec.tmp.stat().st_size:
                break
            time.sleep(0.01)
        assert rec.failed() is None
        assert rec.stop(dest) == dest
        assert not rec.tmp.exists()
    assert (tmp_path / "out" / "kept.mp4").read_text() == "video\n"


def test_recorder_that_dies_is_reported(tmp_path):
    rec = runvideo.RunRecording(tmp_path, lambda _d: ["sh", "-c", "echo no encoder >&2; exit 1"])
    rec.proc.wait()
    assert rec.failed() == "no encoder"
    assert rec.stop(tmp_path / "x.mp4") is None


# ---------- raccourcis ----------
def test_triggers():
    assert config.make_trigger("F9") == "F9"
    assert config.make_trigger("ISO_Left_Tab", ["SHIFT"]) == "SHIFT+Tab"
    assert config.make_trigger("A", ["SHIFT", "CTRL"]) == "CTRL+SHIFT+a"
    for key, mods in (("a", []), ("a", ["SHIFT"]), ("Tab", []), ("Shift_L", ["SHIFT"]), ("Escape", ["CTRL"])):
        assert config.make_trigger(key, mods) == ""          # volerait la saisie, ou inutilisable
    assert config.parse_trigger("shift+ctrl+F2") == "CTRL+SHIFT+F2"
    assert config.parse_trigger("HYPER+a") == ""
    assert config.trigger_label("CTRL+SHIFT+a") == "Ctrl+Shift+A"


def test_shortcut_settings_are_cleaned():
    defaults = config.normalize(None)["shortcuts"]
    assert defaults["toggle"] == "SHIFT+Tab" and defaults["split"] == "SHIFT+F9" and defaults["undo"] == ""
    s = config.normalize({"shortcuts": {"toggle": "", "split": "CTRL+space", "pause": "",
                                        "reset": "CTRL+space", "skip": "a"}})["shortcuts"]
    assert s["toggle"] == "SHIFT+Tab"                        # toujours un moyen d'ouvrir l'overlay
    assert s["split"] == "CTRL+space" and s["reset"] == ""   # jamais deux actions sur la même touche
    assert s["pause"] == "" and s["skip"] == ""


def test_changed_shortcut_gets_a_new_portal_id():
    assert config.portal_id("split", "SHIFT+F9") == "speedrun-split"
    assert config.portal_id("split", "CTRL+F1") == "speedrun-split-ctrl-f1"


# ---------- dépôt communautaire ----------
@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / "testgame").mkdir(parents=True)
    (r / "testgame" / "any.yaml").write_text(
        "game: {name: Test Game, aliases: [TG]}\nname: Any%\nstart: GO\nsplits: [{name: End, match: END}]\n")
    (r / "testgame" / "Logger.zip").write_bytes(b"zipdata")
    (r / "index.json").write_text(community.index_json(splits_repo.build_index(r)))
    monkeypatch.setenv("LUDODEX_SPLITS_REPO", str(r))
    monkeypatch.setattr(splits_repo, "install_dir", lambda: tmp_path / "installed")
    return r


def test_community_install_and_use(repo, con):
    (e,) = splits_repo.load_index()
    assert (e["id"], e["name"], e["category"], e["count"]) == ("testgame/any", "Test Game", "Any%", 1)
    assert splits_repo.search([e], "tg") and splits_repo.has_mod(e)
    path = splits_repo.install(e)
    gid = _game(con, "Test Game")
    assert SR.category(con, SR.import_preset(con, gid, path))["start_regex"] == "GO"
    assert (splits_repo.install_mod(e) / "Logger.zip").read_bytes() == b"zipdata"


def test_community_tampered_file_is_refused(repo):
    (e,) = splits_repo.load_index()
    (repo / e["yaml"]).write_text("splits: [{name: evil}]")
    with pytest.raises(community.CommunityError):
        splits_repo.install(e)
    assert not (splits_repo.install_dir() / "testgame" / "any.yaml").exists()


@pytest.mark.parametrize("path", ["../x.yaml", "a/../../x.yaml", "/etc/x.yaml", "x.yaml"])
def test_community_paths_stay_in_the_folder(repo, path):
    (e,) = splits_repo.load_index()
    with pytest.raises(community.CommunityError):
        splits_repo.install(dict(e, yaml=path))


def test_shipped_index_is_up_to_date_and_its_mod_exists():
    root = ROOT / "speedrun"
    index = splits_repo.build_index(root)
    assert (root / "index.json").read_text(encoding="utf-8") == community.index_json(index)
    packs = {e["id"] for e in community.load_index(str(ROOT / "achievements"))}
    assert all(e["achievements_pack"] in packs for e in index["games"] if e["achievements_pack"])


# ---------- export et import ----------
def _two_runs(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = SR.Run(con, cid, clock=clock)
    _play(run, clock, 10, 20)
    run.reset()
    run.split()
    clock.t += 5
    run.split()
    run.reset()                                     # abandonné après A
    return cid


def test_backup_restore_round_trip(con, tmp_path):
    cid = _two_runs(con)
    gid = SR.category(con, cid)["game_id"]
    before = SR.stats(con, cid)
    path = tmp_path / "s.zip"
    assert speedrun_backup.backup(con, path) == (1, 1, 2)
    # tout est déjà là : rien n'est doublé
    assert speedrun_backup.restore(con, path) == {"runs": 0, "skipped": 2, "categories": 0, "unknown": []}
    SR.delete_category(con, cid)
    assert speedrun_backup.restore(con, path) == {"runs": 2, "skipped": 0, "categories": 1, "unknown": []}
    new = SR.current_category(con, gid)
    after = SR.stats(con, new["id"])
    for key in ("attempts", "finished", "total_ms", "pb", "sum_of_best", "history"):
        assert after[key] == before[key]
    assert [(s["name"], s["regex"], s["best"]) for s in after["segments"]] == \
           [(s["name"], s["regex"], s["best"]) for s in before["segments"]]


def test_restore_with_changed_splits_creates_a_second_category(con, tmp_path):
    cid = _two_runs(con)
    gid = SR.category(con, cid)["game_id"]
    path = tmp_path / "s.zip"
    speedrun_backup.backup(con, path)
    SR.add_segment(con, cid, "C")
    assert speedrun_backup.restore(con, path)["categories"] == 1
    assert [c["name"] for c in SR.categories(con, gid)] == ["Any%", "Any% (2)"]
    assert speedrun_backup.restore(con, path)["runs"] == 0      # retrouve « Any% (2) »


def test_restore_unknown_game_and_invalid_files(con, tmp_path):
    _two_runs(con)
    path = tmp_path / "s.zip"
    speedrun_backup.backup(con, path)
    for table in ("speedrun_splits", "speedrun_runs", "speedrun_segments", "speedrun_categories", "games"):
        con.execute(f"DELETE FROM {table}")
    con.commit()
    assert speedrun_backup.restore(con, path)["unknown"] == ["Jeu"]

    _game(con)
    with zipfile.ZipFile(path) as z:
        data = json.loads(z.read("speedrun.json"))
    data["games"][0]["categories"][0]["runs"][1]["splits"][0]["split"] = 99
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("speedrun.json", json.dumps(data))
    with pytest.raises(ValueError):
        speedrun_backup.restore(con, path)
    assert not SR.games_with_runs(con)               # rien n'est écrit à moitié
    path.write_text("pas un zip")
    with pytest.raises(ValueError):
        speedrun_backup.restore(con, path)


def test_web_page(con):
    cid = _two_runs(con)
    SR.rename_category(con, cid, "<Any%>")
    SR.set_auto(con, cid, log_path="/home/quelquun/jeu.log")
    page = speedrun_web.speedrun_html(con, covers=False)
    assert "&lt;Any%&gt;" in page and "<Any%>" not in page
    assert SR.format_time(30000) in page and "jeu.log" not in page


def test_live_channel(con, monkeypatch):
    sent = []
    monkeypatch.setattr(live, "notify", lambda _con, channel="live": sent.append(channel))
    cid = _two_runs(con)
    assert "speedrun" in sent
    sent.clear()
    SR.delete_run(con, SR.runs(con, cid)[0]["id"])
    assert sent == ["speedrun"]

    data = live.payload_for(con, "speedrun")
    assert data["title"] and SR.format_time(30000) in data["html"] and "<img" not in data["html"]
    page = speedrun_web.speedrun_html(con, covers=False, live_url="https://w.example/")
    assert '"url": "https://w.example/speedrun"' in page
    assert "<script" not in speedrun_web.speedrun_html(con, covers=False)
    assert '"/speedrun"' in live.worker_template().read_text(encoding="utf-8")


def test_live_data_sends_only_covers_the_page_lacks(con, monkeypatch, tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"a")
    monkeypatch.setattr(achievements_web, "cover_file",
                        lambda g: tmp_path / g["cover_path"] if g["cover_path"] else None)
    monkeypatch.setattr(achievements_web, "_thumb_jpeg", lambda p, *a: p.read_bytes())
    con.execute("DELETE FROM settings WHERE key=?", (speedrun_web.EXPORTED_KEY,))
    _two_runs(con)
    speedrun_web.speedrun_html(con, live_url="https://w.example")          # exportée sans jaquette
    assert "<img" not in speedrun_web.live_data(con)["html"]
    con.execute("UPDATE games SET cover_path='a.jpg'")
    data = speedrun_web.live_data(con)
    assert data["html"].count("<img") == 1 and "games" not in data
    speedrun_web.speedrun_html(con, live_url="https://w.example")          # réexportée : elle l'a
    assert "<img" not in speedrun_web.live_data(con)["html"]
