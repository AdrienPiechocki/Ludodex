# LudodexLogger for Arx Fatalis (Arx Libertatis)

[Ludodex](https://github.com/AdrienPiechocki/Ludodex) tracks Arx Fatalis achievements from
`arx.log`, the log file of **Arx Libertatis**. `ludodex_arx_patch.py` makes the game's own
quest scripts write their progress there. No game file is shipped: the patch reads the scripts
from your copy of the game.

⚠️ Untested in game yet.

## Requirements

- [Arx Libertatis](https://arx-libertatis.org/) (Arch: AUR `arx-libertatis`) using the data of
  your Arx Fatalis copy (GOG/Steam, patch 1.21: `data2.pak` must be there)
- Python 3

## Installation

```sh
python3 ludodex_arx_patch.py "/path/to/Arx Fatalis"     # the folder with data.pak / data2.pak
```

It writes ~175 patched scripts into `~/.local/share/arx/graph/` (use `--user-dir` for another
Arx Libertatis user folder, e.g. a Flatpak one). Arx Libertatis loads them instead of the
packed ones. Then, in Ludodex: *Set up a tracker → Community → Arx Fatalis → Use*.

Run it again after updating the game data. Saves keep working with or without the patch.

## Uninstall

```sh
python3 ludodex_arx_patch.py --remove
```

Only the files it wrote (they start with `// LUDODEX PATCH`) are deleted.

## How it works

Every `QUEST [key]` command (a new entry in the quest book) also sets the global variable
`#ldxq_<key>` to 1 and runs `SHOWGLOBALS`, an Arx Libertatis command that prints every global
variable into `arx.log`. The player script does the same when a game is loaded and every
5 minutes, a few story variables trigger it when they change, and so does the end of the game
(`#ldx_end`). Because the variables live in your saves, each dump restates everything reached so
far.

Since 1.1.0 the patch also watches ~40 side variables (getting drunk, eating garlic, poisoning
the goblin lord's water, helping Kultar, who you killed…), and the player script keeps three
counters of its own: `#ldx_level` (levels gained), `#ldx_runes` (runes learnt) and `#ldx_gold`
(gold carried). Levels and runes are counted from the moment the patch is installed. After
updating the pack, run the script again.
