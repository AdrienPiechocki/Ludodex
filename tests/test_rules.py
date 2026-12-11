import glob
import pathlib
import sqlite3
import textwrap

import pytest

from core import rules, tracker
from core.migrations import migrate

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def env(tmp_path):
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    log = tmp_path / "game.log"
    log.write_text("")

    def setup(yaml_text):
        y = tmp_path / "a.yaml"
        y.write_text(textwrap.dedent(yaml_text))
        tracker.set_tracker(con, 1, y, log)

    def add(*lines):
        with open(log, "a") as f:
            f.write("\n".join(lines) + "\n")

    def scan(now=1000):
        return {a["id"]: a for a in tracker.scan(con, 1, now=now)}

    return setup, add, scan


def test_all_community_yaml_still_load():
    files = glob.glob(str(ROOT / "achievements" / "**" / "*.yaml"), recursive=True)
    assert files
    for f in files:
        assert tracker.load_tracker(f)


def test_patterns_keep_their_trailing_space():
    d = rules.compile_def({"name": "x", "any": ["item=189 "]}, 0)
    assert d["regexes"][0].search("item=189 foo") and not d["regexes"][0].search("item=1890")


def test_sequence_requires_order(env):
    setup, add, scan = env
    setup("""
    achievements:
      - {name: Ritual, sequence: ['lit torch', 'open door', 'kill boss']}
    """)
    add("kill boss", "open door", "lit torch")
    assert scan()["ritual"]["progress"] == 1            # seule la 1re étape est valide
    add("kill boss")
    a = scan()["ritual"]
    assert a["progress"] == 1 and not a["done"]
    add("open door", "noise", "kill boss")
    a = scan()["ritual"]
    assert a["done"] and a["progress"] == 3


def test_distinct_counts_unique_values_across_scans(env):
    setup, add, scan = env
    setup(r"""
    achievements:
      - {name: Explorer, distinct: 'Entered (?P<v>\w+)', count: 3}
    """)
    add("Entered Ald", "Entered Ald", "Entered Balmora")
    assert scan()["explorer"]["progress"] == 2
    add("Entered Balmora", "Entered Caldera")
    a = scan()["explorer"]
    assert a["done"] and a["progress"] == 3


def test_sum_and_number_formats(env):
    setup, add, scan = env
    setup(r"""
    achievements:
      - {name: Rich, sum: 'Gold \+(\d[\d ,.]*)', count: 1000}
    """)
    add("Gold +400", "Gold +1,5")
    a = scan()["rich"]
    assert not a["done"]
    add("Gold +599")
    assert scan()["rich"]["done"]
    assert rules.number("1 234") == 1234 and rules.number("1,234") == 1234
    assert rules.number("1.234,5") == 1234.5 and rules.number("3,5") == 3.5
    assert rules.number("abc") is None


def test_max_keeps_best(env):
    setup, add, scan = env
    setup(r"""
    achievements:
      - {name: High, max: 'Combo x(\d+)', count: 50}
    """)
    add("Combo x20", "Combo x7")
    assert scan()["high"]["progress"] == 20
    add("Combo x55")
    assert scan()["high"]["done"]


def test_reset_on_and_exclude(env):
    setup, add, scan = env
    setup("""
    achievements:
      - {name: Streak, match: 'kill', count: 3, reset_on: 'You died', exclude: 'training'}
    """)
    add("kill", "kill", "kill training", "You died", "kill")
    assert scan()["streak"]["progress"] == 1
    add("kill", "kill")
    assert scan()["streak"]["done"]


def test_requires_sees_unlock_from_same_batch(env):
    setup, add, scan = env
    setup("""
    achievements:
      - {name: Boss, match: 'boss down'}
      - {name: Cleanup, match: 'kill', count: 2, requires: [boss]}
    """)
    add("kill", "boss down", "kill", "kill")           # le 1er « kill » précède le boss : ignoré
    a = scan()
    assert a["boss"]["done"] and a["cleanup"]["done"]


def test_meta_all_of_any_of(env):
    setup, add, scan = env
    setup("""
    achievements:
      - {name: A, match: 'a'}
      - {name: B, match: 'b'}
      - {name: C, match: 'c'}
      - {name: Trio, all_of: [a, b, c]}
      - {name: Duo, any_of: [a, b, c], count: 2}
    """)
    add("a", "c")
    a = scan()
    assert a["duo"]["done"] and not a["trio"]["done"] and a["trio"]["progress"] == 2
    add("b")
    assert scan()["trio"]["done"]


def test_legacy_all_incremental(env):
    setup, add, scan = env
    setup("""
    achievements:
      - {name: Both, all: ['x=1', 'y=2']}
    """)
    add("x=1")
    assert scan()["both"]["progress"] == 1
    add("y=2")
    assert scan()["both"]["done"]


@pytest.mark.parametrize("snippet, msg", [
    ("- {name: A, sum: 'x(\\d+)'}", "seuil"),
    ("- {name: A, sum: 'x\\d+', count: 5}", "groupe"),
    ("- {name: A, match: a, sequence: [a, b]}", "seule règle"),
    ("- {name: A, all_of: [nope]}", "inconnu"),
    ("- {name: A, all_of: [b]}\n  - {name: B, all_of: [a]}", "circulaire"),
    ("- {name: A, match: '('}", "invalide"),
    ("- {name: A, match: a, count: 0}", "entier"),
])
def test_validation_errors(tmp_path, snippet, msg):
    y = tmp_path / "a.yaml"
    y.write_text("achievements:\n  " + snippet + "\n")
    with pytest.raises(ValueError, match=msg):
        tracker.load_tracker(y)


def test_lint_and_header():
    data = {"game": {"name": "G", "steam_appid": "42", "aliases": "g"},
            "achievements": [{"name": "A", "match": "x", "cuont": 3}, {"name": "B", "match": ".*"}]}
    w = rules.lint(data)
    assert any("cuont" in x for x in w) and any("ligne vide" in x for x in w)
    assert rules.parse_header(data) == {"name": "G", "steam_appid": 42, "aliases": ["g"]}


def test_snapshot_header_rescans_whole_file(tmp_path):
    """`snapshot: true` : un fichier d'état réécrit en entier est relu depuis le début."""
    import sqlite3
    from core import tracker
    from core.migrations import migrate
    y = tmp_path / "s.yaml"
    y.write_text("game:\n  name: S\n  snapshot: true\nachievements:\n"
                 "  - name: Done\n    match: 'name=\"B\"'\n"
                 "  - name: Two\n    match: 'name='\n    count: 2\n", encoding="utf-8")
    log = tmp_path / "prefs"
    log.write_text('name="A"\n', encoding="utf-8")
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'x', 'S')").lastrowid
    tracker.set_tracker(con, gid, y, log)
    st = {a["id"]: a for a in tracker.scan(con, gid)}
    assert st["two"]["progress"] == 1 and not st["done"]["done"]
    # réécrit en entier, même début : un suivi « append » ne relirait que la fin
    log.write_text('name="A"\nname="B"\n', encoding="utf-8")
    st = {a["id"]: a for a in tracker.scan(con, gid)}
    assert st["done"]["done"] and st["two"]["done"]
    log.write_text('name="A"\n', encoding="utf-8")
    st = {a["id"]: a for a in tracker.scan(con, gid)}
    assert st["done"]["done"]                       # débloqué : le reste


def test_snapshot_gzip_state_file(tmp_path):
    """Fichier d'état compressé (badges.dat de Shattered Pixel Dungeon) : décompressé avant lecture."""
    import gzip
    import sqlite3
    from core import tracker
    from core.migrations import migrate
    y = tmp_path / "g.yaml"
    y.write_text("game:\n  name: G\n  snapshot: true\nachievements:\n"
                 "  - name: Slayer\n    match: '\"MONSTERS_SLAIN_1\"'\n"
                 "  - name: Winner\n    match: '\"VICTORY\"'\n", encoding="utf-8")
    log = tmp_path / "badges.dat"
    log.write_bytes(gzip.compress(b'{"badges":["MONSTERS_SLAIN_1","UNLOCK_MAGE"]}'))
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'x', 'G')").lastrowid
    tracker.set_tracker(con, gid, y, log)
    st = {a["id"]: a for a in tracker.scan(con, gid)}
    assert st["slayer"]["done"] and not st["winner"]["done"]
    log.write_bytes(gzip.compress(b'{"badges":["MONSTERS_SLAIN_1","VICTORY"]}')[:20])  # tronqué
    st = {a["id"]: a for a in tracker.scan(con, gid)}
    assert st["slayer"]["done"] and not st["winner"]["done"]
    log.write_bytes(gzip.compress(b'{"badges":["MONSTERS_SLAIN_1","VICTORY"]}'))
    st = {a["id"]: a for a in tracker.scan(con, gid)}
    assert st["winner"]["done"]


def test_saved_state_survives_a_missing_log(tmp_path):
    """Jeu désinstallé : le log disparaît, la progression acquise reste lisible."""
    import sqlite3
    import pytest
    from core import tracker
    from core.migrations import migrate
    y = tmp_path / "s.yaml"
    y.write_text("achievements:\n  - name: Done\n    match: 'WIN'\n"
                 "  - name: Three\n    match: 'HIT'\n    count: 3\n", encoding="utf-8")
    log = tmp_path / "game.log"
    log.write_text("WIN\nHIT\n", encoding="utf-8")
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'x', 'S')").lastrowid
    tracker.set_tracker(con, gid, y, log)
    tracker.scan(con, gid)
    log.unlink()
    with pytest.raises(FileNotFoundError):
        tracker.scan(con, gid)
    st = {a["id"]: a for a in tracker.saved_state(con, gid)}
    assert st["done"]["done"] and st["three"]["progress"] == 1 and not st["three"]["done"]


# ---------- règles temporelles (within) ----------
from core import authoring as _AU  # noqa: E402
R = rules


def _ach(**kw):
    return {"name": "T", "id": "t", **kw}


def _replay(defs, lines, clock=None):
    states = {d["id"]: R.new_state() for d in defs}
    R.run(defs, states, lines, 1, clock or R.LineClock())
    return states


def test_duration_parsing():
    assert R.duration(90) == 90.0 and R.duration("90s") == 90 and R.duration("5m") == 300
    assert R.duration("1h30m") == 5400 and R.duration("1:30") == 90 and R.duration("45") == 45
    assert R.duration(0) is None and R.duration("abc") is None and R.duration(True) is None


def test_within_match_counts_inside_a_sliding_window():
    d = [R.compile_def(_ach(match="kill", count=3, within="10s"), 0)]
    slow = ["00:00:00 kill", "00:00:06 kill", "00:00:12 kill", "00:00:20 kill"]
    assert not _replay(d, slow)["t"]["unlocked_at"]                  # jamais 3 en 10 s
    fast = ["00:00:00 kill", "00:00:06 kill", "00:00:12 kill", "00:00:14 kill"]
    assert _replay(d, fast)["t"]["unlocked_at"]                      # 06, 12, 14


def test_within_ignores_lines_without_a_time():
    d = [R.compile_def(_ach(match="kill", count=2, within="10s"), 0)]
    assert not _replay(d, ["kill", "kill", "kill"])["t"]["unlocked_at"]


def test_within_sequence_restarts_when_too_slow():
    d = [R.compile_def(_ach(sequence=["A", "B", "C"], within="30s"), 0)]
    assert not _replay(d, ["00:00:00 A", "00:00:20 B", "00:01:00 C"])["t"]["unlocked_at"]
    assert _replay(d, ["00:00:00 A", "00:00:40 A", "00:00:50 B", "00:01:05 C"])["t"]["unlocked_at"]


def test_within_distinct():
    d = [R.compile_def(_ach(distinct=r"hit (\w+)", count=3, within="1m"), 0)]
    assert not _replay(d, ["00:00:00 hit a", "00:00:30 hit b", "00:01:45 hit c"])["t"]["unlocked_at"]
    assert _replay(d, ["00:00:00 hit a", "00:00:30 hit a", "00:00:40 hit b", "00:01:05 hit c"])["t"]["unlocked_at"]


def test_within_survives_a_scan_boundary():
    d = R.compile_def(_ach(match="kill", count=3, within="10s"), 0)
    st = R.new_state()
    R.run([d], {"t": st}, ["00:00:00 kill", "00:00:04 kill"], 1, R.LineClock())
    seen, extra = R.dump_state(d, st)
    row = {"count": st["count"], "unlocked_at": 0, "seen_patterns": seen, "state": extra}
    st2 = R.load_state(d, row)
    R.run([d], {"t": st2}, ["00:00:08 kill"], 2, R.LineClock())
    assert st2["unlocked_at"]


def test_within_validation():
    with pytest.raises(ValueError):
        R.compile_def(_ach(match="x", count=2, within="soon"), 0)
    with pytest.raises(ValueError):
        R.compile_def(_ach(sum="x (\\d+)", count=5, within="1m"), 0)
    assert any("within" in w for w in R.lint({"achievements": [_ach(match="x", within="5m", description="d")]}))


def test_line_clock_formats():
    c = R.LineClock()
    assert c.parse("[2026-03-04 21:05:09] x") == pytest.approx(
        __import__("datetime").datetime(2026, 3, 4, 21, 5, 9).timestamp())
    assert c.parse("1700000000 x") == 1700000000 and c.parse("1700000000123 x") == pytest.approx(1700000000.123)
    a = c.parse("23:59:58 x")
    assert c.parse("00:00:02 y") - a == pytest.approx(4)             # minuit passé
    assert c.parse("no time here") is None
    custom = R.LineClock(r"t=(\d+)ms", None)
    assert custom.parse("foo t=1500ms") == 1500 and custom.parse("foo") is None
    fmt = R.LineClock(r"^(\d{2}/\d{2}/\d{4})", "%d/%m/%Y")
    assert fmt.parse("04/03/2026 hi") is not None


def test_dry_run_reports_unlock_line_and_progress():
    text = ("achievements:\n"
            "  - {id: a, name: A, match: 'boss dead'}\n"
            "  - {id: b, name: B, match: 'coin', count: 5}\n")
    rep = _AU.dry_run_achievements(text, ["x", "coin", "boss dead", "coin"])
    by = {r["id"]: r for r in rep["results"]}
    assert by["a"]["unlocked"] and by["a"]["line"] == 3 and by["a"]["text"] == "boss dead"
    assert not by["b"]["unlocked"] and by["b"]["progress"] == 2
    assert not _AU.dry_run_achievements("achievements: [", [])["ok"]
    assert not _AU.dry_run_achievements("achievements:\n  - {name: X}\n", [])["ok"]


def test_log_scanner_suggests_rules_that_pass_their_own_dry_run():
    lines = [f"[21:00:0{i % 10}] Enemy killed: {['Goblin', 'Orc', 'Troll'][i % 3]}" for i in range(30)]
    lines += [f"Level up! now level {n}" for n in range(1, 8)] + ["Boss defeated: Dragon"]
    items = _AU.suggest_achievements(lines)
    kinds = {next(k for k in ("distinct", "max", "match") if k in i) for i in items}
    assert kinds == {"distinct", "max", "match"}
    rep = _AU.dry_run_achievements(_AU.to_yaml(items), lines)
    assert rep["ok"] and all(r["unlocked"] for r in rep["results"])


def test_split_suggestions_find_milestones_and_loads():
    lines = ["NEW GAME", "LOAD START", "LOAD END", "tick", "tick", "tick", "Boss 1 down", "tick", "Credits"]
    sug = _AU.suggest_splits(lines)
    assert sug["start"] and sug["pause"] and sug["resume"]
    assert [s["name"] for s in sug["splits"]] == ["Boss 1 down", "Credits"]
    rep = _AU.dry_run_splits(_AU.splits_to_yaml(sug), lines)
    assert rep["ok"] and rep["state"] == "finished" and rep["never"] == []


def _mem_con():
    import sqlite3
    from core.migrations import migrate
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    return con


def test_new_pack_version_keeps_unlock_dates(tmp_path):
    """Une mise à jour du fichier recompte tout, mais un succès déjà obtenu garde sa date — même renommé (`replaces`)."""
    y = tmp_path / "g.yaml"
    y.write_text("achievements:\n  - {id: boss, name: Boss, match: 'BOSS'}\n"
                 "  - {id: coins, name: Coins, match: 'COIN', count: 2}\n", encoding="utf-8")
    log = tmp_path / "g.log"
    log.write_text("BOSS\nCOIN\nCOIN\n", encoding="utf-8")
    con = _mem_con()
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'x', 'G')").lastrowid
    tracker.set_tracker(con, gid, y, log)
    first = {a["id"]: a for a in tracker.scan(con, gid, now=1000)}
    assert first["boss"]["unlocked_at"] == 1000
    y.write_text("achievements:\n  - {id: boss-fight, name: Boss fight, match: 'BOSS', replaces: [boss]}\n"
                 "  - {id: coins, name: Coins, match: 'COIN', count: 2}\n"
                 "  - {id: new, name: New, match: 'COIN'}\n", encoding="utf-8")
    second = {a["id"]: a for a in tracker.scan(con, gid, now=5000)}
    assert second["boss-fight"]["unlocked_at"] == 1000
    assert second["coins"]["unlocked_at"] == 1000
    assert second["new"]["unlocked_at"] == 5000           # vraiment nouveau


def test_pack_version_comparison_and_update_status():
    from core import community as C
    assert C.version_key("1.10") > C.version_key("1.9") and C.version_key("2.0") > C.version_key("2.0-beta")
    assert C.version_key("1.0") == C.version_key("1") and C.version_key("") < C.version_key("0.1")
    entry = {"id": "g", "sha256": "bb", "version": "1.2"}
    have = {"g": {"sha256": "aa", "version": "1.1"}}
    assert C.update_status(entry, {}) == "absent"
    assert C.update_status(entry, have) == "new"
    assert C.update_status({**entry, "version": "1.1"}, have) == "changed"
    assert C.update_status({**entry, "version": "1.0"}, have) == "older"
    assert C.update_status({**entry, "sha256": "aa"}, have) == "current"
