# Daggerfall Unity — no mod required

> ⚠️ **Untested.** Written from the quest scripts shipped with Daggerfall Unity
> and from the messages in its code, never checked in a real playthrough.

Daggerfall Unity already writes `Parsing quest S0000xxx` to Unity's
`Player.log` whenever a quest starts. The main quest stages are the
`S0000xxx` quests (`S0000977` Curse of Daggerfall, `S0000001` Missing
Prince, …, `S0000016` Journey to Aetherius), so each achievement means "this
part of the main quest has begun".

```
python3 picker.py repo install daggerfall-unity --game "Daggerfall Unity" --log "$HOME/.config/unity3d/Daggerfall Workshop/Daggerfall Unity/Player.log"
```

The same line is written when a quest is merely **offered** (guild boards,
Daedra summonings): the side-quest achievements (Daedric Princes, guild work,
Thieves Guild and Dark Brotherhood tests, cures) therefore mean "was given
this quest", not "completed it".

Unity recreates `Player.log` at each launch (`snapshot: true`): unlocked
achievements stay unlocked, and the counters (map cells, guild offers, quests
given) count within a single session.

A real event logger would need a `.dfmod`, which can only be built with the
Unity editor and the Daggerfall Unity mod builder: not done here.
