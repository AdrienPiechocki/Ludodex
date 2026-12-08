# Daggerfall Unity

> ⚠️ **Untested.** Written from the quest scripts shipped with Daggerfall Unity
> and from the messages in its code, never checked in a real playthrough.

Daggerfall Unity already writes `Parsing quest S0000xxx` to Unity's
`Player.log` whenever a quest starts. The main quest stages are the
`S0000xxx` quests (`S0000977` Curse of Daggerfall, `S0000001` Missing
Prince, …, `S0000016` Journey to Aetherius), so each achievement means "this
part of the main quest has begun".

## Save reader (optional, recommended)

`ludodex_dfu.py` (Python 3, nothing else) merges every save (`Saves/SAVE*/SaveData.txt`) into
`ludodex-dfu.log`, next to `Player.log`: level, skills, attributes, spells, gold, bank, houses,
ship, guild/temple/knightly ranks, reputation, crimes, vampirism/lycanthropy, artifacts.
It also copies the quest and travel lines of `Player.log` and keeps them across launches.

Launch option (Steam / Heroic / Lutris): `python3 /path/to/ludodex_dfu.py %command%` — the log is
refreshed every 5 s while you play and once more when the game closes. Or just run
`python3 ludodex_dfu.py` after playing.

Without it, the pack falls back to `Player.log` and only the quest/travel achievements work:

```
python3 picker.py repo install daggerfall-unity --game "Daggerfall Unity" --log "$HOME/.config/unity3d/Daggerfall Workshop/Daggerfall Unity/Player.log"
```

The same line is written when a quest is merely **offered** (guild boards,
Daedra summonings): the side-quest achievements (Daedric Princes, guild work,
Thieves Guild and Dark Brotherhood tests, cures) therefore mean "was given
this quest", not "completed it".

Unity recreates `Player.log` at each launch (`snapshot: true`): unlocked
achievements stay unlocked, and the counters (map cells, guild offers, quests
given) count within a single session — or across all sessions with the save reader.

A real event logger would need a `.dfmod`, which can only be built with the
Unity editor and the Daggerfall Unity mod builder: not done here; the save reader covers the
character side instead. Faction ids (guilds, temples, knightly orders) come from `FACTION.TXT`.
