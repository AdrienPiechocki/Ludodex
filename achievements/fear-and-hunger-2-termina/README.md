# LudodexLogger for Fear & Hunger 2: Termina

> ⚠️ **Untested.** These achievements were written from the game database
> (`www/data/*.json`) and the plugin was checked against a simulated engine,
> but no real playthrough has been made with them yet. If one does not unlock,
> look for its line in `ludodex.log` and open an issue.

This is the Termina build of the Fear & Hunger plugin (same file name, same
log format; see `../fear-and-hunger/README.md` for the full tag list). Only
the defaults change:

| Parameter | Termina default |
| --- | --- |
| `bookEventIds` | Termina's books (common events 3, 5, 6, 11, 13, 16, 20-22, …) |
| `variableIds` | `1388,1389,1814,1816`: the ending variables (`ENDING_FREE`, `ENDING_SULFUR`, `ENDING_MACHINE`, `character_count`) |
| `pictureFilter` | `^(ending_\|train_)`: logs `PICTURE SHOWN: name=<picture> map=<id>` for the ending screens |
| `commonEventIds`, `creditsEventIds`, `throneSwitchIds`, `endingTroops`, `endingMaps`, `endingKeyActors` | empty (Fear & Hunger 1 only) |

## Installation

1. Copy `LudodexLogger.js` into `<game folder>/www/js/plugins/`.
2. Open `<game folder>/www/js/plugins.js` and add this line at the end of the
   list, just before the closing `];`:

   ```js
   {"name":"LudodexLogger","status":true,"description":"","parameters":{}},
   ```

3. Launch the game once: `ludodex.log` and `ludodex-dump.txt` appear in the
   `www` folder (next to `index.html`).
4. In Ludodex, attach `fear-and-hunger-2-termina-achievements.yaml` and
   `www/ludodex.log` to the game (Achievements page, or
   `python3 picker.py repo install fear-and-hunger-2-termina --mod`).

A game update may rewrite `plugins.js`: add the line again if the log stops
appearing.

## How the achievements are detected

- **Endings**: the game records them itself in `<Global Meta>` switches
  (`1440` ending A, `1439` B, `1438` C, `1437`/`1436` A/B in Hard mode,
  `1428`-`1435` one per starting character) and shows `ending_text_A/B/C`
  and `ending_<class>` pictures. Meta switches are global and only set the
  first time, so the picture is matched as well.
- **Contestants and bosses**: `BATTLE WON: troop=<id>`, with the troop IDs of
  `Troops.json` (several troops per character when they can be fought in
  different places).
- **Doors** are battles in Termina (troops 241-259): they are excluded from the
  battle counters and get their own achievement.
- **Party**: `PARTY JOIN` on the intro and character-creation maps
  (3, 8, 10, 19, 35, 155) is ignored, so your own character does not count as
  a recruit.
