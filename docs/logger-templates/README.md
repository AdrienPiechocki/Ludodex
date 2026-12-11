# Logger templates

Ludodex tracks achievements and speedruns from a **text log written by the game or a mod**. These
templates are the smallest working loggers, one per engine, to copy into a mod and extend. Each one
exposes a single call — *write one line* — and nothing else; you decide which game events to log.

| Engine | Folder | Log goes to |
| --- | --- | --- |
| Godot 4 (autoload) | [`godot/`](../../core/logger_templates/godot/) | `user://ludodex.log` |
| Unity, BepInEx 5 (Mono) | [`unity-bepinex/`](../../core/logger_templates/unity-bepinex/) | `BepInEx/ludodex.log` |
| Java (Minecraft mods, libGDX, …) | [`java/`](../../core/logger_templates/java/) | `ludodex.log` in the game folder |
| Lua (LÖVE, any embedded Lua) | [`lua/`](../../core/logger_templates/lua/) | `ludodex.log` (LÖVE: its save directory) |
| RPG Maker MV / MZ | [`rpgmaker/`](../../core/logger_templates/rpgmaker/) | `ludodex.log` next to `index.html` |
| Unreal Engine, UE4SS Lua mod | [`unreal-ue4ss/`](../../core/logger_templates/unreal-ue4ss/) | `ludodex.log` in `<Project>/Binaries/Win64/` |
| Python (Ren'Py, scripts, launch wrappers) | [`python/`](../../core/logger_templates/python/) | `ludodex.log` |

## The line format

```
[2026-03-04 21:05:09] BOSS DEFEATED | name=Dragon | hp=120
```

- **One event per line, written and flushed at once.** The auto-splitter reads the file about 25 times a
  second; a buffered line arrives late.
- **A timestamp first** (`[YYYY-MM-DD HH:MM:SS]`, or `HH:MM:SS`, or a Unix time). Ludodex finds it by itself
  and needs it for the time rules of the achievements (`within: "5m"`). Without it everything else still works.
- **Then a stable key in capitals** (`BOSS DEFEATED`, `LEVEL UP`, `LOADING START`) and optional `| key=value`
  details. Match on the key; never on text the player can change (language, names).
- **Append, never truncate.** Start with `SESSION START | logger=1.0` so a rewritten log is easy to spot.
- **Log what the game *did*, not what it *has*.** `ITEM PICKED | id=sword` once per pickup beats a dump of the
  inventory; Ludodex counts lines (`count`), distinct values (`distinct`), numbers (`sum`, `max`).
- For a speedrun add `NEW GAME` (start/reset), `LOADING START` / `LOADING END` (load removal) and one line per
  milestone; for in-game time, a line like `IGT=83.52` every second or two.

## Generate a mod instead of copying one

You don't have to copy a template by hand. Give an engine and the events you want, and Ludodex writes the mod with
**one function per event** and a matching achievements file:

- **In the app:** Achievements → ✎ → *New logging mod…*
- **On the command line:** `python3 picker.py logger new lua "My Game" -e "BOSS DEFEATED: name, hp" -e "GAME SAVED"`
  (`logger engines` lists the engines)
- **With an AI assistant:** the project skill [`ludodex-logger`](../../.claude/skills/ludodex-logger/SKILL.md)
  (Claude Code) does the whole job: finds the engine, scaffolds, hooks the events into the game and tests the log.

What stays to do by hand is calling each function where the event happens in the game.

## Using it

1. Copy the template of your engine into the mod and call its log function where events happen.
2. Play a bit, then open the log. Ludodex can read it for you: **Achievements → ✎ → Write a file from a log…**
   (or `python3 picker.py repo scan-log <log>`) proposes rules for the lines that come back, and
   **Test on a log…** (`repo dry-run <yaml> --log <log>`) shows which line unlocks what, without saving anything.
3. Put the result in `achievements/<game>/` or `speedrun/<game>/` (see their READMEs) and open a pull request.

Each template is tested by `tests/test_logger_templates.py`: it compiles or runs where the tool is installed
and checks the line format above.
