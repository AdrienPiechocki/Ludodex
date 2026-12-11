#!/usr/bin/env python3
"""logger_scaffold.py — génère le squelette d'un mod de journalisation (logger) pour un jeu.

Entrée : un moteur, le nom du jeu et la liste des ÉVÉNEMENTS à journaliser (« BOSS DEFEATED: name, hp »).
Sortie : un dossier avec le modèle du moteur (`core/logger_templates/`) auquel on a ajouté UNE fonction par
événement (`boss_defeated(name, hp)`), un fichier de succès YAML assorti (une règle par événement, à
compléter) et un README d'installation. Il reste à appeler ces fonctions aux bons endroits du jeu : c'est la
partie propre à chaque jeu, que fait l'auteur du mod (ou le Skill « ludodex-logger »).

Aucune dépendance à GTK : l'interface, le CLI et les tests s'en servent.
"""
import pathlib
import re

from i18n import tr

from . import rules

TEMPLATES = pathlib.Path(__file__).resolve().parent / "logger_templates"
MARKER = "LUDODEX-EVENTS"

# moteur → (nom affiché, dossier du modèle, fichiers copiés, chemin de log probable dans le YAML)
ENGINES = {
    "godot": ("Godot 4", "godot", ["ludodex_logger.gd"], "~/.local/share/godot/app_userdata/<project>/ludodex.log"),
    "unity": ("Unity (BepInEx 5)", "unity-bepinex", ["Plugin.cs", "LudodexLogger.csproj"],
              "{game}/BepInEx/ludodex.log"),
    "java": ("Java", "java", ["LudodexLog.java"], "{game}/ludodex.log"),
    "lua": ("Lua / LÖVE", "lua", ["ludodex.lua"], "{game}/ludodex.log"),
    "rpgmaker": ("RPG Maker MV/MZ", "rpgmaker", ["LudodexLogger.js"], "{game}/ludodex.log"),
    "unreal": ("Unreal Engine (UE4SS, Lua)", "unreal-ue4ss", ["Scripts/main.lua", "enabled.txt"],
               "{game}/*/Binaries/Win64/ludodex.log"),
    "python": ("Python / Ren'Py", "python", ["ludodex_log.py"], "{game}/ludodex.log"),
}


class ScaffoldError(ValueError):
    pass


# ---------- événements ----------
def parse_event(text):
    """« BOSS DEFEATED: name, hp » → {"key": "BOSS DEFEATED", "details": ["name", "hp"]}."""
    key, _, rest = text.partition(":")
    key = re.sub(r"\s+", " ", key.strip()).upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9 ]*", key):
        raise ScaffoldError(tr("Event name “{key}”: use capital letters, digits and spaces", key=key or text))
    details = [d.strip() for d in rest.split(",") if d.strip()]
    for d in details:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", d):
            raise ScaffoldError(tr("Detail name “{d}” of {key}: letters, digits and _ only", d=d, key=key))
    if len(set(details)) != len(details):
        raise ScaffoldError(tr("{key}: a detail is listed twice", key=key))
    return {"key": key, "details": details}


def parse_events(lines):
    """Liste de textes (ou un seul texte, un événement par ligne) → événements, sans doublon."""
    if isinstance(lines, str):
        lines = lines.splitlines()
    out, seen = [], set()
    for line in lines:
        if not line.strip() or line.strip().startswith("#"):
            continue
        ev = parse_event(line)
        if ev["key"] in seen:
            raise ScaffoldError(tr("Event “{key}” is listed twice", key=ev["key"]))
        seen.add(ev["key"])
        out.append(ev)
    if not out:
        raise ScaffoldError(tr("List at least one event, e.g. BOSS DEFEATED: name"))
    return out


def _words(key):
    return [w.lower() for w in key.split()]


def snake(key):
    return "_".join(_words(key))


def camel(key):
    w = _words(key)
    return w[0] + "".join(x.capitalize() for x in w[1:])


def pascal(key):
    return "".join(x.capitalize() for x in _words(key))


# ---------- une fonction par événement, par langage ----------
def _helpers(engine, events):
    out = []
    for ev in events:
        k, d = ev["key"], ev["details"]
        if engine == "python":
            args = ", ".join(d)
            kw = ", ".join(f"{x}={x}" for x in d)
            out.append(f'def {snake(k)}({args}):\n    event("{k}"{", " + kw if kw else ""})\n')
        elif engine == "godot":
            args = ", ".join(f"{x}" for x in d)
            dic = ", ".join(f'"{x}": {x}' for x in d)
            out.append(f'func {snake(k)}({args}) -> void:\n\tevent("{k}"{", {" + dic + "}" if dic else ""})\n')
        elif engine == "lua":
            args = ", ".join(d)
            vals = "".join(f', "{x}=" .. tostring({x})' for x in d)
            out.append(f'function M.{snake(k)}({args})\n  M.event("{k}"{vals})\nend\n')
        elif engine == "unreal":
            args = ", ".join(d)
            vals = "".join(f', "{x}=" .. tostring({x})' for x in d)
            out.append(f'function Ludodex.{snake(k)}({args})\n  Ludodex.event("{k}"{vals})\nend\n')
        elif engine == "rpgmaker":
            args = ", ".join(d)
            vals = "".join(f', `{x}=${{{x}}}`' for x in d)
            out.append(f'  window.LudodexLog.{camel(k)} = ({args}) => event("{k}"{vals});\n')
        elif engine == "java":
            args = ", ".join(f"Object {x}" for x in d)
            vals = "".join(f', "{x}=" + {x}' for x in d)
            out.append(f'    public static void {camel(k)}({args}) {{ LudodexLog.event("{k}"{vals}); }}\n')
        elif engine == "unity":
            args = ", ".join(f"object {x}" for x in d)
            vals = "".join(f', "{x}=" + {x}' for x in d)
            out.append(f'        public static void {pascal(k)}({args}) => Plugin.Log("{k}"{vals});\n')
    return out


def _java_events(events):
    return ("// Generated by Ludodex: one method per event. Call LudodexEvents.bossDefeated(...) from the game.\n"
            "public final class LudodexEvents {\n    private LudodexEvents() {}\n\n"
            + "\n".join(_helpers("java", events)) + "}\n")


def _unity_events(events):
    return ("// Generated by Ludodex: one method per event. Call Events.BossDefeated(...) from a patch or a hook.\n"
            "namespace LudodexLogger\n{\n    public static class Events\n    {\n"
            + "\n".join(_helpers("unity", events)) + "    }\n}\n")


# ---------- YAML de succès assorti ----------
def achievements_yaml(game, engine, events):
    """Fichier de succès de départ : une règle `match` par événement, à compléter (noms, descriptions, seuils)."""
    log = ENGINES[engine][3]
    lines = [f"game:", f"  name: {_q(game)}", '  version: "0.1"',
             f'  description: "UNTESTED. Draft generated by Ludodex: fill in the names, descriptions and thresholds."',
             "  log_paths:", f"    - {_q(log)}", "",
             "# One draft rule per event of the logger. A rule counts lines: add `count: N` for \"N times\",",
             "# a `distinct:` / `max:` / `sum:` rule for values, `within:` for a time limit (see achievements/README.md).",
             "", "achievements:"]
    for ev in events:
        k = ev["key"]
        detail = f" (details: {', '.join(ev['details'])})" if ev["details"] else ""
        lines += [f"  - name: {_q(k.title())}", f"    description: {_q('TODO: ' + k.lower() + detail)}",
                  f"    match: {_q(k + (r' \|' if ev['details'] else r'(?!\w)'))}"]
    return "\n".join(lines) + "\n"


def _q(text):
    """Chaîne YAML entre apostrophes."""
    return "'" + str(text).replace("'", "''") + "'"


# ---------- génération ----------
def render(engine, game, events):
    """{nom de fichier: contenu} du squelette ; ScaffoldError si le moteur est inconnu."""
    if engine not in ENGINES:
        raise ScaffoldError(tr("Unknown engine “{engine}”: {known}", engine=engine, known=", ".join(ENGINES)))
    folder, names = ENGINES[engine][1], ENGINES[engine][2]
    files = {}
    for name in names:
        text = (TEMPLATES / folder / name).read_text(encoding="utf-8")
        if MARKER in text:
            block = "\n".join(_helpers(engine, events))
            text = re.sub(rf"^.*{MARKER}.*$", lambda _m: block.rstrip("\n"), text, count=1, flags=re.M)
        files[name] = text
    if engine == "java":
        files["LudodexEvents.java"] = _java_events(events)
    elif engine == "unity":
        files["Events.cs"] = _unity_events(events)
    slug = rules.slug(game)
    files[f"{slug}-achievements.yaml"] = achievements_yaml(game, engine, events)
    files["README.md"] = readme(engine, game, events)
    return files


def readme(engine, game, events):
    name = ENGINES[engine][0]
    calls = {"python": "ludodex_log.{s}(...)", "godot": "LudodexLog.{s}(...)", "lua": "ludodex.{s}(...)",
             "rpgmaker": "LudodexLog.{c}(...)", "unreal": "Ludodex.{s}(...)", "java": "LudodexEvents.{c}(...)", "unity": "Events.{p}(...)"}[engine]
    rows = "\n".join("- `" + calls.format(s=snake(e["key"]), c=camel(e["key"]), p=pascal(e["key"]))
                     + f"` → `{e['key']}" + "".join(f" | {d}=…" for d in e["details"]) + "`" for e in events)
    install = {
        "unreal": ("Install UE4SS for the game, copy this folder to `<game>/<Project>/Binaries/Win64/ue4ss/Mods/LudodexLogger/` "
                   "(`Scripts/main.lua` and `enabled.txt`), and play until the events fire. Under Proton add the launch option "
                   "`WINEDLLOVERRIDES=\"dwmapi=n,b\"`. Hook paths come from the UE4SS object dump."),
    }.get(engine, f"Install the mod the way {name} mods are installed, and play until the events fire.")
    return f"""# Ludodex logger for {game} ({name})

Generated by Ludodex. The files in this folder write one line per event to a text log that Ludodex reads.

## Events

{rows}

Each call appends `[YYYY-MM-DD HH:MM:SS] KEY | detail=value` to `ludodex.log`.

## Left to do

1. **Call each function where the event happens in the game** (that part is specific to the game).
2. {install}
3. In Ludodex: *Achievements → ✎ → Edit the achievements file…*, then **Test on a log…** with the log the game wrote.
4. Complete `*-achievements.yaml` (names, descriptions, `count`, `within`…) and share it in `achievements/`.

See `docs/logger-templates/README.md` for the line format and `achievements/README.md` for the rules.
"""


def generate(engine, game, events, dest, force=False):
    """Écrit le squelette dans `dest` (créé au besoin). Refuse d'écraser sans `force`. Renvoie les chemins écrits."""
    if isinstance(events, (str, list)) and not (events and isinstance(events[0], dict)):
        events = parse_events(events)
    if not game.strip():
        raise ScaffoldError(tr("The game needs a name"))
    files = render(engine, game.strip(), events)
    dest = pathlib.Path(dest).expanduser()
    clash = [n for n in files if (dest / n).exists()]
    if clash and not force:
        raise ScaffoldError(tr("Already there: {names} (nothing written)", names=", ".join(clash)))
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in files.items():
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        (dest / name).write_text(text, encoding="utf-8")
        out.append(dest / name)
    return out
