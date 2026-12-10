# Twilight Princess (Dusklight) — speedrun logger

Auto-splitter for **Glitchless**. `ludodex_speedrun_dusklight.py` starts Dusklight, reads the
current stage in its memory (read only) and writes it to
`~/.local/share/TwilitRealm/Dusklight/ludodex-speedrun.log`.

> Untested in play. Linux only.

## Install
1. Put `ludodex_speedrun_dusklight.py` anywhere (e.g. `~/Jeux/ludodex/`). Needs Python 3, nothing else.
2. In Ludodex, set the game's launch command to:

       python3 /path/to/ludodex_speedrun_dusklight.py /path/to/Dusklight.AppImage

The last split is taken by hand.
