# Community achievements

One folder per game: `achievements/<id>/` holds the YAML file, the logger mod that produces the
log (if the game needs one) and an optional `README.md`. `index.json` is **generated** — never
edit it by hand:

```sh
python3 tools/build_index.py          # validate every YAML and rewrite index.json
python3 tools/build_index.py --check  # what CI runs
python3 picker.py repo validate achievements/<id>/<id>-achievements.yaml   # one file, with warnings
```

Players use them with `python3 picker.py repo list | info <id> | install <id> [--mod] [--game <name> --log <file>] | update`,
or from the achievements page (*Set up a tracker → Community*). Files are checked against their
SHA-256 and parsed before being installed. `LUDODEX_REPO` points the app at another repository
(an `https://…/achievements/` URL or a local folder), e.g. a fork or a friend's collection.

## Adding a game

1. Create `achievements/<id>/<id>-achievements.yaml` (lowercase id, no spaces).
2. Start the file with the optional `game:` block, then the `achievements:` list.
3. Put the logger mod next to it; every file except `README.md` is listed as a downloadable extra.
4. Run `python3 tools/build_index.py`, commit the YAML **and** the regenerated `index.json`.

```yaml
game:
  name: "Voices of the Void"
  aliases: ["VotV"]          # matched against library names
  steam_appid: 1234          # optional; exact match for Steam games
  version: "1.0"
  language: en
  author: you
  mod: "LudodexLogger-VotV.zip"
  log: "where the log file lives"      # shown to the player
  log_paths:                          # picked automatically by « Use »
    - "{prefix}/drive_c/users/*/AppData/Local/VotV/ludodex.log"

achievements:
  - name: First contact
    description: Receive the first signal.
    match: 'SIGNAL RECEIVED'
```

### Finding the log (`log_paths`)

`log_paths` lists where the file usually is, most likely first. When the player clicks **Use**
(or runs `repo install --game …` without `--log`), Ludodex takes the first candidate that exists
for that game; if none exists yet (mod never run), the first exact path is prefilled anyway.
Tokens: `~` (home), `{game}` (the game's install folder, from Steam, Heroic, Lutris or itch),
`{prefix}` (its Wine prefix: Proton, Heroic, `~/.wine`). `*` and `**` are allowed; among several
matches the most recently modified file wins. Quote every entry (`{` starts a YAML mapping).

### State files (`snapshot: true`)

Some games never write an event log but keep a **state file** they rewrite whole: a preferences
file, an `.ini`, a Unity `Player.log` recreated at each launch. Add `snapshot: true` to the
`game:` block and Ludodex re-reads the file from the start at every scan instead of following
what was appended. Unlocked achievements stay unlocked; the progress of locked ones is recomputed
from the file each time, so counters mean "currently in the file" (or "in one session" for a log
recreated at launch). Resetting such a pack only lasts until the next scan, which reads the
file again. Examples: `wesnoth`, `kotor`, `daggerfall-unity`.

### Untested packs

A pack written from the game data but never played with says so in its `description`
(`UNTESTED: …`) and at the top of its YAML. Remove the mention once someone has checked it in game.

## Rules

Each achievement has **one** main rule, plus optional modifiers. Patterns are Python regular
expressions searched line by line (a trailing space in a pattern is significant).

| Rule | Unlocks when… |
|---|---|
| `match: <regex>` | a line matches (with `count: N`: N lines match) |
| `any: [<regex>, …]` | a line matches at least one pattern (`count: N`: N such lines) |
| `all: [<regex>, …]` | every pattern has appeared somewhere in the log |
| `sequence: [<regex>, …]` | the patterns appear **in order** (a step only counts after the previous one) |
| `distinct: <regex>` + `count: N` | N **different** values were captured by the group (named group `v`, else group 1) |
| `sum: <regex>` + `count: N` | the numbers captured by the group add up to ≥ N (`1 234`, `1,234`, `1.234,5` are understood) |
| `max: <regex>` + `count: N` | a captured number reached ≥ N |
| `all_of: [<id>, …]` | all the listed achievements are unlocked (meta-achievement) |
| `any_of: [<id>, …]` + `count: N` | at least N (default 1) of the listed achievements are unlocked |

Modifiers (all rules on log lines): `exclude: <regex>|[…]` ignores matching lines,
`reset_on: <regex>|[…]` resets the progress ("without dying", "in a row"),
`requires: [<id>, …]` only counts once those achievements are unlocked, `case_insensitive: true`,
and `hidden: true` for secret achievements. An `id:` is optional (default: slug of the name) but
is required to be referenced by `requires` / `all_of` / `any_of` when the slug would be awkward.

```yaml
  - name: Explorer
    description: Visit 10 different towns.
    distinct: 'Entered town (?P<v>\w+)'
    count: 10
  - name: Millionaire
    description: Earn 1,000,000 gold in total.
    sum: 'Gold earned: ([\d ,.]+)'
    count: 1000000
  - name: Pacifist run, chapter 1
    description: Beat the first boss without dying.
    sequence: ['CHAPTER 1 START', 'BOSS 1 DEFEATED']
    reset_on: 'PLAYER DIED'
  - name: Completionist
    description: Unlock all three of the above.
    all_of: [explorer, millionaire, pacifist-run-chapter-1]
```

### Time rules (`within`)

`within: <duration>` (seconds, or `"90s"`, `"5m"`, `"1h30m"`, `"1:30"`) bounds a rule in time:

| Rule | With `within` |
|---|---|
| `match` / `any` + `count: N` | N lines **inside any window** of that length ("kill 5 enemies in 30 seconds") |
| `distinct` + `count: N` | N different values **inside the window** |
| `sequence` | from the first step to the last, at most that long; too slow and it starts over |

`sum`, `max`, `all` and the meta-achievements don't take `within`. The rule reads the **time of each
log line**: found automatically at the start of the line (`[2026-03-04 21:05:09]`, `21:05:09`, a Unix time).
For another format, say where it is in the `game:` block:

```yaml
game:
  name: My Game
  timestamp: '^t=(\d+\.\d+)'       # the first group is the time (a plain number = seconds)
  timestamp_format: '%d/%m/%Y %H:%M:%S'   # optional strptime format for the captured text
achievements:
  - name: Rampage
    description: Defeat 5 enemies in 30 seconds.
    match: 'Enemy defeated'
    count: 5
    within: 30s
```

A line **without a time never counts** for a `within` rule (better a rule that does nothing than one that
unlocks by mistake): if it stays locked, **Test on a log…** tells you why.

## Writing and testing a file

- **In the app:** Achievements → ✎ → *Edit the achievements file…* checks the YAML as you type, can
  **replay it on a recorded log** (*Test on a log…*: which line unlocks what, nothing is saved) and
  **draft rules from a log** (*Draft from a log…*, or *Write a file from a log…* for a game without a file).
- **On the command line:**

```sh
python3 picker.py repo scan-log game.log --out draft.yaml       # propose rules from a log
python3 picker.py repo dry-run draft.yaml --log game.log        # replay them: unlocked, progress, line numbers
python3 picker.py repo scan-log game.log --splits               # same for a speedrun auto-splitter
python3 picker.py repo dry-run any.yaml --log game.log --splits
```

The draft guesses (events that come back become `count` rules, a growing number becomes `max`, a list of
values becomes `distinct`): read the names and thresholds before sharing it. To write the logger itself, start
from [`docs/logger-templates/`](../docs/logger-templates/).

## Versions

Bump `version:` in the `game:` block whenever a file changes in a way players should hear about (the
index and the app compare it: *Update available (1.1 → 1.2)*). When a new version **renames or splits an
achievement**, list the old ids in `replaces:` so nobody loses an unlock:

```yaml
  - name: Dragonslayer            # was "Boss 1" in version 1.0
    id: dragonslayer
    replaces: [boss-1]
    match: 'BOSS DEFEATED \| name=Dragon'
```

On an update every achievement is recounted from the log, but one that was already unlocked keeps its
original date (under its new id or any of its `replaces`).
