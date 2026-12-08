# LudodexLogger for Thief 2: The Metal Age

A Squirrel script for the NewDark engine that writes `LUDODEX …` lines into the game's own
log file, which [Ludodex](https://github.com/AdrienPiechocki/Ludodex) reads to track
achievements. No game file is replaced: a dbmod adds the script to the player.

⚠️ Untested in game yet.

## Requirements

- Thief 2: The Metal Age with NewDark (the GOG and Steam releases ship it; `squirrel.osm` must be next to `Thief2.exe` or in its `OSM` folder)

## Installation

In the folder that contains `Thief2.exe` (e.g. `~/Jeux/Heroic/Thief 2 - The Metal Age/ (GOG via Heroic)`):

1. Copy `ludodex.dml` into `dbmods/` (create the folder if it doesn't exist).
2. Copy `ludodex.nut` into `sq_scripts/` (create it if needed).
3. Start a mission: the engine's log (`Thief2.log`, next to the exe) gets `LUDODEX MISSION START`.
   In Ludodex, *Set up a tracker → Community → Thief 2: The Metal Age → Use*.

Fan missions work too (the script is attached to the player), but the mission achievements
only make sense for the original campaign.

## 1.2.0

- Ghost challenge: `dbmods/ludodex.dml` also gives every AI (archetype `Creature`) a
  `LudodexAI` script that counts alerts. A completed mission is a *ghost* with no kill, knockout,
  gassing, damage dealt or body found and no AI at full alert; *supreme* if no AI was even
  suspicious and Garrett was never hurt. Update **both** files.

## 1.1.0

- Tools: a campaign counter per kind of tool (water/fire/moss/rope/gas/noisemaker/broadhead arrows,
  flash bombs, mines, potions…), raised when a stack in Garrett's inventory goes down — so
  *dropping* an arrow counts as using it.
- Objectives: completed goals are tagged required / optional / bonus.

## Uninstall

Delete the two files. Saves made with the logger keep a few campaign variables (`ldx_*`)
that the game ignores.

## Notes

- The log is rewritten at each launch; the pack uses `snapshot: true` and the script keeps
  campaign totals in campaign quest variables, so counters follow your saves.
- A mission counts as complete when every visible, required objective for the chosen
  difficulty is complete (optional and bonus objectives ignored, "don't" objectives must
  not be broken).
