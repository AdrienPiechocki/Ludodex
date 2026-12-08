# Undertale — Ludodex

⚠️ UNTESTED.

Two sources of achievements:

- **undertale.ini** (no install): what the game remembers across playthroughs (Toriel spared/killed, Papyrus, endings, resets…).
- **ludodex_undertale.py** (save reader): copies undertale.ini and the flags of your `file0` save into
  `~/.config/UNDERTALE/ludodex-undertale.log`: side quests, dates, spared monsters, Dog Shrine, hot dogs, True Lab…

## Installation

1. Put `ludodex_undertale.py` anywhere (e.g. `~/Jeux/ludodex/`). Needs Python 3, nothing else.
2. Steam → Undertale → Properties → Launch options:

       python3 /path/to/ludodex_undertale.py %command%

   The log is refreshed every 5 s while you play and once more when the game closes.
   You can also just run `python3 ludodex_undertale.py` after playing.
   Windows/Proton: `--save-dir <folder containing file0>` if it isn't found.

The log keeps the flags of earlier saves, so starting a new game doesn't lose what you did before.
Flag numbers come from [Flowey's Time Machine](https://github.com/crumblingstatue/FloweysTimeMachine).
