# Ludodex — instructions for AI agents

Ludodex is a GTK4/libadwaita game library manager (Python). `core/` has no GTK; `ui/` and `overlay/` do.
Tests: `python3 -m pytest -q` (4 known failures predate recent work: `test_community` ×2, `test_hltb`, `test_launch_failure`).
Community files: after editing `achievements/` or `speedrun/`, run `python3 tools/build_index.py` then `--check`.
User-visible strings go through `tr("English text")`, with the French in `lang/fr.json`.

## Writing a logging mod for a game

When asked to make a "logger", "mod de log", or achievements / auto-splitter for a game, follow
[`.claude/skills/ludodex-logger/SKILL.md`](.claude/skills/ludodex-logger/SKILL.md) (read it first, in full). In short:

1. Find the game's engine; list the events to log (what the game *did*, stable CAPITAL keys, `name=value` details).
2. Scaffold: `python3 picker.py logger engines`, then
   `python3 picker.py logger new <engine> "<Game>" -e "BOSS DEFEATED: name, hp" --out <folder>`
   (engines: godot, unity, unreal, java, lua, rpgmaker, python).
3. Hook each generated function where the event happens in the game; a broken logger must never crash the game.
4. Test on a real log: `python3 picker.py repo dry-run <yaml> --log <log>` and `repo scan-log <log>`.

Line format and templates: [`docs/logger-templates/README.md`](docs/logger-templates/README.md). Rules reference:
[`achievements/README.md`](achievements/README.md), [`speedrun/README.md`](speedrun/README.md).

Rules: an achievement that spoils the game (name or description) must have `hidden: true`; speedrun split names stay
neutral (`Boss 2`); mark anything not run in the real game as `UNTESTED`; warn and stop for anti-cheat or online games where mods risk a ban.
