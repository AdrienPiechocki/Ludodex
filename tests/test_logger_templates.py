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
TEMPLATES = ROOT / "docs" / "logger-templates"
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
