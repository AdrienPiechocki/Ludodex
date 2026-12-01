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

Unity recreates `Player.log` at each launch (`snapshot: true`): unlocked
achievements stay unlocked, and the two counters ("50 map cells", "10 guild
quests") count within a single session.

A real event logger would need a `.dfmod`, which can only be built with the
Unity editor and the Daggerfall Unity mod builder: not done here.
