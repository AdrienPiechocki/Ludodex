# Star Wars: Knights of the Old Republic — LudodexLogger

> ⚠️ **Untested.** Never checked in game: the save reader was only run on hand-made saves,
> and the cinematics part relies on an assumed format of `[Movies Shown]`.

KOTOR writes no log. `ludodex_kotor.py` reads your saves and writes what they contain into
`ludodex-kotor.log`, next to `swkotor.exe`. It only reads the game files.

## Install

1. Copy `ludodex_kotor.py` next to `swkotor.exe` (Steam: *Manage → Browse local files*).
2. Steam → KOTOR → *Properties → Launch options*:

   ```
   python3 ludodex_kotor.py %command%
   ```

   The script starts the game, refreshes the log every 5 seconds while you play and once more
   when the game closes. (Without the launch option, run `python3 ludodex_kotor.py` by hand
   after playing.)
3. In Ludodex: *Set up a tracker → Community → KOTOR → Use* (it picks `ludodex-kotor.log`).

What it writes (union of every save in `saves/`):

```
QUEST tar_duelring = 99            quest journal: plot tag = state (PARTYTABLE.res)
NPC 3 HK-47 = available            companions you can pick
PAZAAK card=4 | count=2            pazaak side cards owned
GOLD 1520                          credits
PC level=12 | xp=… | goodevil=85 | classes=0/3     the player character
GLOBAL Tar_Duel = 5                every global variable (GLOBALVARS.res)
Movie 0=33                         copied from swkotor.ini
```

Achievements: ~85 side quests and their outcomes (bounties, Genoharadan, the Sunry trial,
the Matale/Sandral feud, the companions' stories…), companions, pazaak cards,
credits, level, light/dark side mastery, plus the cinematics.

## Without the script

Point the tracker at `swkotor.ini`: only the cinematics achievements work. KOTOR remembers
which cinematics you have seen (to unlock them in the Movies menu) in `[Movies Shown]`. The pack reads each value as
an 8-bit mask over the rows of `movies.2da`, in table order: row N is bit `N % 8` of
`Movie N/8`. If they do not line up with the Movies menu, the bit layout differs and the
patterns need fixing.
