# LudodexLogger for System Shock 2

A Squirrel script for the NewDark engine that writes `LUDODEX …` lines into the game's own
log file, which [Ludodex](https://github.com/AdrienPiechocki/Ludodex) reads to track
achievements. No game file is replaced: a dbmod adds the script to the player and to every monster.

⚠️ Untested in game yet.

## Requirements

- System Shock 2 with NewDark 2.4x (the GOG and Steam releases ship it; `squirrel.osm` must be
  next to `SS2.exe` or in its `OSM` folder).

## Installation

In the folder that contains `SS2.exe` (e.g. `~/Jeux/Heroic/System Shock 2/`):

1. Copy `ludodex.dml` into `dbmods/` (create the folder if it doesn't exist).
2. Copy `ludodex.nut` into `sq_scripts/` (next to the `allobjs.nut` of the community fixes).
3. Start or load a game: the engine's log (`SS2.log`, next to the exe) gets `LUDODEX MAP START`.
   In Ludodex, *Set up a tracker → Community → System Shock 2 → Use*.

## What is tracked

- Decks reached (map names: medsci1, eng1, hydro1, ops1, rec1, command1, rick1, many, shodan).
- Kills, per gamesys group (Hybrids, Annelids, Robots, Cyborgs, Monkeys) — campaign totals.
- Character: stats, weapon and tech skills, max psi points, O/S upgrades, nanites carried.
- Audio logs and e-mails collected (bits of the player's `Logs1`…`Logs9` properties).
- Deaths.

## Uninstall

Delete the two files. Saves made with the logger keep a few campaign variables (`ldx_*`)
that the game ignores.

## Notes

- The log is rewritten at each launch; the pack uses `snapshot: true`. STATE lines reflect the
  current save, kill totals follow your saves.
- The dbmod targets the archetypes `player` and `Monsters`; if `LUDODEX STATE` never shows up
  in the log, the player archetype name is the first thing to check.
