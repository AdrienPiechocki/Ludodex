# Undertale — speedrun logger

Auto-splitter for **Neutral**. Undertale writes no log, so `ludodex_speedrun_undertale.py` starts
the game, reads the number of the current room in its memory (read only) and writes it to
`~/.config/UNDERTALE/ludodex-speedrun.log`.

> Untested in play. Linux native (Steam) build only.

## Install
1. Put `ludodex_speedrun_undertale.py` anywhere (e.g. `~/Jeux/ludodex/`). Needs Python 3, nothing else.
2. Steam → Undertale → Properties → Launch options:

       python3 /path/to/ludodex_speedrun_undertale.py %command%

With the achievements save reader too:
`python3 /path/to/ludodex_speedrun_undertale.py python3 /path/to/ludodex_undertale.py %command%`

The last split is taken by hand.
