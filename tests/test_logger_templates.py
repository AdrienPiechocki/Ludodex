"""Les modèles de logger (docs/logger-templates) écrivent des lignes que le moteur de règles lit.

Chaque modèle est exécuté ou compilé quand l'outil existe sur la machine (sinon son test est ignoré) ; les lignes
produites doivent avoir l'horodatage attendu et se rejouer sur des règles `within`."""
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

from core import authoring, rules

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "core" / "logger_templates"
LINE = re.compile(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] [A-Z][A-Z ]+( \| \w+=[^|]+)*$")

YAML = """
achievements:
  - {id: boss, name: Boss, match: 'BOSS DEFEATED \\| name=Dragon'}
  - {id: quick, name: Quick, match: 'SESSION START', count: 1, within: 1m}
"""


def _check(lines):
    assert lines and lines[0].endswith("| logger=1.0") or "logger=1.0" in lines[0]
    for line in lines:
        assert LINE.match(line), line
    clock = rules.LineClock()
    assert all(clock.parse(line) is not None for line in lines)         # l'heure est lue partout
    rep = authoring.dry_run_achievements(YAML, lines)
    assert rep["ok"] and {r["id"]: r["unlocked"] for r in rep["results"]} == {"boss": True, "quick": True}


def test_python_template(tmp_path):
    code = ("import sys; sys.path.insert(0, %r); import ludodex_log as L; L.event('BOSS DEFEATED', name='Dragon')"
            % str(TEMPLATES / "python"))
    subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, check=True,
                   env={"LUDODEX_LOG": str(tmp_path / "ludodex.log"), "PATH": ""})
    _check((tmp_path / "ludodex.log").read_text().splitlines())


@pytest.mark.skipif(not (shutil.which("lua") or shutil.which("luajit")), reason="lua absent")
def test_lua_template(tmp_path):
    lua = shutil.which("lua") or shutil.which("luajit")
    (tmp_path / "t.lua").write_text(
        f'package.path = "{TEMPLATES / "lua"}/?.lua;" .. package.path\n'
        'local l = require("ludodex"); l.event("BOSS DEFEATED", "name=Dragon")\n')
    subprocess.run([lua, "t.lua"], cwd=tmp_path, check=True)
    _check((tmp_path / "ludodex.log").read_text().splitlines())


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="JDK absent")
def test_java_template(tmp_path):
    (tmp_path / "Main.java").write_text('public class Main { public static void main(String[] a) '
                                        '{ LudodexLog.event("BOSS DEFEATED", "name=Dragon"); } }')
    subprocess.run(["javac", "-d", str(tmp_path), str(TEMPLATES / "java" / "LudodexLog.java"),
                    str(tmp_path / "Main.java")], check=True)
    subprocess.run(["java", "-cp", str(tmp_path), "Main"], cwd=tmp_path, check=True)
    _check((tmp_path / "ludodex.log").read_text().splitlines())


@pytest.mark.skipif(not shutil.which("node"), reason="node absent")
def test_rpgmaker_template_parses_and_logs(tmp_path):
    js = TEMPLATES / "rpgmaker" / "LudodexLogger.js"
    harness = tmp_path / "h.js"
    harness.write_text(f"""
const path = require('path'); global.window = global;
global.PluginManager = {{ parameters: () => ({{ logFile: {str(tmp_path / 'ludodex.log')!r}, switchIds: '', variableIds: '3' }}) }};
global.$dataSystem = {{ switches: [0, 'Boss'], variables: [0, 'a', 'b', 'Gold'] }};
let sw = {{}}; global.Game_Switches = function () {{}}; Game_Switches.prototype.value = function (i) {{ return !!sw[i]; }};
Game_Switches.prototype.setValue = function (i, v) {{ sw[i] = v; }};
let vr = {{}}; global.Game_Variables = function () {{}}; Game_Variables.prototype.value = function (i) {{ return vr[i] || 0; }};
Game_Variables.prototype.setValue = function (i, v) {{ vr[i] = v; }};
global.DataManager = {{ setupNewGame() {{}} }};
require({str(js)!r});
new Game_Switches().setValue(1, true); new Game_Variables().setValue(3, 50); DataManager.setupNewGame();
""")
    subprocess.run(["node", str(harness)], cwd=tmp_path, check=True)
    lines = (tmp_path / "ludodex.log").read_text().splitlines()
    assert "SWITCH | id=1 | name=Boss | value=ON" in lines[1] and "VARIABLE | id=3 | name=Gold | value=50" in lines[2]
    assert lines[3].endswith("] NEW GAME")
    for line in lines:
        assert re.match(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] ", line)


@pytest.mark.skipif(not shutil.which("godot"), reason="godot absent")
def test_godot_template_parses(tmp_path):
    out = subprocess.run(["godot", "--headless", "--check-only", "--script", str(TEMPLATES / "godot" / "ludodex_logger.gd")],
                         cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr


def test_unity_template_is_present_and_consistent():
    src = (TEMPLATES / "unity-bepinex" / "Plugin.cs").read_text()
    assert 'yyyy-MM-dd HH:mm:ss' in src and "File.AppendAllText" in src and "SESSION START" in src
    assert (TEMPLATES / "unity-bepinex" / "LudodexLogger.csproj").is_file()


# ---------- générateur de squelette (core/logger_scaffold.py) ----------
from core import logger_scaffold as S

EVENTS = "BOSS DEFEATED: name, hp\nLEVEL UP: level\nGAME SAVED"


def _gen(engine, tmp_path):
    S.generate(engine, "My Game", EVENTS, tmp_path / engine)
    return tmp_path / engine


def test_event_parsing_and_errors():
    assert S.parse_events(EVENTS)[0] == {"key": "BOSS DEFEATED", "details": ["name", "hp"]}
    assert S.parse_events(["boss defeated : name"])[0]["key"] == "BOSS DEFEATED"
    for bad in ("", "# rien", "BOSS: 1x", "BOSS-1: a", "A: x, x", "A\nA"):
        with pytest.raises(S.ScaffoldError):
            S.parse_events(bad)
    with pytest.raises(S.ScaffoldError):
        S.render("cobol", "G", S.parse_events("A"))


def test_generate_refuses_to_overwrite(tmp_path):
    _gen("python", tmp_path)
    with pytest.raises(S.ScaffoldError):
        _gen("python", tmp_path)
    S.generate("python", "My Game", EVENTS, tmp_path / "python", force=True)


@pytest.mark.parametrize("engine", sorted(S.ENGINES))
def test_every_engine_gets_one_function_per_event(engine, tmp_path):
    d = _gen(engine, tmp_path)
    text = "".join(p.read_text() for p in d.rglob("*") if p.is_file() and p.suffix not in (".yaml", ".md"))
    for key in ("BOSS DEFEATED", "LEVEL UP", "GAME SAVED"):
        assert f'"{key}"' in text, (engine, key)
    assert S.MARKER not in text


def test_generated_yaml_is_valid_and_matches_the_logger_lines(tmp_path):
    d = _gen("python", tmp_path)
    text = (d / "my-game-achievements.yaml").read_text()
    lines = ["[2026-03-04 21:05:09] BOSS DEFEATED | name=Dragon | hp=3", "[2026-03-04 21:05:10] LEVEL UP | level=2",
             "[2026-03-04 21:05:11] GAME SAVED"]
    rep = authoring.dry_run_achievements(text, lines)
    assert rep["ok"] and all(r["unlocked"] for r in rep["results"]) and len(rep["results"]) == 3


def test_generated_python_logger_runs(tmp_path):
    d = _gen("python", tmp_path)
    code = ("import sys; sys.path.insert(0, %r); import ludodex_log as L; L.boss_defeated('Dragon', 3); "
            "L.level_up(2); L.game_saved()" % str(d))
    subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, check=True,
                   env={"LUDODEX_LOG": str(tmp_path / "ludodex.log"), "PATH": ""})
    lines = (tmp_path / "ludodex.log").read_text().splitlines()
    assert all(LINE.match(l) for l in lines) and "BOSS DEFEATED | name=Dragon | hp=3" in lines[1]
    rep = authoring.dry_run_achievements((d / "my-game-achievements.yaml").read_text(), lines)
    assert all(r["unlocked"] for r in rep["results"])


@pytest.mark.skipif(not (shutil.which("lua") or shutil.which("luajit")), reason="lua absent")
def test_generated_lua_logger_runs(tmp_path):
    d = _gen("lua", tmp_path)
    lua = shutil.which("lua") or shutil.which("luajit")
    (tmp_path / "t.lua").write_text(f'package.path = "{d}/?.lua;" .. package.path\n'
                                    'local l = require("ludodex"); l.boss_defeated("Dragon", 3); l.game_saved()\n')
    subprocess.run([lua, "t.lua"], cwd=tmp_path, check=True)
    assert "BOSS DEFEATED | name=Dragon | hp=3" in (tmp_path / "ludodex.log").read_text()


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="JDK absent")
def test_generated_java_logger_compiles_and_runs(tmp_path):
    d = _gen("java", tmp_path)
    (tmp_path / "Main.java").write_text('public class Main { public static void main(String[] a) '
                                        '{ LudodexEvents.bossDefeated("Dragon", 3); LudodexEvents.gameSaved(); } }')
    subprocess.run(["javac", "-d", str(tmp_path), str(d / "LudodexLog.java"), str(d / "LudodexEvents.java"),
                    str(tmp_path / "Main.java")], check=True)
    subprocess.run(["java", "-cp", str(tmp_path), "Main"], cwd=tmp_path, check=True)
    assert "BOSS DEFEATED | name=Dragon | hp=3" in (tmp_path / "ludodex.log").read_text()


@pytest.mark.skipif(not shutil.which("node"), reason="node absent")
def test_generated_rpgmaker_logger_parses(tmp_path):
    d = _gen("rpgmaker", tmp_path)
    r = subprocess.run(["node", "--check", str(d / "LudodexLogger.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not shutil.which("godot"), reason="godot absent")
def test_generated_godot_logger_parses(tmp_path):
    d = _gen("godot", tmp_path)
    out = subprocess.run(["godot", "--headless", "--check-only", "--script", str(d / "ludodex_logger.gd")],
                         capture_output=True, text=True, cwd=tmp_path, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr


# ---------- Unreal Engine (UE4SS, Lua) ----------
@pytest.mark.skipif(not (shutil.which("lua") or shutil.which("luajit")), reason="lua absent")
def test_generated_unreal_logger_runs_outside_and_inside_ue4ss(tmp_path):
    d = _gen("unreal", tmp_path)
    assert (d / "Scripts" / "main.lua").is_file() and (d / "enabled.txt").is_file()
    lua = shutil.which("lua") or shutil.which("luajit")
    main = d / "Scripts" / "main.lua"
    # on se fait passer pour UE4SS (RegisterHook / LoopAsync simulés) et on ajoute un bloc d'essai au chunk
    code = main.read_text() + '''
Ludodex.boss_defeated("Dra|gon\\n", 3)
Ludodex.level_up(2)
Ludodex.hook("/Game/BP_Ok.BP_Ok_C:Die", function() Ludodex.game_saved() end)
Ludodex.hook("/Game/Bad", function() end)
Hooks["/Game/BP_Ok.BP_Ok_C:Die"]()
'''
    (tmp_path / "t2.lua").write_text("Hooks = {}\nfunction RegisterHook(p, cb) if p:find('Bad') then error('x') end Hooks[p] = cb end\n"
                                     "function LoopAsync(ms, fn) fn() end\n" + code)
    subprocess.run([lua, "t2.lua"], cwd=tmp_path, check=True)
    lines = (tmp_path / "ludodex.log").read_text().splitlines()
    assert all(LINE.match(l) or l.startswith("[") for l in lines)
    assert any("BOSS DEFEATED | name=Dra gon  | hp=3" in l for l in lines)       # | et retour ligne neutralisés
    assert any("HOOK KO | /Game/Bad" in l for l in lines)                       # un hook raté est consigné, pas levé
    assert sum("GAME SAVED" in l for l in lines) == 1                             # le hook valide a bien appelé la fonction
    rep = authoring.dry_run_achievements((d / "my-game-achievements.yaml").read_text(), lines)
    assert rep["ok"] and all(r["unlocked"] for r in rep["results"])
