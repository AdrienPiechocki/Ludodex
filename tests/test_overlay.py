"""Overlay : configuration, formats, placement, lectures de la base (sans GTK)."""
import datetime, json, time

import picker as P
from core import overlay as core_overlay
from overlay import config, data


def test_defaults_when_file_missing_or_broken(tmp_path):
    assert config.load(tmp_path / "nope.json") == config.normalize(None)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert config.load(bad) == config.normalize(None)


def test_normalize_clamps_and_rejects_wrong_types():
    cfg = config.normalize({"dim": 9, "widgets": {
        "clock": {"opacity": 0, "x": -3, "mode": "bogus", "hour24": "yes", "size": 1e9},
        "notes": {"width": "big"}, "unknown": {"x": 1}}})
    c = cfg["widgets"]["clock"]
    assert cfg["dim"] == 0.8
    assert c["opacity"] == 0.2 and c["x"] == 0.0 and c["size"] == 120
    assert c["mode"] == "clock" and c["hour24"] is True
    assert cfg["widgets"]["notes"]["width"] == config.DEFAULTS["widgets"]["notes"]["width"]
    assert "unknown" not in cfg["widgets"]


def test_save_load_roundtrip(tmp_path):
    cfg = config.normalize(None)
    cfg["widgets"]["clock"]["mode"] = "stopwatch"
    cfg["widgets"]["notes"]["x"] = 0.25
    path = tmp_path / "sub" / "overlay.json"
    assert config.save(cfg, path)
    assert config.load(path) == cfg
    assert json.loads(path.read_text())["widgets"]["clock"]["mode"] == "stopwatch"


def test_clock_and_duration_formats():
    t = datetime.datetime(2026, 1, 2, 14, 5, 9)
    assert config.clock_text(t) == "14:05"
    assert config.clock_text(t, seconds=True) == "14:05:09"
    assert config.clock_text(t, hour24=False) == "2:05 PM"
    assert config.clock_text(t.replace(hour=0), hour24=False, seconds=True) == "12:05:09 AM"
    assert config.duration_text(754) == "12:34"
    assert config.duration_text(3725) == "1:02:05"
    assert config.duration_text(3725, seconds=False) == "1:02"
    assert config.duration_text(-5) == "00:00"


def test_place_keeps_widget_on_screen_and_inverts():
    assert config.place(0, 0, 1920, 1080, 200, 100) == (0, 0)
    assert config.place(1, 1, 1920, 1080, 200, 100) == (1720, 980)
    assert config.place(5, -2, 1920, 1080, 200, 100) == (1720, 0)       # bornée
    assert config.place(1, 1, 100, 100, 300, 300) == (0, 0)             # plus grand que l'écran
    fx, fy = config.fraction(860, 490, 1920, 1080, 200, 100)
    assert config.place(fx, fy, 1920, 1080, 200, 100) == (860, 490)
    assert config.fraction(-50, 5000, 1920, 1080, 200, 100) == (0.0, 1.0)


def _game(con):
    con.execute("INSERT INTO games (name, source, ext_id) VALUES ('G','custom','custom:g')")
    con.commit()
    return con.execute("SELECT id FROM games WHERE name='G'").fetchone()[0]


def test_session_and_unlock_reading():
    con = P.db()
    gid = _game(con)
    assert data.open_session(con, gid) is None
    con.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?,?,0,0)", (gid, 1000))
    con.commit()
    sid, started = data.open_session(con, gid)
    assert started == 1000 and data.session_is_open(con, sid)
    P.close_session(con, sid, now=2000)
    assert not data.session_is_open(con, sid) and data.open_session(con, gid) is None

    before = data.unlocked(con, gid)
    assert before == {}
    con.execute("INSERT INTO achievements (game_id, ach_id, count, unlocked_at) VALUES (?,?,1,?)",
                (gid, "boss", int(time.time())))
    con.execute("INSERT INTO steam_achievements (game_id, ach_id, title, earned_at) VALUES (?,?,?,?)",
                (gid, "FIRST", "Premier sang", 5))
    con.execute("INSERT INTO steam_achievements (game_id, ach_id, title, earned_at) VALUES (?,?,?,0)",
                (gid, "LOCKED", "Pas encore"))
    con.commit()
    now = data.unlocked(con, gid)
    assert {a["title"] for a in data.new_unlocks(before, now)} == {"boss", "Premier sang"}
    assert data.new_unlocks(now, now) == []


def test_start_respects_setting_and_env(monkeypatch):
    con = P.db()
    calls = []
    monkeypatch.setattr(core_overlay, "_spawn", lambda args: calls.append(args) or True)
    assert core_overlay.start(con, 7) is True and calls == [["--game", "7"]]
    P.set_setting(con, "overlay_enabled", "0")
    assert core_overlay.start(con, 7) is False and len(calls) == 1


def test_start_respects_per_game_setting(monkeypatch):
    con = P.db()
    P.set_setting(con, "overlay_enabled", "1")
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'x', 'X')").lastrowid
    calls = []
    monkeypatch.setattr(core_overlay, "_spawn", lambda args: calls.append(args) or True)
    assert core_overlay.start(con, gid) is True
    con.execute("UPDATE games SET overlay_off=1 WHERE id=?", (gid,))
    con.commit()
    assert core_overlay.start(con, gid) is False and len(calls) == 1


def test_spawn_is_blocked_by_env_guard(monkeypatch):
    # conftest pose LUDODEX_NO_OVERLAY : aucun test ne doit lancer un vrai overlay
    monkeypatch.setattr(core_overlay.subprocess, "Popen", lambda *a, **k: 1 / 0)
    assert core_overlay._spawn(["--toggle"]) is False


# ---------- fenêtre du jeu : échelle, réduite, reconnaissance ----------
from overlay import windows as W


def test_parsers():
    cr = W.parse_cyberrealm(json.dumps([{"wid": 3, "pid": 42, "title": "Game", "app_id": "g",
                                          "width": 1280, "height": 720, "hidden": True}]))
    assert cr == [W.Win(42, "Game", "g", 1280, 720, True, False, wid=3)]
    hy = W.parse_hyprland(json.dumps([
        {"pid": 7, "title": "T", "class": "c", "size": [1920, 1080], "mapped": True,
         "hidden": False, "workspace": {"name": "1"}},
        {"pid": 8, "title": "S", "class": "s", "size": [800, 600], "mapped": True,
         "hidden": False, "workspace": {"name": "special:magic"}},
        {"pid": 9, "size": [1, 1], "mapped": False}]))
    assert [(w.pid, w.minimized) for w in hy] == [(7, False), (8, True)]
    kw = W.parse_kwin(json.dumps([{"pid": 1, "title": "x", "app_id": "y", "width": 10, "height": 20,
                                    "minimized": True, "active": True}]))
    assert kw[0].minimized and kw[0].active
    assert W.parse_kwin("not json") == W.parse_cyberrealm("{}") == W.parse_hyprland("") == []


def test_pick_window_prefers_pid_then_name():
    a = W.Win(100, "Launcher", "steam", 400, 300, False, False)
    b = W.Win(200, "Hollow", "hk", 1920, 1080, False, False)
    c = W.Win(200, "Hollow dialog", "hk", 300, 200, False, False)
    d = W.Win(300, "Other", "o", 800, 600, False, False)
    assert W.pick_window([a, b, c, d], {200}, "Hollow Knight") is b          # même PID : la plus grande
    assert W.pick_window([a, d], {999}, "Launcher stuff") is None            # rien ne correspond
    assert W.pick_window([a, b], set(), "abc") is None                       # nom trop court : pas de devinette
    named = W.Win(5, "Hollow Knight", "x", 10, 10, False, False)
    assert W.pick_window([a, named], set(), "Hollow Knight") is named


def test_descendants_and_detect():
    tree = {1: [2, 3], 2: [4], 4: [5], 9: [10]}
    assert W.descendants(1, tree) == {1, 2, 3, 4, 5}
    assert W.descendants(7, tree) == {7}
    assert W.detect({"WAYLAND_DISPLAY": "cyberrealm-0"}) == "cyberrealm"
    assert W.detect({"HYPRLAND_INSTANCE_SIGNATURE": "x"}) == "hyprland"
    assert W.detect({"XDG_CURRENT_DESKTOP": "KDE"}) == "kwin"
    assert W.detect({"XDG_CURRENT_DESKTOP": "sway"}) is None


def test_start_passes_pid(monkeypatch):
    con = P.db()
    calls = []
    monkeypatch.setattr(core_overlay, "_spawn", lambda args: calls.append(args) or True)
    P.set_setting(con, "overlay_enabled", "1")
    core_overlay.start(con, 3, 4242)
    assert calls == [["--game", "3", "--pid", "4242"]]


def test_hyprland_and_kwin_report_the_active_window():
    hy = W.parse_hyprland(json.dumps([
        {"pid": 1, "size": [1, 1], "mapped": True, "workspace": {"name": "1"}, "focusHistoryID": 0},
        {"pid": 2, "size": [1, 1], "mapped": True, "workspace": {"name": "1"}, "focusHistoryID": 1}]))
    assert [w.active for w in hy] == [True, False]      # sert à départager deux fenêtres du même jeu


def test_pick_window_falls_back_to_processes_born_after_the_session():
    old = W.Win(10, "Ludodex", "io.github.Ludodex", 1920, 1088, False, False)
    konsole = W.Win(11, "Konsole", "konsole", 1920, 1088, False, True)
    game = W.Win(500, "OpenMW", "openmw", 1920, 1080, False, False)
    born = {10: 1000.0, 11: 1500.0, 500: 2005.0}
    assert W.pick_window([old, konsole, game], set(), "The Elder Scrolls III: Morrowind",
                         since=2000.0, started=born.get) is game           # ni PID ni titre : né après le début
    assert W.pick_window([old, konsole], set(), "Morrowind", since=2000.0, started=born.get) is None
    assert W.pick_window([old, game], set(), "Morrowind", since=None, started=born.get) is None
    assert W.pick_window([old, game], {10}, "x", since=2000.0, started=born.get) is old   # le PID prime


def test_confine_fenetre_et_plein_ecran():
    mons = [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)]
    win = W.Win(1, "g", "g", 800, 600, False, False, 100, 50)
    assert W.confine(win, mons) == (0, (100, 50, 1020, 430))
    full = W.Win(1, "g", "g", 1920, 1080, False, False, 0, 0)
    assert W.confine(full, mons) == (0, (0, 0, 0, 0))
    second = W.Win(1, "g", "g", 1000, 700, False, False, 2000, 100)    # centre sur la 2e sortie
    assert W.confine(second, mons) == (1, (80, 100, 1480, 640))
    assert W.confine(W.Win(1, "g", "g", 800, 600, False, False), mons) is None     # position inconnue
    assert W.confine(None, mons) is None


def test_positions_poussees_par_les_compositeurs():
    hy = W.parse_hyprland(json.dumps([{"pid": 1, "size": [800, 600], "at": [10, 20], "mapped": True}]))
    assert (hy[0].x, hy[0].y) == (10, 20)
    kw = W.parse_kwin(json.dumps([{"pid": 1, "width": 10, "height": 20, "x": 5, "y": 6}]))
    assert (kw[0].x, kw[0].y) == (5, 6)


def test_cyberrealm_position_en_mode_focus():
    cr = W.parse_cyberrealm(json.dumps([{"pid": 1, "width": 800, "height": 600, "x": 560, "y": 240},
                                        {"pid": 2, "width": 5, "height": 5}]))
    assert (cr[0].x, cr[0].y) == (560, 240) and (cr[1].x, cr[1].y) == (None, None)


def test_kwin_fenetre_recouverte():
    kw = W.parse_kwin(json.dumps([{"pid": 1, "covered": True}, {"pid": 2}]))
    assert kw[0].covered is True and kw[1].covered is False


def _hypr(clients, monitors):
    return json.dumps(clients) + W.HYPR_SEP + json.dumps(monitors)


def test_hyprland_fenetre_recouverte():
    mons = [{"activeWorkspace": {"id": 1}}]
    game = {"pid": 1, "class": "g", "title": "g", "at": [100, 100], "size": [800, 600], "mapped": True,
            "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 1}
    # une autre fenêtre du même workspace, focalisée plus récemment, qui chevauche le jeu
    above = dict(game, pid=2, at=[700, 100], size=[600, 400], focusHistoryID=0)
    assert [w.covered for w in W.parse_hyprland(_hypr([game, above], mons))] == [True, False]
    assert W.parse_hyprland(_hypr([game], mons))[0].covered is False
    # même workspace mais l'autre fenêtre est derrière (focus plus ancien) : le jeu reste visible
    behind = dict(above, focusHistoryID=5)
    assert W.parse_hyprland(_hypr([game, behind], mons))[0].covered is False
    # aucun chevauchement
    apart = dict(above, at=[1000, 800], size=[200, 100])
    assert W.parse_hyprland(_hypr([game, apart], mons))[0].covered is False
    # même processus (dialogue du jeu) : ne recouvre pas
    assert W.parse_hyprland(_hypr([game, dict(above, pid=1)], mons))[0].covered is False
    # workspace non affiché : recouverte
    other_ws = dict(game, workspace={"id": 2, "name": "2"})
    assert W.parse_hyprland(_hypr([other_ws], mons))[0].covered is True
    # sans la liste des écrans : on ne sait pas, donc visible
    assert W.parse_hyprland(json.dumps([other_ws]))[0].covered is False


def test_cyberrealm_covered():
    cr = W.parse_cyberrealm(json.dumps([{"pid": 1, "covered": True}, {"pid": 2}]))
    assert [w.covered for w in cr] == [True, False]


def test_cyberrealm_wid_pour_lier_l_overlay():
    cr = W.parse_cyberrealm(json.dumps([{"pid": 1, "wid": 17}, {"pid": 2}]))
    assert (cr[0].wid, cr[1].wid) == (17, None)


def test_pick_window_cyberrealm_pid_inconnu():
    old = W.Win(5, "Konsole", "konsole", 1920, 1080, False, False, wid=16)
    game = W.Win(-1, "Weird Title", "", 1280, 720, False, False, wid=40)       # X11 : pid introuvable
    dialog = W.Win(-1, "dlg", "", 300, 200, False, False, wid=41)
    pre = W.Win(-1, "avant", "", 1920, 1080, False, False, wid=12)             # présente avant le suivi
    assert W.pick_window([old, pre, dialog, game], {999}, "Other", wid_floor=16) == game
    assert W.pick_window([old, pre], {999}, "Other", wid_floor=16) is None
    assert W.pick_window([old, game], {999}, "Other") is None                   # sans plancher : inchangé


def test_spawn_flatpak_sous_cyberrealm_part_de_l_hote(monkeypatch):
    """Dans Flatpak, avec CyberRealm sur l'hôte : `cyberrealm-launch flatpak run …` via flatpak-spawn."""
    import subprocess
    from core import platform as plat
    seen = []
    monkeypatch.setenv("FLATPAK_ID", "io.example.Ludodex")
    monkeypatch.delenv("LUDODEX_NO_OVERLAY", raising=False)
    monkeypatch.setattr(core_overlay, "command", lambda: ["/app/bin/ludodex-overlay"])
    monkeypatch.setattr(core_overlay, "_cyberrealm_on_host", lambda: True)
    monkeypatch.setattr(plat, "cyberrealm_wrapper", lambda: ["/home/u/.local/bin/cyberrealm-launch"])
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: seen.append(argv))
    assert core_overlay._spawn(["--game", "3", "--pid", "9"]) is True
    argv = seen[0]
    assert argv[:3] == ["flatpak-spawn", "--host", "sh"]
    assert "--env=LUDODEX_OVERLAY_TRACKER=cyberrealm" in argv and argv[-4:] == ["--game", "3", "--pid", "9"]
    assert argv[argv.index("flatpak", 3) - 1].endswith("cyberrealm-launch")


def test_achievement_list_all_sources(tmp_path):
    con = P.db()
    gid = con.execute("INSERT INTO games (name, source, ext_id) VALUES ('L','custom','custom:list')").lastrowid
    con.commit()
    assert data.achievement_list(con, gid) == [] and data.list_summary([]) == (0, 0, 0.0)
    yaml = tmp_path / "g.yaml"
    yaml.write_text("achievements:\n"
                    "  - id: boss\n    name: Boss\n    match: boss\n"
                    "  - id: kills\n    name: Tueur\n    match: kill\n    count: 4\n"
                    "  - id: secret\n    name: Secret\n    match: s\n    hidden: true\n")
    log = tmp_path / "g.log"
    log.write_text("")
    P.set_setting(con, f"tracker_yaml_{gid}", str(yaml))
    P.set_setting(con, f"tracker_log_{gid}", str(log))
    con.execute("INSERT INTO achievements (game_id, ach_id, count, unlocked_at) VALUES (?,'boss',1,1000)", (gid,))
    con.execute("INSERT INTO achievements (game_id, ach_id, count, unlocked_at) VALUES (?,'kills',3,0)", (gid,))
    con.execute("INSERT INTO steam_achievements (game_id, ach_id, title, earned_at) VALUES (?,'S','Steam',0)",
                (gid,))
    con.commit()
    items = {a["title"]: a for a in data.achievement_list(con, gid)}
    assert items["Boss"]["done"] and items["Boss"]["unlocked_at"] == 1000
    assert (items["Tueur"]["progress"], items["Tueur"]["target"], items["Tueur"]["done"]) == (3, 4, False)
    assert items["Secret"]["hidden"] and not items["Secret"]["done"]
    steam_on = P.steam_enabled(con)
    assert ("Steam" in items) == steam_on
    done, total, frac = data.list_summary(list(items.values()))
    assert done == 1 and total == 3 + steam_on
    assert abs(frac - (1 + 0.75) / total) < 1e-9


def test_list_filter_config_is_validated():
    cfg = config.normalize({"widgets": {"achievements": {"filter": "bogus", "width": 5000}}})
    a = cfg["widgets"]["achievements"]
    assert a["filter"] == "all" and a["width"] == 1200 and a["list_open"] is False
    cfg = config.normalize({"widgets": {"achievements": {"filter": "locked", "list_open": True}}})
    assert cfg["widgets"]["achievements"]["filter"] == "locked"
    assert cfg["widgets"]["achievements"]["list_open"] is True


# ---------- rappels, succès suivis, tri / filtre, récap, Rewind ----------
from overlay import rewind


def test_due_alert_break_and_limit():
    assert config.due_alert(59 * 60, every_min=60) is None
    assert config.due_alert(60 * 60, every_min=60) == ("break", 1)
    assert config.due_alert(125 * 60, every_min=60) == ("break", 2)
    assert config.due_alert(10_000, every_min=0, limit_min=0) is None
    assert config.due_alert(90 * 60, every_min=60, limit_min=90) == ("limit", 0)
    assert config.due_alert(90 * 60 + config.LIMIT_REPEAT_SEC, 60, 90) == ("limit", 1)


def test_normalize_new_fields_and_tracked():
    cfg = config.normalize({"widgets": {"achievements": {"sort": "bogus", "source": "steam"},
                                        "rewind": {"buffer_min": 999, "on_achievement": "clip"}},
                            "tracked": {"3": ["steam:A", 4, "log:b"], "4": "nope", "5": []}})
    assert cfg["widgets"]["achievements"]["sort"] == "origin"
    assert cfg["widgets"]["achievements"]["source"] == "steam"
    assert cfg["widgets"]["rewind"]["buffer_min"] == 30
    assert cfg["widgets"]["rewind"]["on_achievement"] == "clip"
    assert cfg["tracked"] == {"3": ["steam:A", "log:b"]}
    assert set(config.WIDGETS) == set(config.DEFAULTS["widgets"])


def _item(key, done=False, at=0, progress=0, target=1, points=None, hidden=False, title=None, source="log"):
    return {"key": key, "title": title or key, "description": "", "icon": "🏆", "icon_url": "",
            "done": done, "unlocked_at": at, "progress": progress, "target": target,
            "hidden": hidden, "points": points, "source": source}


def test_sort_filter_and_tracked_items():
    items = [_item("a", progress=1, target=4), _item("b", done=True, at=10), _item("c", done=True, at=20),
             _item("d", progress=3, target=4, points=5, source="ra"), _item("s", hidden=True, title="Secret")]
    assert [a["key"] for a in data.sort_items(items, "recent")] == ["c", "b", "a", "d", "s"]
    assert [a["key"] for a in data.sort_items(items, "progress")][:2] == ["d", "a"]
    assert data.sort_items(items, "points")[0]["key"] == "d"
    assert data.sources_of(items) == ["log", "ra"]
    assert [a["key"] for a in data.visible_items(items, source="ra")] == ["d"]
    # un secret ne se trouve pas par son vrai nom… sauf une fois révélé individuellement
    assert data.visible_items(items, query="secret") == []
    assert [a["key"] for a in data.visible_items(items, query="secret", revealed={"s"})] == ["s"]
    pinned, auto = data.tracked_items(items, ["c", "zz", "a"])
    assert [a["key"] for a in pinned] == ["c", "a"] and not auto
    near, auto = data.tracked_items(items, [], auto=True, count=1)
    assert [a["key"] for a in near] == ["d"] and auto
    assert data.tracked_items(items, [], auto=False) == ([], False)


def test_icon_url():
    assert data.icon_url("https://x/y.jpg") == "https://x/y.jpg"
    assert data.icon_url("12345") == data.RA_BADGE.format("12345")
    assert data.icon_url("🗡") == data.icon_url("") == ""


def test_recap_needs_gap_and_something_to_show():
    con = P.db()
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'rc', 'Recap')").lastrowid
    sid = con.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?, 1000, 1600, 10)",
                      (gid,)).lastrowid
    con.commit()
    later = 1600 + 9 * 3600
    assert data.recap(con, gid, later, 8, exists=lambda p: True, items=[]) is None   # courte et vide
    data.add_capture(con, gid, "screenshot", "/nope/a.png", 1200, "")
    assert data.recap(con, gid, later, 8, exists=lambda p: False, items=[]) is None  # fichier effacé
    assert len(data.recap(con, gid, later, 8, exists=lambda p: True, items=[])["captures"]) == 1
    assert data.recap(con, gid, 1600 + 3600, 8, exists=lambda p: True, items=[]) is None  # trop tôt
    # sans capture : un succès, une note modifiée ou un pense-bête suffisent
    con.execute("INSERT INTO steam_achievements (game_id, ach_id, title, earned_at) VALUES (?, 'X', 'Boss', 1300)",
                (gid,))
    con.commit()
    items = [{"done": True, "unlocked_at": 500}, {"done": True, "unlocked_at": 1300},
             {"done": False, "unlocked_at": 0}, {"done": True, "unlocked_at": 99999}]
    r = data.recap(con, gid, later, 8, exists=lambda p: False, items=items)
    assert r["unlocks"] == [{"at": 1300, "title": "Boss"}] and r["captures"] == []
    assert r["progress"] == {"before": 1, "after": 2, "total": 4}
    con.execute("DELETE FROM steam_achievements")
    con.execute("INSERT INTO game_notes (game_id, title, body, position, updated) VALUES (?, '', ?, 0, 1500)",
                (gid, "## Quête\n- [ ] trouver la clé du donjon"))
    con.commit()
    r = data.recap(con, gid, later, 8, exists=lambda p: False, items=[])
    assert r["notes"] == [{"id": r["notes"][0]["id"], "label": "Note 1", "excerpt": "Quête"}]
    assert r["progress"] is None
    con.execute("UPDATE game_notes SET updated=1")
    data.set_memo(con, sid, "  battre le\nboss  ")
    r = data.recap(con, gid, later, 8, exists=lambda p: False, items=[])
    assert r["notes"] == [] and r["memo"] == {"text": "battre le boss", "started": 1000}
    # longue session sans rien d'autre : récap quand même
    con.execute("UPDATE sessions SET memo='', minutes=45, ended=3700")
    con.commit()
    assert data.recap(con, gid, 3700 + 9 * 3600, 8, exists=lambda p: False, items=[]) is not None


def test_memo_and_note_excerpt():
    con = P.db()
    gid = con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'm', 'Memo')").lastrowid
    old = con.execute("INSERT INTO sessions (game_id, started, ended) VALUES (?, 100, 200)", (gid,)).lastrowid
    con.execute("INSERT INTO sessions (game_id, started, ended) VALUES (?, 300, 400)", (gid,))
    cur = con.execute("INSERT INTO sessions (game_id, started, ended) VALUES (?, 500, 0)", (gid,)).lastrowid
    data.set_memo(con, old, "acte 2")
    data.set_memo(con, cur, "en cours")
    assert data.get_memo(con, cur) == "en cours"
    assert data.last_memo(con, gid, 500) == {"text": "acte 2", "started": 100}   # le plus récent non vide, clos
    assert data.last_memo(con, gid, 100) is None
    assert data.note_excerpt("\n\n- [x] fait\n") == "fait"
    assert data.note_excerpt("> " + "a" * 200, 10) == "a" * 9 + "…"
    assert data.note_excerpt("   ") == ""
    assert data.progress_between([], 0, 1) is None


def test_rewind_names_and_commands(tmp_path):
    assert rewind.safe_name('a/b:c*?"') == "a b c"
    assert rewind.safe_name("") == "Game"
    when = datetime.datetime(2026, 3, 4, 5, 6, 7).timestamp()
    f = rewind.capture_file(tmp_path, "Hollow/Knight", "clip", when, "mp4")
    assert f == tmp_path / "Ludodex" / "Hollow Knight" / "Hollow Knight 2026-03-04 05-06-07 clip.mp4"
    f.parent.mkdir(parents=True)
    f.write_text("x")
    assert rewind.unique(f).name == "Hollow Knight 2026-03-04 05-06-07 clip (2).mp4"
    # capture automatique : le(s) succès dans le nom, nettoyés et bornés
    f = rewind.capture_file(tmp_path, "HK", "screenshot", when, "png", "Boss: Hornet, Sans/faute")
    assert f.name == "HK 2026-03-04 05-06-07 - Boss Hornet, Sans faute.png"
    f = rewind.capture_file(tmp_path, "HK", "clip", when, "mp4", "Boss")
    assert f.name == "HK 2026-03-04 05-06-07 clip - Boss.mp4"
    assert rewind.capture_file(tmp_path, "HK", "clip", when, "mp4", " ..").name == "HK 2026-03-04 05-06-07 clip.mp4"
    long = rewind.label_part("é" * 200)
    assert len(long.encode()) <= rewind.LABEL_BYTES and long.endswith("…") and long.startswith("éé")
    argv = rewind.replay_argv("DP-1", 300, 60, "default_output", 10000, "/out", "/s.sock")
    assert argv[:3] == ["gpu-screen-recorder", "-w", "DP-1"] and "-ipc" in argv and "default_output" in argv
    assert "-restore-portal-session" in rewind.replay_argv("portal", 60, 30, False, 5000, "/o", "/s")
    cmds = rewind.screenshot_argvs("DP-1", "/x.png", {"grim", "spectacle"})
    assert cmds[0] == ["grim", "-o", "DP-1", "/x.png"] and cmds[1][0] == "spectacle"
    assert rewind.screenshot_argvs("screen", "/x.png", set()) == []
    assert json.loads(rewind.ipc_request("save-replay", {"seconds": 5}, 3)) == {
        "id": 3, "name": "save-replay", "data": {"seconds": 5}}
    assert rewind.socket_path({"XDG_RUNTIME_DIR": "/run/u", "FLATPAK_ID": "x.y"}) == "/run/u/app/x.y/ludodex-gsr.sock"


def test_game_audio_only_and_virtual_output():
    dump = json.dumps([
        {"info": {"props": {"media.class": "Stream/Output/Audio", "application.process.id": 42,
                            "application.name": "Hollow Knight"}}},
        {"info": {"props": {"media.class": "Stream/Output/Audio", "application.process.id": 7,
                            "application.name": "Firefox"}}},
        {"info": {"props": {"media.class": "Stream/Output/Audio", "application.process.id": "43",
                            "application.process.binary": "wine64-preloader"}}},
        {"info": {"props": {"media.class": "Audio/Sink", "application.process.id": 42}}},
        {"info": None}])
    assert rewind.game_audio_names({42, 43}, dump) == ["Hollow Knight", "wine64-preloader"]
    assert rewind.game_audio_names({1}, dump) == [] and rewind.game_audio_names({42}, "garbage") == []
    assert rewind.audio_source(["A", "B"]) == "app:A|app:B" and rewind.audio_source([]) == ""
    assert rewind.replay_argv("DP-1", 60, 30, None, 5000, "/o", "/s").count("-a") == 0
    assert "app:A" in rewind.replay_argv("DP-1", 60, 30, "app:A", 5000, "/o", "/s")
    # sortie virtuelle (CyberRealm) : grim sur CETTE sortie seulement, jamais gpu-screen-recorder « screen »
    tools = {"gpu-screen-recorder", "grim", "spectacle"}
    assert rewind.screenshot_argvs("HEADLESS-1", "/x.png", tools, gsr_ok=False) == [["grim", "-o", "HEADLESS-1", "/x.png"]]
    assert rewind.screenshot_argvs("HEADLESS-1", "/x.png", {"gpu-screen-recorder"}, gsr_ok=False) == []
    cfg = config.normalize({"widgets": {"rewind": {"audio_src": "bogus"}}})
    assert cfg["widgets"]["rewind"]["audio_src"] == "game"


def test_portal_capture_never_falls_back_to_a_screen():
    tools = {"gpu-screen-recorder", "grim", "spectacle"}
    cmds = rewind.screenshot_argvs("portal", "/x.png", tools, portal_restore=False)
    assert cmds == [["gpu-screen-recorder", "-w", "portal", "-restore-portal-session", "no", "-o", "/x.png"]]
    assert rewind.screenshot_argvs("portal", "/x.png", {"grim"}) == []
    argv = rewind.replay_argv("portal", 60, 30, None, 5000, "/o", "/s", portal_restore=False)
    assert argv[argv.index("-restore-portal-session") + 1] == "no"


def test_tracker_keeps_the_picked_window():
    """Le Rewind lit `tracker.window` (la fenêtre), pas `tracker.last` (clé de changement)."""
    seen = []
    t = W.GameWindow(lambda: {42}, "Game", seen.append)
    t.kind = None
    game = W.Win(42, "Game", "steam_app_1", 1280, 720, False, False)
    t.feed([game])
    assert t.window == game and seen == [game] and t.window.app_id == "steam_app_1"
    t.feed([])
    assert t.window is None


def test_tracker_gives_up_when_the_compositor_never_answers():
    """Sans réponse, l'overlay ne doit pas rester caché à attendre la fenêtre du jeu."""
    seen = []
    t = W.GameWindow(lambda: set(), "Game", seen.append)
    t.available = True
    t._poll_failed()
    t._poll_failed()
    assert t.available and seen == []
    t._poll_failed()
    assert not t.available and seen == [None]


def test_tracker_survives_failures_once_the_compositor_answered():
    t = W.GameWindow(lambda: set(), "Game", lambda _w: None)
    t.available, t._answered = True, True
    for _ in range(5):
        t._poll_failed()
    assert t.available


def test_pick_window_never_takes_a_launcher():
    """Steam démarré par le lancement : sa fenêtre est neuve, et peut descendre du processus lancé."""
    steam = W.Win(10, "Steam", "steam", 1920, 1080, False, True, wid=47)
    assert W.pick_window([steam], {10}, "Steam", since=2000.0, started=lambda _p: 2001.0, wid_floor=1) is None
    game = W.Win(20, "Game", "steam_app_1002300", 800, 600, False, False)
    assert W.pick_window([steam, game], {10, 20}, "Game") is game


def test_link_unlocks_to_their_capture():
    unlocks = [{"at": 1000, "title": "Boss"}, {"at": 1000, "title": "Sans faute"},
               {"at": 2000, "title": "Collector"}, {"at": 5000, "title": "Boss"}]
    caps = [{"created": 1006, "label": "Boss, Sans faute", "kind": "screenshot", "path": "a"},
            {"created": 1500, "label": "", "kind": "screenshot", "path": "manual"},
            {"created": 2004, "label": "Collector", "kind": "clip", "path": "c"}]
    linked, others = data.link_unlocks(unlocks, caps)
    assert [(u["title"], u["capture"] and u["capture"]["path"]) for u in linked] == [
        ("Boss", "a"), ("Sans faute", "a"), ("Collector", "c"), ("Boss", None)]   # 2e « Boss » : trop tard
    assert [c["path"] for c in others] == ["manual"]


def test_achievement_games_sorted_by_most_recent_unlock():
    rows = [(1, "Beta"), (2, "Alpha"), (3, "Old"), (4, "New")]
    got = P.filter_sort_game_rows(rows, {}, "recent", latest={3: 100, 4: 200})
    assert [r[1] for r in got] == ["New", "Old", "Alpha", "Beta"]


def test_latest_unlocks_takes_the_newest_across_sources():
    con = P.db()
    gid = con.execute("INSERT INTO games (name, source, ext_id) VALUES ('Latest','custom','custom:latest')").lastrowid
    assert gid not in P.latest_unlocks(con)
    con.execute("INSERT INTO achievements (game_id, ach_id, count, unlocked_at) VALUES (?,?,1,?)", (gid, "a", 100))
    con.execute("INSERT INTO steam_achievements (game_id, ach_id, title, earned_at) VALUES (?,?,?,?)",
                (gid, "b", "B", 300))
    assert P.latest_unlocks(con)[gid] == 300


# ---------- commandes incrustées dans les vidéos ----------
from overlay import inputs


def test_inputs_gamepad_only():
    caps = lambda *bits: " ".join(f"{(sum(1 << b for b in bits) >> (64 * i)) & (2**64 - 1):x}"
                                  for i in range(11, -1, -1))
    assert inputs.is_gamepad(caps(inputs.BTN_SOUTH))
    assert not inputs.is_gamepad(caps(30)) and not inputs.is_gamepad(caps(0x110))   # clavier, souris


def test_inputs_decode():
    assert inputs.decode(1, 0x130, 1) == [("Ⓐ", True)] and inputs.decode(1, 0x130, 2) == []
    assert inputs.decode(1, 30, 1) == []                               # touche de clavier
    assert inputs.decode(3, 16, -1) == [("D-pad ←", True), ("D-pad →", False)]
    assert inputs.decode(3, 2, 200, {2: (0, 255)}) == [("LT", True)]
    assert inputs.decode(3, 0, 100, {0: (-32768, 32767)}) == [("L ←", False), ("L →", False)]


def test_inputs_history_and_segments():
    h = inputs.History(keep=10)
    h.add(100.0, "pad", "LB", True)                 # tenu longtemps, sorti de la fenêtre
    h.add(120.0, "pad", "Ⓐ", True)
    h.add(121.0, "pad", "Ⓐ", True)                  # doublon ignoré
    h.add(122.0, "pad", "Ⓐ", False)
    segs = inputs.segments(h.snapshot(), 119.0, 123.0)
    assert segs == [(0.0, 1.0, ["LB"]), (1.0, 3.0, ["LB", "Ⓐ"]), (3.0, 4.0, ["LB"])]
    h.release_all(123.0)
    assert not h.held
    tap = [(1.0, "pad", "Ⓐ", True), (1.01, "pad", "Ⓐ", False)]
    (t0, t1, held), = inputs.segments(tap, 0.0, 5.0)
    assert held == ["Ⓐ"] and round(t1 - t0, 2) == inputs.MIN_SHOWN
    assert inputs.segments(tap, 2.0, 5.0) == []


def test_inputs_ass():
    ass = inputs.ass_script([(0.0, 61.5, ["Ⓐ", "D-pad ←", "Ⓐ"])], 1920, 1080)
    assert "PlayResY: 1080" in ass and "Dialogue: 0,0:00:00.00,0:01:01.50,Inputs," in ass
    assert r"\hD-pad\h←\h" in ass and ass.count("Ⓐ") == 1


def test_inputs_off_by_default():
    assert config.normalize(None)["widgets"]["rewind"]["show_inputs"] is False
