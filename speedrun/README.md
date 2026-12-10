# Community speedrun auto-splitters

An auto-splitter is a YAML file. Ludodex follows the **log file written by a mod of the game**
(the same kind of logger mod as the community achievements) and drives the timer from its lines.

One folder per game: `speedrun/<game>/` holds one YAML file per category, the mod that writes the
log (if there is no achievements pack to take it from) and an optional `README.md`. `index.json` is
**generated** — never edit it by hand:

```sh
python3 tools/build_index.py          # validate everything and rewrite the index files
python3 tools/build_index.py --check  # what CI runs
python3 picker.py repo validate speedrun/<game>/<category>.yaml --splits
```

Players get them from the Speedrun page (*Community auto-splitters…*), or with
`python3 picker.py repo list | info <id> | install <id> [--mod] [--game <name>] --splits`.
Using one creates a category with its splits; everything can be edited afterwards. A local file can
also be imported (*Import an auto-splitter…*). Files are checked against their SHA-256 and parsed
before being installed. `LUDODEX_SPLITS_REPO` points the app at another repository (an
`https://…/speedrun/` URL or a local folder), e.g. a fork.

## Format

```yaml
game:
  name: "My Game"                    # required
  aliases: ["MG"]                    # matched against library names
  steam_appid: 1234                  # optional; exact match for Steam games
  author: you
  version: "1.0"
  description: "…"                   # start with UNTESTED: if nobody has played it through
  mod: "MyLogger.zip"                # a file of this folder…
  # achievements_pack: my-game       # …or: take the mod of that achievements pack
name: "Any%"                         # category name
log_paths:                           # where the mod writes; first existing file wins ({game}, {prefix}, ~, *)
  - "{game}/BepInEx/ludodex.log"
start: 'NEW GAME'            # starts the timer
reset: 'NEW GAME'            # optional: resets a run in progress (may be the same line as start)
pause: 'LOADING START'       # optional: load removal, the timer stops…
resume: 'LOADING END'        # …and goes on
splits:                      # in order; the last one ends the run
  - name: "First boss"
    match: 'BOSS 1 DEFEATED'
  - name: "Credits"          # no `match`: taken by hand
```

Patterns are Python regular expressions searched in each new line. Only the current split's pattern
is watched, so a line that comes early or twice does no harm. Lines already in the file when the
overlay starts are ignored.

## Writing a mod for a game

Any program that appends one line per event to a text file will do: write the line as soon as the
event happens and flush it. The timer reads the file about 25 times a second, so splits are accurate
to a few hundredths of a second. See `achievements/*/` for working loggers (Godot, Unity/BepInEx,
RPG Maker…).

To share yours: add the folder, run `python3 tools/build_index.py`, commit the files **and** the
regenerated `speedrun/index.json`, and open a pull request.
