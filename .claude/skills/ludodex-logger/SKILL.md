---
name: ludodex-logger
description: Build a logging mod for a game so Ludodex can track its achievements or speedruns. Use when the user wants to make a "logger", "mod de log", or achievements/auto-splitter for a game that has none — picks the engine, scaffolds the mod with `picker.py logger new`, hooks the game events, and tests the result on a real log.
---

# Writing a Ludodex logging mod

A logging mod writes **one line per game event** to a text file. Ludodex reads it with regular expressions
(`achievements/<game>/*.yaml`, `speedrun/<game>/*.yaml`). The mod does not need to know about achievements:
it only reports what the game did.

Read first: `docs/logger-templates/README.md` (line format), `achievements/README.md` (rules), `speedrun/README.md`.

## Workflow

1. **Find the engine and where code can be added.** Look in the game folder: `*_Data/` + `Assembly-CSharp.dll`
   (Unity → BepInEx 5 Mono, or IL2CPP), `project.godot` / `.pck` (Godot), `.jar` (Java), `www/js` or `js/plugins`
   (RPG Maker MV/MZ), `main.lua` / `.love` (LÖVE), `renpy/` (Ren'Py → python), `*.pak` + `<Project>/Binaries/Win64` (Unreal → engine `unreal`, a UE4SS Lua mod; hook paths come from the UE4SS object dump, and read `achievements/pseudoregalia/` and `achievements/votv/` for working examples).
   If none fits, say so and propose a launch wrapper that reads the game's own log instead (see
   `core/logger_templates/python/`); do not guess.
2. **List the events** worth logging, before writing code. Good events are things the game *did*: boss killed,
   item picked, level loaded, save, death, loading start/end. Prefer a stable capital KEY and `name=value` details
   (ids, never translated text). For speedruns add `NEW GAME`, `LOADING START` / `LOADING END`, one line per milestone.
3. **Scaffold:**

   ```sh
   python3 picker.py logger engines
   python3 picker.py logger new <engine> "<Game>" -e "BOSS DEFEATED: name, hp" -e "LEVEL UP: level" --out <folder>
   ```

   This copies the engine template, adds **one function per event** (`boss_defeated(name, hp)`), and writes a draft
   `<game>-achievements.yaml` plus a README.
4. **Hook the events into the game.** This is the part only you can do: find the function/signal/hook where each event
   happens (decompile or read the game's scripts) and call the generated function. Keep every call **non-fatal**: a
   broken logger must never crash the game (the templates already swallow I/O errors; wrap your own code too).
5. **Test on a real log.** Run the game (or the harness the engine allows), then:

   ```sh
   python3 picker.py repo dry-run <folder>/<game>-achievements.yaml --log <ludodex.log>
   python3 picker.py repo scan-log <ludodex.log>      # rules proposed from what the log really contains
   ```

   Fix the YAML until each line unlocks what it should. Replace the `TODO:` descriptions, add `count`, `distinct`,
   `max`, `sum`, `within` where it makes the achievement meaningful (see `achievements/README.md`).
6. **Share it:** put the YAML in `achievements/<game-slug>/` (plus the mod in the same folder with a README, like
   `achievements/mindustry/`), then `python3 tools/build_index.py` and `python3 tools/build_index.py --check`.

## Rules

- **Spoilers.** An achievement may spoil (its name or description reveals story or late-game content), but then it
  **must** carry `hidden: true`. Split names in `speedrun/` files stay neutral (`Boss 2`, `Area 3`).
- **Say what is untested.** A mod or YAML not run in the real game starts with `UNTESTED` in `description`.
  Never claim a hook works because it compiles.
- Append to the log, flush every line, write the timestamp first (`[YYYY-MM-DD HH:MM:SS]`).
- Do not read or send anything outside the game folder; the mod only writes its log.
- Unity IL2CPP, anti-cheat games and online games where mods risk a ban: warn the user and stop, do not proceed
  without their explicit decision.
