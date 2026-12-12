"""Speedrun, suite : comparaisons, IGT, groupes, entraînement, analyses, test à sec, LiveSplit."""
import datetime
import pathlib
import textwrap

import pytest

import picker as P
from core import authoring, livesplit
from core import speedrun as SR
from tests.test_speedrun import Clock, _category, _game, _play  # noqa: F401


@pytest.fixture
def con():
    """Base de test du dossier de données temporaire, nettoyée (les ids de jeux sont réutilisés d'un test à l'autre :
    réglages et succès d'un jeu précédent ne doivent pas se retrouver sur le suivant)."""
    c = P.db()
    for table in ("speedrun_practice", "speedrun_splits", "speedrun_runs", "speedrun_segments", "speedrun_categories",
                  "achievements", "tracker_logs", "ra_achievements", "steam_achievements", "gog_achievements", "games"):
        c.execute(f"DELETE FROM {table}")
    c.execute("DELETE FROM settings WHERE key LIKE 'tracker_%' OR key LIKE 'finish_dismissed_%' "
              "OR key LIKE 'speedrun_cat_%'")
    c.commit()
    yield c
    c.close()


def _runs(con, cid, clock, *runs):
    """Joue des runs complets : chaque argument est la liste des durées de segment."""
    run = SR.Run(con, cid, clock=clock)
    for durations in runs:
        run.reload()
        assert run.split()
        for d in durations:
            clock.t += d
            assert run.split()
        run.reset()
    run.reload()
    return run


def test_comparisons_pb_best_average_median_last(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = _runs(con, cid, clock, (10, 20), (15, 10), (12, 14))
    run.reload()
    c = SR.stats(con, cid)["comparisons"]
    sid = [s["id"] for s in SR.segments(con, cid)]
    assert c["pb"] == {sid[0]: 15000, sid[1]: 25000}
    assert c["best"] == {sid[0]: 10000, sid[1]: 20000}
    assert c["average"] == {sid[0]: 12333, sid[1]: 12333 + 14666}
    assert c["median"] == {sid[0]: 12000, sid[1]: 12000 + 14000}
    assert c["last"] == {sid[0]: 12000, sid[1]: 26000}
    assert c["wr"] == {}                                   # pas de record du monde saisi


def test_wr_is_scaled_and_exact_at_the_end(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = _runs(con, cid, clock, (10, 30))
    SR.set_category(con, cid, wr_ms=20000)
    sid = [s["id"] for s in SR.segments(con, cid)]
    wr = SR.stats(con, cid)["comparisons"]["wr"]
    assert wr == {sid[0]: 5000, sid[1]: 20000}


def test_run_uses_the_chosen_comparison_and_cycles(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = _runs(con, cid, clock, (10, 20), (15, 10))
    assert run.comparison == "pb" and run.available_comparisons()[:2] == ["pb", "best"]
    assert run.cycle_comparison() == "best"
    run.reload()
    assert run.comparison == "best"                       # persisté dans la catégorie
    run.split()
    clock.t += 9
    run.split()
    assert run.delta(0) == -1000                          # 9 s contre 10 s de meilleur segment
    with pytest.raises(ValueError):
        SR.set_category(con, cid, comparison="nope")


def test_predicted_final_time(con):
    cid, clock = _category(con, "A", "B", "C"), Clock()
    run = _runs(con, cid, clock, (10, 10, 10))
    run.reload()
    assert run.predicted() is None
    run.split()
    clock.t += 12
    run.split()
    assert run.predicted() == 32000                       # 12 s au 1er split, puis 20 s du PB


def test_real_time_alongside_loadless(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = SR.Run(con, cid, clock=clock)
    run.split()
    clock.t += 10
    run.timer.hold("load", True)
    clock.t += 5
    run.timer.hold("load", False)
    run.split()                                           # 10 s sans chargement, 15 s réelles
    clock.t += 5
    run.split()
    assert run.timer.times == [10000, 15000] and run.timer.real_times == [15000, 20000]
    rid = SR.runs(con, cid)[0]["id"]
    rows = con.execute("SELECT time_ms, real_ms FROM speedrun_splits WHERE run_id=? ORDER BY time_ms", (rid,)).fetchall()
    assert [(r[0], r[1]) for r in rows] == [(10000, 15000), (15000, 20000)]
    assert con.execute("SELECT total_ms, real_ms FROM speedrun_runs WHERE id=?", (rid,)).fetchone()[:] == (15000, 20000)


def test_real_time_mode_counts_loads_and_ignores_manual_pause(con):
    cid, clock = _category(con, "A"), Clock()
    SR.set_category(con, cid, timing="real")
    run = SR.Run(con, cid, clock=clock)
    run.split()
    clock.t += 10
    run.timer.hold("load", True)
    clock.t += 5
    run.timer.hold("load", False)
    run.pause()
    clock.t += 100
    run.pause()
    assert run.timer.elapsed() == 15000


def test_igt_mode_reads_the_game_clock_from_the_log(con, tmp_path):
    cid, clock = _category(con, "A", "B"), Clock()
    SR.set_category(con, cid, timing="igt")
    log = tmp_path / "log.txt"
    log.write_text("")
    SR.set_auto(con, cid, log_path=str(log), start_regex="^START", igt_regex=r"IGT=(?P<s>[\d.:]+)")
    run = SR.Run(con, cid, clock=clock)
    auto = SR.AutoSplitter(run)
    assert auto.feed("START") and run.timer.state == "running"
    clock.t += 100                                        # le temps réel ne compte pas
    auto.feed("IGT=12.5")
    assert run.timer.elapsed() == 12500
    auto.feed("IGT=30 EVENT A")
    assert run.timer.times == [30000]
    auto.feed("IGT=1:05.25 EVENT B")
    assert run.timer.state == "finished" and run.timer.times[-1] == 65250
    assert run.timer.real_times[-1] == 100000


def test_igt_parsing():
    import re
    assert SR.parse_clock("1:02:03.5") == 3723500 and SR.parse_clock("83,5") == 83500
    assert SR.parse_clock("x") is None
    assert SR.igt_from_match(re.search(r"t=(?P<ms>\d+)", "t=1500")) == 1500
    assert SR.igt_from_match(re.search(r"t=(\d+)", "t=15")) == 15000


def test_groups(con):
    cid = _category(con, "A", "B", "C", "D")
    ids = [s["id"] for s in SR.segments(con, cid)]
    SR.update_segment(con, ids[0], group="Acte 1")
    SR.update_segment(con, ids[1], group="Acte 1")
    SR.update_segment(con, ids[3], group="Acte 2")
    st = SR.stats(con, cid)
    assert st["groups"] == [{"name": "Acte 1", "first": 0, "last": 1}, {"name": "Acte 2", "first": 3, "last": 3}]
    run = SR.Run(con, cid, clock=(clock := Clock()))
    _play(run, clock, 10, 10, 10, 10)
    run.reset()
    run.reload()
    run.split()
    clock.t += 9
    run.split()
    clock.t += 9
    run.split()
    assert run.group_delta(run.stats["groups"][0]) == -2000


def test_practice_records_and_loops(con, tmp_path):
    cid, clock = _category(con, "A", "B"), Clock()
    log = tmp_path / "log.txt"
    log.write_text("")
    SR.set_auto(con, cid, log_path=str(log), start_regex="^NEW", reset_regex="^DEAD")
    pr = SR.Practice(con, cid, index=1, clock=clock)
    sp = SR.PracticeSplitter(pr)
    assert sp.feed("whatever") is None and pr.timer.state == "idle"
    sp.feed("EVENT A")
    assert pr.timer.state == "running"                    # la ligne du split A lance l'essai sur B
    clock.t += 7
    assert sp.feed("EVENT B") == "finish" and pr.last == 7000 and pr.timer.state == "idle"
    sp.feed("EVENT A")
    clock.t += 3
    sp.feed("DEAD")
    assert pr.timer.state == "idle"
    sp.feed("EVENT A")
    clock.t += 5
    sp.feed("EVENT B")
    sid = SR.segments(con, cid)[1]["id"]
    st = SR.practice_stats(con, cid)[sid]
    assert (st["attempts"], st["best"], st["last"], st["average"]) == (2, 5000, 5000, 6000)
    assert SR.stats(con, cid)["attempts"] == 0           # aucun run enregistré
    SR.clear_practice(con, sid)
    assert SR.practice_stats(con, cid) == {}


def test_time_loss_and_resets(con):
    cid, clock = _category(con, "A", "B"), Clock()
    run = _runs(con, cid, clock, (10, 10), (20, 10))
    run.reload()
    run.split()                                           # tentative abandonnée dans B
    clock.t += 10
    run.split()
    run.reset()
    run.reload()
    run.split()                                           # et une dans A
    run.reset()
    loss = SR.time_loss(con, cid)
    by = {r["name"]: r for r in loss}
    assert by["A"]["loss"] == 3333 and by["B"]["loss"] == 0
    assert by["A"]["resets"] == 1 and by["B"]["resets"] == 1
    assert by["A"]["reset_pct"] == 25


def test_pace_against_pb(con):
    cid, clock = _category(con, "A", "B"), Clock()
    _runs(con, cid, clock, (10, 10), (12, 13))
    rows = SR.pace(con, cid)                              # dernier run (12 + 13) contre PB (10 + 10)
    assert [(r["delta"], r["segment_delta"]) for r in rows] == [(2000, 2000), (5000, 3000)]
    rows = SR.pace(con, cid, against="best")
    assert rows[0]["ref"] == 10000


def test_trend_by_week(con):
    cid = _category(con, "A")
    gid = SR.category(con, cid)["game_id"]
    base = int(datetime.datetime(2026, 3, 2, 12).timestamp())     # un lundi
    for days, total in ((0, 30000), (1, 0), (8, 28000), (16, 25000)):
        con.execute("INSERT INTO speedrun_runs (category_id, game_id, started, total_ms) VALUES (?,?,?,?)",
                    (cid, gid, base + days * 86400, total))
    con.commit()
    t = SR.trend(con, cid, "week")
    assert [(p["attempts"], p["finished"], p["best"]) for p in t["periods"]] == [(2, 1, 30000), (1, 1, 28000), (1, 1, 25000)]
    assert t["gain"] == 5000 and t["slope"] == -2500
    assert [p["pb"] for p in t["periods"]] == [30000, 28000, 25000]
    with pytest.raises(ValueError):
        SR.trend(con, cid, "year")


PRESET = textwrap.dedent("""\
    name: Test
    start: '^NEW GAME'
    reset: '^NEW GAME'
    pause: '^LOAD START'
    resume: '^LOAD END'
    timing: igt
    igt: 'T=(\\d+)'
    splits:
      - name: One
        match: 'ONE$'
        group: Act 1
      - name: Two
        match: 'TWO$'
        group: Act 1
      - name: Three
        match: 'THREE$'
    """)


def test_simulate_matches_auto_splitter(con, tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text(PRESET)
    preset = SR.read_preset(f)
    assert preset["groups"] == ["Act 1", "Act 1", ""] and preset["timing"] == "igt"
    lines = ["noise", "ONE", "NEW GAME", "ONE", "LOAD START", "TWO", "LOAD END", "TWO", "NEW GAME", "ONE", "TWO", "THREE"]
    sim = SR.simulate(preset, lines)
    assert [(e["line"], e["kind"], e["name"]) for e in sim["events"]] == [
        (3, "start", ""), (4, "split", "One"), (5, "pause", ""), (6, "split", "Two"), (7, "resume", ""),
        (9, "reset", ""), (9, "start", ""), (10, "split", "One"), (11, "split", "Two"), (12, "split", "Three")]
    assert sim["state"] == "finished" and sim["never"] == []

    # même résultat que le vrai auto-splitter
    cid = SR.import_preset(con, _game(con), f)
    log = tmp_path / "log.txt"
    log.write_text("")
    SR.set_auto(con, cid, log_path=str(log))
    run = SR.Run(con, cid, clock=Clock())
    auto = SR.AutoSplitter(run)
    seen = []
    for n, line in enumerate(lines, 1):
        before = run.timer.index if run.timer.state == "running" else None
        auto.feed(line)
        if before is not None and run.timer.state != "idle" and run.timer.index > before:
            seen.append(n)
    assert seen == [10, 11, 12][:len(seen)] or seen[:2] == [4, 6]
    assert [n for n in seen if n in (4, 6)] == [4, 6]


def test_simulate_reports_unreached_splits():
    preset = {"auto": {"start_regex": "GO", "reset_regex": "", "pause_regex": "", "resume_regex": "", "igt_regex": ""},
              "splits": [("A", "AA"), ("B", "BB"), ("C", "")]}
    sim = SR.simulate(preset, ["GO", "AA"])
    assert sim["state"] == "running" and sim["reached"] == 1 and sim["never"] == ["B"]


def test_preset_roundtrip(con, tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text(PRESET)
    gid = _game(con)
    cid = SR.import_preset(con, gid, f)
    assert SR.category(con, cid)["timing"] == "igt" and SR.category(con, cid)["igt_regex"] == "T=(\\d+)"
    out = tmp_path / "q.yaml"
    out.write_text(SR.preset_yaml(con, cid))
    again = SR.read_preset(out)
    assert again["splits"] == SR.read_preset(f)["splits"] and again["groups"] == ["Act 1", "Act 1", ""]
    assert again["timing"] == "igt" and again["auto"]["igt_regex"] == "T=(\\d+)"


# ---------- LiveSplit ----------
LSS = textwrap.dedent("""\
    <?xml version="1.0" encoding="UTF-8"?>
    <Run version="1.7.0">
      <GameName>Super Test</GameName>
      <CategoryName>Any%</CategoryName>
      <AttemptCount>3</AttemptCount>
      <AttemptHistory>
        <Attempt id="1" started="03/02/2026 10:00:00" isStartedSynced="True" ended="03/02/2026 10:01:00" isEndedSynced="True">
          <RealTime>00:00:40.5000000</RealTime>
        </Attempt>
        <Attempt id="2" started="03/03/2026 10:00:00" isStartedSynced="True" ended="03/03/2026 10:00:20" isEndedSynced="True" />
        <Attempt id="3" started="03/04/2026 10:00:00" isStartedSynced="True" ended="03/04/2026 10:01:00" isEndedSynced="True">
          <RealTime>00:00:35.0000000</RealTime>
        </Attempt>
      </AttemptHistory>
      <Segments>
        <Segment>
          <Name>-Intro</Name>
          <SplitTimes><SplitTime name="Personal Best"><RealTime>00:00:10.0000000</RealTime></SplitTime></SplitTimes>
          <BestSegmentTime><RealTime>00:00:10.0000000</RealTime></BestSegmentTime>
          <SegmentHistory>
            <Time id="1"><RealTime>00:00:15.0000000</RealTime></Time>
            <Time id="2"><RealTime>00:00:12.0000000</RealTime></Time>
            <Time id="3"><RealTime>00:00:10.0000000</RealTime></Time>
          </SegmentHistory>
        </Segment>
        <Segment>
          <Name>{Act 1} Boss</Name>
          <SplitTimes><SplitTime name="Personal Best"><RealTime>00:00:35.0000000</RealTime></SplitTime></SplitTimes>
          <BestSegmentTime><RealTime>00:00:25.0000000</RealTime></BestSegmentTime>
          <SegmentHistory>
            <Time id="1"><RealTime>00:00:25.5000000</RealTime></Time>
            <Time id="3"><RealTime>00:00:25.0000000</RealTime></Time>
          </SegmentHistory>
        </Segment>
      </Segments>
    </Run>
    """)


def test_lss_import(con, tmp_path):
    f = tmp_path / "a.lss"
    f.write_text(LSS)
    gid = _game(con)
    res = livesplit.import_file(con, gid, f)
    assert (res["runs"], res["finished"]) == (3, 2)
    cid = res["category"]
    cat = SR.category(con, cid)
    assert cat["name"] == "Any%" and cat["timing"] == "real"
    st = SR.stats(con, cid)
    assert [s["name"] for s in st["segments"]] == ["Intro", "Boss"]
    assert [s["group"] for s in st["segments"]] == ["Act 1", "Act 1"]
    assert (st["pb"], st["attempts"], st["finished"]) == (35000, 3, 2)
    assert [s["best"] for s in st["segments"]] == [10000, 25000]
    assert st["sum_of_best"] == 35000
    assert livesplit.parse_time("1.02:03:04.5") == ((26 * 60 + 3) * 60 + 4) * 1000 + 500
    assert livesplit.format_time(62340) == "00:01:02.3400000"


def test_lss_roundtrip(con, tmp_path):
    f = tmp_path / "a.lss"
    f.write_text(LSS)
    gid = _game(con)
    cid = livesplit.import_file(con, gid, f)["category"]
    out = tmp_path / "out.lss"
    assert livesplit.export(con, cid, out) == (2, 3)
    gid2 = _game(con, "Autre")
    again = livesplit.import_file(con, gid2, out)
    a, b = SR.stats(con, cid), SR.stats(con, again["category"])
    assert (a["pb"], a["attempts"], a["finished"], a["sum_of_best"]) == (b["pb"], b["attempts"], b["finished"], b["sum_of_best"])
    assert [(s["name"], s["group"]) for s in a["segments"]] == [(s["name"], s["group"]) for s in b["segments"]]


def test_lss_rejects_garbage(con, tmp_path):
    gid = _game(con)
    for text in ("not xml", "<Run></Run>", '<!DOCTYPE x [<!ENTITY a "b">]><Run><Segments/></Run>'):
        f = tmp_path / "bad.lss"
        f.write_text(text)
        with pytest.raises(ValueError):
            livesplit.import_file(con, gid, f)
    assert SR.categories(con, gid) == []


# ---------- speedrun.com ----------
def test_speedrun_com_link_and_world_record(con, monkeypatch):
    from core import speedrun_com as SC
    calls = []

    def fake(path, params=None, timeout=15):
        calls.append(path)
        if path == "games":
            return [{"id": "g1", "names": {"international": "Jeu"}, "weblink": "https://x"},
                    {"id": "g2", "names": {"international": "Jeu 2"}}]
        if path == "games/g1/categories":
            return [{"id": "c1", "name": "Any%", "type": "per-game"}, {"id": "c2", "name": "Lvl", "type": "per-level"}]
        if path == "categories/c1/records":
            return [{"runs": [{"run": {"times": {"primary_t": 61.5}, "weblink": "https://r"}},
                              {"run": {"times": {"primary_t": 62.0}}}]}]
        raise AssertionError(path)

    monkeypatch.setattr(SC, "_get", fake)
    cid = _category(con, "A", "B")
    res = SC.link(con, cid)
    cat = SR.category(con, cid)
    assert res["wr_ms"] == 61500 and cat["wr_ms"] == 61500 and (cat["src_game"], cat["src_category"]) == ("g1", "c1")
    assert SC.refresh(con, cid)["ms"] == 61500
    SC.unlink(con, cid)
    assert SR.category(con, cid)["wr_ms"] == 0 and SC.refresh(con, cid) is None


def test_speedrun_com_missing_category_changes_nothing(con, monkeypatch):
    from core import speedrun_com as SC
    monkeypatch.setattr(SC, "_get", lambda path, params=None, timeout=15: (
        [{"id": "g1", "names": {"international": "Jeu"}}] if path == "games" else
        [{"id": "c9", "name": "100%", "type": "per-game"}]))
    cid = _category(con, "A")
    with pytest.raises(SC.SpeedrunComError):
        SC.link(con, cid)
    assert SR.category(con, cid)["src_game"] == ""


def test_speedrun_com_errors_are_wrapped(monkeypatch):
    from core import speedrun_com as SC
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.URLError("down")
    monkeypatch.setattr("urllib.request.urlopen", boom)
    with pytest.raises(SC.SpeedrunComError):
        SC.find_games("x")


def test_parse_duration():
    from core import speedrun_com as SC
    assert SC.parse_duration("1:02:03.5") == 3723500
    assert SC.parse_duration("1h02m03s") == 3723000
    assert SC.parse_duration("83.5") == 83500
    assert SC.parse_duration("abc") is None


# ---------- page web et sauvegarde ----------
def test_web_page_has_pace_loss_trend_groups_and_wr(con):
    from core import speedrun_web
    cid, clock = _category(con, "A", "B", "C"), Clock()
    ids = [s["id"] for s in SR.segments(con, cid)]
    SR.update_segment(con, ids[0], group="Acte <1>")
    SR.update_segment(con, ids[1], group="Acte <1>")
    SR.set_category(con, cid, wr_ms=61000)
    _runs(con, cid, clock, (10, 10, 10), (12, 8, 14))
    page = speedrun_web.speedrun_html(con, covers=False)
    assert "Acte &lt;1&gt;" in page and "Acte <1>" not in page
    assert SR.format_time(61000) in page                              # tuile du record du monde
    assert '<rect class="' in page and "Where you lose time" in page or "Où" in page
    # une seule semaine de runs : pas de tableau de tendance
    assert "Weekly progress" not in page and "Progression par semaine" not in page


def test_backup_keeps_groups_and_timing(con, tmp_path):
    from core import speedrun_backup
    cid, clock = _category(con, "A", "B"), Clock()
    ids = [s["id"] for s in SR.segments(con, cid)]
    SR.update_segment(con, ids[1], group="Fin")
    SR.set_category(con, cid, timing="real", wr_ms=5000)
    _runs(con, cid, clock, (10, 10))
    z = tmp_path / "b.zip"
    assert speedrun_backup.backup(con, z) == (1, 1, 1)
    gid = SR.category(con, cid)["game_id"]
    SR.delete_category(con, cid)
    res = speedrun_backup.restore(con, z)
    assert res["categories"] == 1 and res["runs"] == 1
    new = SR.categories(con, gid)[0]
    assert (new["timing"], new["wr_ms"]) == ("real", 5000)
    assert [s["grp"] for s in SR.segments(con, new["id"])] == ["", "Fin"]


# ---------- statut « Terminé » assisté (succès seulement), tirage « finir les succès » ----------
def _ach_game(con, tmp_path, lines, status="en_cours", name="Jeu", n=4):
    from core import tracker
    y = tmp_path / "g.yaml"
    y.write_text("achievements:\n" + "".join(
        f"  - {{id: {c.lower()}, name: {c}, match: '{c}'}}\n" for c in "ABCDEFGHIJ"[:n]), encoding="utf-8")
    log = tmp_path / "g.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    gid = _game(con, name)
    con.execute("UPDATE games SET status=? WHERE id=?", (status, gid))
    tracker.set_tracker(con, gid, y, log)
    tracker.scan(con, gid)
    return gid


def test_finished_is_suggested_only_when_everything_is_done(con, tmp_path):
    from core import finish
    _ach_game(con, tmp_path, ["A", "B", "C"], name="Presque")
    assert finish.pending(con) == []
    (tmp_path / "full").mkdir()
    gid = _ach_game(con, tmp_path / "full", ["A", "B", "C", "D"], name="Fini")
    sug = finish.pending(con)
    assert [s["id"] for s in sug] == [gid] and sug[0]["reasons"] == [("achievements", 4)]
    assert finish.accept(con, gid)
    assert con.execute("SELECT status FROM games WHERE id=?", (gid,)).fetchone()[0] == "termine"
    assert finish.pending(con) == []


def test_finished_dismissal_holds_until_a_new_reason(con, tmp_path):
    from core import finish
    gid = _ach_game(con, tmp_path, ["A", "B", "C", "D"])
    finish.dismiss(con, gid)
    assert finish.pending(con) == []
    cid = SR.add_category(con, gid, "Any%")
    SR.add_segment(con, cid, "S")
    SR.save_run(con, cid, 1, [1000], 1000)
    assert finish.pending(con) == []                             # un run fini ne ramène pas la proposition


def test_a_finished_speedrun_alone_never_suggests_finished(con, tmp_path):
    from core import finish
    gid = _ach_game(con, tmp_path, ["A"], name="Run seul")      # 1/4 succès
    cid = SR.add_category(con, gid, "Any%")
    SR.add_segment(con, cid, "S")
    SR.save_run(con, cid, 1, [1000], 1000)
    assert finish.pending(con) == [] and finish.suggestion(con, gid) is None


def test_finished_skips_dropped_and_finished_games(con, tmp_path):
    from core import finish
    gid = _ach_game(con, tmp_path, ["A", "B", "C", "D"], status="abandonne")
    assert finish.suggestion(con, gid) is None


def test_chase_only_keeps_games_close_to_full_achievements(con, tmp_path):
    from core import pick
    near = _ach_game(con, tmp_path, ["A", "B", "C"])             # 3/4
    (tmp_path / "far").mkdir()
    far = _ach_game(con, tmp_path / "far", ["A"], name="Loin", n=8)           # 1/8
    for gid in (near, far):
        con.execute("UPDATE games SET installed=1, session_length=0 WHERE id=?", (gid,))
    con.commit()
    installed, _owned = pick.pick_pool(con, None, None, chase=True)
    assert [g["id"] for g, _w in installed] == [near]
    installed, _owned = pick.pick_pool(con, None, None)
    assert {g["id"] for g, _w in installed} == {near, far}
    con.execute("UPDATE games SET status='termine' WHERE id=?", (near,))   # histoire finie : toujours éligible
    con.commit()
    installed, _owned = pick.pick_pool(con, None, None, chase=True)
    assert [g["id"] for g, _w in installed] == [near]
    installed, _owned = pick.pick_pool(con, None, None)
    assert {g["id"] for g, _w in installed} == {far}
    assert pick.near_completion(3, 4) == 0.75 and pick.near_completion(1, 10) is None
    assert pick.near_completion(7, 10) == 0.7 and pick.near_completion(0, 4) is None and pick.near_completion(4, 4) is None


def test_apply_preset_keeps_times_of_segments_with_the_same_name(con, tmp_path):
    cid, clock = _category(con, "A", "B", "C"), Clock()
    _runs(con, cid, clock, (10, 10, 10))
    SR.set_auto(con, cid, log_path="/some/log")
    f = tmp_path / "p.yaml"
    f.write_text("name: Renamed\nstart: GO\ntiming: real\nsplits:\n  - {name: C, match: 'c'}\n"
                 "  - {name: A, match: 'a', group: G}\n  - {name: New, match: 'n'}\n")
    preset = SR.read_preset(f)
    ch = SR.preset_changes(con, cid, preset)
    assert ch == {"added": ["New"], "removed": ["B"], "lost_times": ["B"]}
    SR.apply_preset(con, cid, preset)
    cat = SR.category(con, cid)
    assert (cat["name"], cat["timing"], cat["start_regex"], cat["log_path"]) == ("Renamed", "real", "GO", "/some/log")
    segs = SR.segments(con, cid)
    assert [(s["name"], s["regex"], s["grp"]) for s in segs] == [("C", "c", ""), ("A", "a", "G"), ("New", "n", "")]
    # le split « A » garde son temps enregistré, « B » n'a plus rien
    assert con.execute("SELECT COUNT(*) FROM speedrun_splits WHERE segment_id=?", (segs[1]["id"],)).fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM speedrun_splits").fetchone()[0] == 2


# ---------- fichiers du dépôt communautaire ajoutés ----------
ROOT = pathlib.Path(__file__).resolve().parent.parent

REPO_LOGS = {
    "thief-gold/all-missions": ["LUDODEX MISSION START | miss=1 | diff=2 | logger=1.2.0"]
    + [f"LUDODEX MISSION COMPLETE | miss={m} | diff=2 | loot=1" for m in (1, 2, 3, 4, 5, 15, 6, 7, 16, 9, 17, 10, 11, 12, 13, 14)],
    "thief-2/all-missions": ["LUDODEX MISSION START | miss=1 | diff=0 | logger=1.2.0"]
    + [f"LUDODEX MISSION COMPLETE | miss={m} | diff=0 | loot=1" for m in (1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16)],
    "mindustry/first-sectors": ["[12:00:00] GAME STARTED: groundZero | mode=survival | campaign=true | sector=groundZero | planet=serpulo",
                                "[12:05:00] SECTOR CAPTURED: groundZero | name=x | planet=serpulo",
                                "[12:15:00] SECTOR CAPTURED: frozenForest | name=x | planet=serpulo",
                                "[12:25:00] SECTOR CAPTURED: craters | name=x | planet=serpulo"],
    "lethal-company/three-quotas": ["LOBBY LOADED: host=yes", "QUOTA MET: n=1 | next=500", "QUOTA MET: n=2 | next=700",
                                    "QUOTA MET: n=3 | next=900"],
}


@pytest.mark.parametrize("entry", sorted(REPO_LOGS))
def test_new_repo_auto_splitters_run_through_a_plausible_log(entry):
    text = (ROOT / "speedrun" / f"{entry}.yaml").read_text(encoding="utf-8")
    rep = authoring.dry_run_splits(text, REPO_LOGS[entry])
    assert rep["ok"], rep["error"]
    assert rep["state"] == "finished" and rep["never"] == [] and rep["reached"] == rep["total"]
    assert all(e["name"].split()[0] in ("Mission", "Sector", "Quota") for e in rep["events"] if e["kind"] == "split")  # noms neutres


def test_repo_indexes_are_up_to_date():
    from core import community, splits_repo
    assert splits_repo.build_index(ROOT / "speedrun") == __import__("json").loads((ROOT / "speedrun" / "index.json").read_text())
    assert community.build_index(ROOT / "achievements")[0] == __import__("json").loads((ROOT / "achievements" / "index.json").read_text())


def _story(con, name, hours):
    return con.execute("INSERT INTO games (source, ext_id, name, installed, hltb_main) "
                       "VALUES ('custom', ?, ?, 1, ?)", (name, name, hours * 60)).lastrowid


def _finish_in(con, hours):
    from core import pick
    con.commit()
    return sorted(g["name"] for g, _w in pick.pick_pool(con, None, None, finish_in=hours * 60)[0])


def test_finish_in_keeps_games_close_to_the_choice(con):
    for name, hours in (("2h", 2), ("10h", 10), ("18h", 18), ("23h", 23), ("40h", 40), ("inconnu", 0)):
        _story(con, name, hours)
    assert _finish_in(con, 20) == ["18h", "23h"]


def test_finish_in_falls_back_to_the_closest(con):
    for name, hours in (("2h", 2), ("9h", 9), ("10h", 10), ("60h", 60)):
        _story(con, name, hours)
    assert _finish_in(con, 20) == ["10h", "9h"]


def test_finish_in_counts_ludodex_sessions(con):
    """Jeu sans temps fourni par sa plateforme : les sessions Ludodex réduisent la durée HLTB restante."""
    gid = _story(con, "entamé", 30)
    _story(con, "neuf", 30)
    con.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?, 1000, 37000, 600)", (gid,))
    assert _finish_in(con, 20) == ["entamé"]


def test_finish_in_fifty_hours_and_more(con):
    for name, hours in (("45h", 45), ("55h", 55), ("200h", 200)):
        _story(con, name, hours)
    assert _finish_in(con, 50) == ["200h", "55h"]


def test_finish_in_game_played_past_its_story_counts_in_full(con):
    """679 h sur un jeu de 43 h toujours « en cours » : il reste proposé pour 40 h."""
    gid = _story(con, "Morrowind", 43)
    con.execute("UPDATE games SET playtime_min=?, status='en_cours' WHERE id=?", (679 * 60, gid))
    assert _finish_in(con, 40) == ["Morrowind"]
