# Ludodex

A GTK4 / libadwaita game library manager that imports your games (Steam, itch.io, Flatpak, Lutris, RetroArch…), picks a **random game to play** based on your mood and the time available, and keeps a **retrospective** of your play sessions — all local, with Markdown notes per game and user-defined achievements tracked from game logs.

<p align="center">
  <img src="docs/ludodex.gif" alt="Ludodex: library view with collections, covers from SteamGridDB, Steam and IGDB" width="800">
</p>

**Why Ludodex?** You own hundreds of games across several launchers and still can't decide what to play. Ludodex puts them in one local library, picks one for you from your mood and the time you have, tells you how long it takes to beat (optional HowLongToBeat), and gives achievements to games that have none, by reading their logs.

- 🔒 **Local first**: one SQLite file, no account, no telemetry. Network features (SteamGridDB, IGDB, HowLongToBeat, RetroAchievements, Steam, community YAML repo) are optional and explicit; API keys live in separate `0600` files, never in the database.
- 🎲 **Pick** a game by mood, available time and status, with an animated roulette.
- 🏆 **Custom achievements** from game logs (YAML rules: counts, sequences, distinct values, sums, meta-achievements), plus a **community repository** in [`achievements/`](achievements/) — contributions welcome.
- 📊 **Retrospectives** (week / month / year) exportable to a **web page** (single file, all three periods), **PNG and PDF**; with an optional Cloudflare Worker that Ludodex publishes to, the web page shows the game being played and refreshes itself (address, token and downloadable template in Retrospective → Export → Web page; see [Cloudflare Worker](#cloudflare-worker-optional)).
- 🗂 Imports **Steam, Heroic, Lutris, itch.io, Flatpak, RetroArch** and custom entries.

> **AI disclosure.** Ludodex is developed with the help of an AI assistant (Claude, by Anthropic). A significant share of the code, tests and documentation was written or refactored with it — recent additions such as the rule engine, schema migrations, the HowLongToBeat / IGDB integrations, the community repository and the exports in particular. The author sets the direction, runs the app on a real library and decides what gets merged, and remains responsible for the result. Bug reports are welcome whatever the origin of the code, and the full history is in the commits. If that matters to you (some distribution channels have their own policy on AI-assisted software), you can judge from the source.

## Features

### Pick — the draw
Selects a game to play right now, weighted by:
- **status** (`In progress` is strongly favored, `To play` comes next);
- **moods**: each mood is a tag (`-m calm -m short`);
- **time available** (`-t 20` for 20 minutes), compared to each game's useful session length;
- **time to finish the story** (`-f 20` for 20 hours, or the list in the Pick page): games whose remaining HowLongToBeat main story is within 20% of your choice (16–24 h for 20 h); if there is none, the closest ones. **50 h+** (`-f 50` or more) keeps every game at least that long. Games without a duration are left out; a game played longer than its story without being finished counts with its full story length;
- **achievements left** (`--chase-achievements`, or the switch in the Pick page): only games with at least half of their tracked achievements done, or three or fewer left — the ones you can finish;
- **excluded tags** (hard filter, reversible);
- **freshness**: a recently played game keeps its momentum, a neglected backlog slowly rises.

Launch the picked game directly, or launch from the library.

### Library
- imports installed games (Steam, itch.io, Flatpak, Lutris, RetroArch) and manual additions;
- statuses (`In progress`, `To play`, `Paused`, `Dropped`, `Finished`) with automatic pause after 28 days without a session. A game only moves to `In progress` once a session has lasted **at least 5 minutes**: merely launching it — a 30-second try — no longer promotes it, and a status you set by hand (`Finished`, `Dropped`) is never overwritten;
- personal tags + store tags (Steam genres, itch.io keywords, Lutris genres), fetchable with the `tags` command;
- useful session length per game, SteamGridDB covers (optional API key, custom cover supported);
- manual and automatic collections (per platform), filters, hidden / not installed games;
- **web page export** (Library → Share → Export as a web page): a single file with covers, search, sort, status and installed / not installed filters, and the same **collections sidebar** as the app — click isolates a collection, Shift+click excludes it, right click adds or removes it from the selection, "All games" resets. Optionally **live** through a Cloudflare Worker: the page shows which games are installed and refreshes itself after each import or change (see [Cloudflare Worker](#cloudflare-worker-optional)). The same menu gives a short **Ludodex code** to find the games you share with a friend, without revealing names.

### Retrospective
- **weekly**, **monthly** and **yearly** timelines (one column per day or per month), each independently toggleable in Settings;
- successive sessions of the same game are merged (≤ 5 min apart), plus a 0–15 min threshold to hide short sessions;
- duration shown for every session; day/month names follow the app's language.

### Notes
- **several Markdown notes per game** (tabs: add, rename, delete), with a permanent live preview (clickable checkboxes, internal links, Markdown help);
- the line under the cursor shows the raw source, Obsidian-style;
- adjustable text size (8–40 pt), auto-save, "only noted games" filter;
- **backup** (disk button above the list): every note in one `.zip`, one folder per game and one Markdown file per note (`Hades/Boss.md`). **Restore** (button next to it) reads such a `.zip` back: notes are *added* to the games recognised by folder name, never overwriting anything (identical notes are skipped, a changed note with the same title is added as `title (backup)`).

### Achievements
- bring your own achievements for **modded games**: pick a game on the left, then attach a **YAML file** and the game's **log file** to it;
- each achievement tests the **log lines** with regular expressions: `match` (one pattern), `any` (at least one), or `all` (every pattern), with an optional `count` (e.g. "defeat 50 bandits");
- richer rules (see `achievements/README.md`): `sequence` (ordered), `distinct` (N different values), `sum` / `max` (numbers captured in the line), `all_of` / `any_of` (meta-achievements on other ids), and modifiers `exclude`, `reset_on`, `requires`, `case_insensitive`; `repo validate` / `lint` check a file before use;
- `hidden: true` marks an achievement as secret: its name, description and icon stay masked until it is unlocked;
- the log is read **incrementally** (each line is counted once); a truncated or rewritten log is detected and re-scanned from the start;
- per-game panel with progress (`x/N`) and unlock dates — the counter under the title always shows **all three sources combined** (YAML-tracked, RetroAchievements *and* Steam), in the same place; a ready-to-adapt example lives in `achievements/openmw/openmw-achievements.yaml` along with the logger mod for OpenMW in `achievements/openmw/LudodexLogger-OpenMW.zip`;
- the achievements of a game can be **filtered** (all / unlocked / locked, plus an accent-insensitive search over titles and descriptions) and keep their original order; the settings persist across games. The game list can be **sorted** by name, completion or most recent unlock;
- **time rules**: `within: "5m"` on a counter or a sequence ("5 kills in 30 s"), read from the time of each log line; **versions**: a pack's `version` is compared with the installed one (*Update available*), and `replaces:` keeps the unlocks of renamed achievements;
- **write and test a file in the app** (✎ in the game header): a YAML editor that checks as you type, **replays your file on a recorded log** (which line unlocks what, nothing saved) and **drafts rules from a log** (events that come back become `count` rules, a rising counter a `max`, a list of values a `distinct`); the same on the command line with `repo scan-log` and `repo dry-run`;
- a single **refresh** button re-reads the log *and* syncs that game with RetroAchievements (when it is linked) and Steam (when it comes from Steam) — no separate buttons;
- **auto-refresh**: every 5 seconds the app checks the log file of each tracked game, and re-reads it automatically when it changes — so the achievements update on their own **while you play**; one final re-read happens when the writing stops (the game just closed), and a toast announces any newly unlocked achievements. The same signal also **re-syncs RetroAchievements** for a linked game and **Steam** for a Steam game, and a single toast covers the unlocks of all three sources. Each kind of game is watched through its own file, updated while you play — same principle, no process inspection: a YAML-tracked game through its log, a RetroArch game through its per-game runtime file (`…/playlists/logs/<core>/<game>.lrtl`), a Steam game through `steamapps/appmanifest_<appid>.acf`, where Steam writes `LastPlayed`. Nothing runs when no game is writing: the check is a single `stat()` per watched game.
- **web page export** (the disk button above the game list): all tracked games and their achievements in a single file. Optionally **live** through a Cloudflare Worker: Ludodex publishes whenever an achievement is unlocked or the list changes (reset, game added or removed, source switched on or off…) and the page refreshes itself;
- a **reset** button (with confirmation) clears a game's progress without recounting the log lines already read; on a game followed *only* through a downloaded source (RetroAchievements or Steam) it instead **removes the game from the list** (unlinks the account and purges the downloaded cache), since there is no local progress to clear;
- **RetroAchievements sync**: your username and Web API key live in the global app settings (Settings → Achievements), where "Sync account" links your games to their RetroAchievements entries by title and stores their achievements (badges, points, unlock dates). This is how RetroArch achievements show up, since RetroArch keeps them on the RetroAchievements servers. RetroAchievements are listed **inline with the tracked ones** (no separate section header): the counter under the game title is the combined total, above the search bar;
- **RetroAchievements on/off**: the same page has a *Use RetroAchievements* switch. When it is off, RetroAchievements are hidden everywhere (list, detail, counter), games known only through RetroAchievements leave the game list, no API call is made — and YAML-tracked achievements keep working as usual;
- **Steam achievements**: the same page has a *Steam* group, with the same shape as the RetroAchievements one. Paste your **Web API key** (generated on steamcommunity.com/dev/apikey); your **Steam ID** is read automatically from your local `userdata` folder, so it is usually already filled in. "Sync my games" then downloads the achievements of the Steam games you own or have played, and they show up **inline with the other sources**. No title matching is needed: a game imported from Steam already carries its appid. Games without Steam achievements are simply not kept, so they never clutter the list. The sync runs **in the background** — a real account is ~120 games and two API calls each, so the button is disabled, the row shows `Fetching… (i/total)` and the interface stays usable until a toast reports how many games were downloaded;
- **Steam on/off**: the same *Use Steam achievements* switch hides Steam achievements everywhere, makes Steam-only games leave the game list and stops every API call — while YAML-tracked achievements and RetroAchievements keep working as usual;
- **secret achievements** are masked by default (name, description and icon replaced by a generic label until unlocked); the flag comes from the log (YAML) or from Steam's own `hidden` field, so a secret Steam achievement is masked too, and reveals itself as soon as it is earned. The global setting *Reveal hidden achievements* (Settings → Achievements) reveals them everywhere, including in `ludodex tracker status`. The search bar can **not** find a masked achievement by its real name or description — otherwise typing a guess and seeing a row appear would give the spoiler away.

### Saves
Versions of your game saves, through [Ludusavi](https://github.com/mtkennerly/ludusavi) (optional: install it from your distribution or Flathub). **RetroArch games don't need it**: Ludodex copies their files itself.
- a copy **after each session** of a game launched from Ludodex (switch in Settings), or on demand with **Back up now** on the game page; an unchanged save adds no version;
- **10 versions** per game by default (2 to 100, in Settings), in `~/.local/share/ludodex/saves`, listed on the game page with date and size; a lower number applies at each game's next backup;
- **export / import** every kept version as one `.zip` (Settings, or `picker.py saves export|import <file.zip>`): importing adds the missing versions and overwrites nothing. A game that then holds more versions than the limit is trimmed, oldest first, at its next backup. Restoring writes to the paths recorded in the version: only import your own archives;
- **restore** backs up the current save first, and is refused while the game is running; files created since the restored version are left in place;
- a **warning** when the save disappears or shrinks to less than half its previous size;
- a game Ludusavi doesn't find can be named by hand (the **Name in Ludusavi** field, shown on the game page only then), including a custom game added in Ludusavi itself.;
- **your own folder**: set **Save folder** on the game page (or `picker.py saves folder <game> <path>`) for saves Ludusavi can't find, e.g. Morrowind played with OpenMW (`~/.local/share/openmw/saves`). Ludodex then copies the whole folder itself, without Ludusavi; each version is a full compressed copy, so mind the disk space for large folders. From the Flatpak, folders inside another application's `~/.var/app` are not visible;
- **RetroArch**: the saves (`.srm`, `.rtc`, memory cards…) and save states named after the ROM, in the folders set in `retroarch.cfg` (per core and per content folder included; per-core configuration overrides are not read). On restore, an automatic state missing from that version is removed, as RetroArch would load it over the restored save (it is in the safety backup);
- command line: `picker.py saves backup|list|restore <game> [version]`.

Ludusavi downloads its list of games from the network (at first use, then checks for updates). A game launched outside Ludodex, or still running when Ludodex is closed, is not backed up automatically.

### Speedrun
- **Categories and splits** per game (Any%, 100%…), edited on the Speedrun page; the game's page in the library links to it.
- **Timer in the overlay** (*Speedrun* widget): splits with the difference to your personal best (green ahead, red behind, gold for a best segment), pause, undo, skip, reset. Buttons when the overlay is open, global shortcuts *Shift+F9* (start / split), *Shift+F8* (pause) and *Shift+F10* (reset) — change them in Settings → Overlay → Overlay shortcuts — or `ludodex-overlay --split | --run-pause | --run-reset | --run-undo | --run-skip` bound to compositor keys.
- **Run videos** (needs `gpu-screen-recorder`): in the widget's ⚙, record runs and keep *records only*, *finished runs* or *all* of them. Recording starts with the timer and stops 5 s after the finish (or at reset); it uses the sound, frame rate and bitrate of the Rewind widget. Videos go to `~/Videos/Ludodex/<game>/` and can be played from the run history.
- **Comparisons:** measure yourself against your personal best, the **sum of best segments**, your average or median, your last run or the **world record**; one button in the widget cycles through them (`ludodex-overlay --run-compare`), the choice is kept per category. A **predicted final time** follows the run.
- **Clocks:** splits are timed **without loads** (default), in **real time** or in the **game's own time** (read from the log); the real time is shown next to it when it differs, and recorded with every split.
- **Groups:** consecutive splits with the same group name (« Act 1 ») get a header in the overlay with the gap at the end of the group.
- **Practice mode** (the loop button): pick one split and train it again and again; the timer starts when the previous split is reached and stops at the split, times are kept (best, average, attempts) without touching your runs. `ludodex-overlay --run-practice`.
- **Statistics and analysis:** personal best, sum of best segments, possible time save, attempts and finished runs, best and average of each segment, a chart of your finished runs and their history; the **gap to your comparison, split by split** for your last run; **where you lose time** (average minus best segment, and the splits where you give up most); **weekly progress** with the time gained.
- **speedrun.com** (optional, only when you ask): looks the game and category up by name and loads the **world record**, or type it in by hand. Nothing else leaves your machine.
- **LiveSplit:** import a `.lss` file (splits, sub-split groups and the whole attempt history become runs, so best segments and averages are rebuilt) and export a category back to `.lss`.
- **Web page** (*Export as a web page*): the same pages now carry the gap chart, the time-loss table, the weekly progress, groups and the world record.
- **Auto-splitter** (needs a mod of the game that writes its events to a text file): one regular expression per split, plus start, reset, load removal and the in-game clock. Set it on the Speedrun page, **edit it as YAML** (checked as you type), import a YAML file, or pick one from the **community repository** ([`speedrun/`](speedrun/README.md), also `repo … --splits` on the command line). **Test it on a recorded log** without playing (*⋯ → Test the auto-splitter on a log…*, or `repo dry-run <file> --log <log> --splits`), and let Ludodex **draft one from a log** (`repo scan-log <log> --splits`). LiveSplit's own auto-splitters (they read the memory of Windows games) can't be used. **Making the logging mod** is automated: Achievements → ✎ → *New logging mod…* (or `picker.py logger new <engine> <game> -e "EVENT: detail"`) writes the skeleton for Godot, Unity/BepInEx, Unreal (UE4SS), Java, Lua, RPG Maker or Python with one function per event, and the Claude Code skill `ludodex-logger` does the rest. See [`docs/logger-templates/`](docs/logger-templates/).

### Overlay
A small overlay drawn **over the game** when you launch it from Ludodex (Wayland, [`gtk4-layer-shell`](https://github.com/wmww/gtk4-layer-shell)). It is a **separate process** (`ludodex-overlay`): nothing is injected into the game — no `LD_PRELOAD`, no hook — the compositor does the stacking. It stops by itself when the game's session ends.
- **Shift+Tab** opens / closes it (a short on-screen reminder says so when a game starts). It only appears on the game's window (CyberRealm, Hyprland, KDE: it stays hidden until that window is found). Closed, it only shows the widgets marked *Always visible* (and achievement pop-ups), and mouse and keyboard go straight to the game. Open, every widget can be **dragged anywhere** by its header and tuned with its ⚙ (opacity, always visible, options); positions are saved as fractions of the screen, so they survive a resolution change. Settings live in `~/.local/share/ludodex/overlay.json`.
- Widgets (each can be turned off in Settings → Overlay → *Overlay widgets*):
  - **clock**: clock 12/24 h with or without seconds, session time, stopwatch, countdown; optional **break reminder** every N minutes of session and a **session limit** (the session time turns red, a reminder comes back every 10 min). Reminders show up even when the clock is not *Always visible*, with a short sound.
  - **achievement unlocked** pop-up (YAML, RetroAchievements, Steam and GOG; it watches what the app already records): slides in, shows the **real icon** (Steam / RetroAchievements / GOG, downloaded once into a local cache — can be turned off), RetroAchievements **points**, a **+N** badge when several unlocks are queued, and an optional sound. Opened, its **achievement list** has a **search** bar (a masked achievement is only found by its generic label, as in the app), filters (all / unlocked / locked, and by **source** when the game has several), **sorts** (default, most recent, most advanced, points), a 👁 button to **reveal one secret achievement** at a time and a 📌 button to **track** it.
  - **tracked achievements**: the pinned achievements with their progress bar (per game, saved in `overlay.json`); with none pinned, optionally the most advanced counters.
  - the game's **notes**: the same notes as the Notes page, one tab per note, editable, auto-saved.
  - **Rewind** (needs [`gpu-screen-recorder`](https://git.dec05eba.com/gpu-screen-recorder/about/)): keeps the **last N minutes** (5 by default, 1–30) of the game screen in a replay buffer in RAM (constant bitrate, 10 Mbit/s by default ≈ 375 MB for 5 min) and **saves the last X minutes** on demand. It takes a **screenshot or a video clip at each achievement** (setting; the pop-up is part of the picture, like a trophy shot) and **manual screenshots** (the overlay hides itself during the capture for a clean picture, then comes back as it was; without gpu-screen-recorder, `grim` or `spectacle` are used). The captures of the session are shown as thumbnails (click: preview, or open the clip). With **Show inputs** (off by default), the **gamepad** buttons, triggers, sticks and D-pad you use are **drawn on saved clips and replays only**, never on screen (ffmpeg re-encodes the video, so saving takes longer; screenshots are not affected). Inputs are ignored while the overlay is open or the game is minimized, covered or not found. A **note-to-self** field (“where you left off”) is saved with the session. When you come back to a game after more than N hours (8 by default), a **recap** of the previous session is offered if it has something to show (captures, achievements, edited notes, a note-to-self, or at least 30 minutes played): date, how long ago, time played, your note-to-self, achievement progress before → after, achievements earned (each with its picture), notes edited (click: open them in the Notes widget) and the other captures. Files go to `~/Pictures/Ludodex/<game>/` and `~/Videos/Ludodex/<game>/` (XDG folders); an achievement capture carries the achievement's name in its file name (`<game> 2026-03-04 21-05-09 - Boss.png`). Global shortcuts (portal) *Shift+F12* (screenshot) and *Shift+F11* (save the replay), or `ludodex-overlay --screenshot` / `ludodex-overlay --save-replay [MIN]` bound to a compositor key. The screen captured is the one the overlay is on (or the screen-cast portal, setting); in the Flatpak, the host's gpu-screen-recorder is used.
- **Follows the game window's state.** The overlay behaves as a layer of the game window: it **hides while the game is minimized or covered by another window** (KDE, Hyprland, CyberRealm focus mode) and, in windowed mode, is **confined to the game window** (KDE, Hyprland and CyberRealm in focus mode; where the position is unknown it covers the whole output). On KDE, closing it gives the activation back to the game, so a fullscreen game stays above the taskbar. In CyberRealm the overlay is drawn above a window in focus mode (`SUPER+F`), and **on the window itself in 3D mode** (Ludodex tells CyberRealm which window is the game with `cyberrealm-exec overlay-bind`); open, it takes the mouse and shows centred on the screen. Wayland doesn't let a client see other windows, so each compositor is asked its own way: **KDE** (a KWin script loaded over D-Bus), **Hyprland** (`hyprctl`) and **CyberRealm** (`cyberrealm-exec windows`, which gives the window's on-screen position in focus mode); elsewhere nothing is tracked and the overlay is always shown. The window is found by the PID of the launched game and its children (or the game's install folder), else by the game's name in the title, else the biggest window whose process started after the session did. If it can't be found the overlay is simply shown; `LUDODEX_OVERLAY_DEBUG=1` prints what it tracks. Hyprland has no "minimize": a window sent to a special workspace counts as minimized.
- Turn it off in Settings → Overlay. Requires `gtk4-layer-shell` (your distro's `gtk4-layer-shell` package, e.g. `pacman -S gtk4-layer-shell`; the Flatpak bundles it) and a compositor with the layer-shell protocol (wlroots: sway, Hyprland, river, dwl…; KDE; not GNOME/Mutter). Without it the game launches normally, without overlay.
- **Global shortcut.** All the overlay's shortcuts can be changed in Settings → Overlay → Overlay shortcuts (taken into account the next time the overlay starts; some compositors ask you to confirm, or let you bind the keys in their own settings). Wayland doesn't let an application read keys without focus. Ludodex asks the XDG *GlobalShortcuts* portal for Shift+Tab (KDE, Hyprland, recent GNOME, and CyberRealm, which implements it). Where the portal isn't available (sway, dwl, river…), bind a compositor key to `ludodex-overlay --toggle` (Flatpak: `flatpak run --command=ludodex-overlay io.github.AdrienPiechocki.Ludodex --toggle`), e.g. sway/Hyprland: `bindsym Mod4+Tab exec ludodex-overlay --toggle` / `bind = SUPER, Tab, exec, ludodex-overlay --toggle`. Binding bare Shift+Tab would take it from every application.
- Limits: a game that **locks the mouse pointer** keeps it while the overlay is open (the keyboard — notes — still works): without injection a Wayland client can't release another client's pointer lock. The overlay closes with the *session*; a game launched through a launcher URI that Ludodex cannot follow keeps its session (and the overlay) open until you press *End session*. The PyInstaller build does not bundle `gtk4-layer-shell`.

### Play time tracking
Every launch through Ludodex opens a **session**; its duration is recorded when it closes. Closing a session is also the only moment that can move a game to `In progress`, since it is the first time its real length is known — and only if it reached 5 minutes. Steam history (minutes played, last launch) is imported locally with `backfill`, no API needed. Both the interface and the CLI show total play time, the timelines, and rankings.

### Finished, assisted
Ludodex never changes a game's status by itself, but it **offers** *Finished* when every tracked achievement is unlocked (a finished speedrun run does not count). A toast with a *Mark as Finished* button appears (once per game and session); `python3 picker.py finish` lists the suggestions, `--accept GAME` / `--accept-all` applies them and `--dismiss GAME` stops suggesting one until there is a new reason. Dropped and already finished games are never proposed.

## Installation

### Quick install (Flatpak, nothing to clone)

Download **`ludodex.flatpak`** from the [latest release](../../releases/latest), then:

```sh
flatpak install --user ./ludodex.flatpak      # the GNOME runtime is fetched from Flathub if missing
flatpak run io.github.AdrienPiechocki.Ludodex
```

**Updates.** The bundle knows Ludodex's Flatpak repository (published on GitHub Pages), so new versions show up in `flatpak update` and in software managers: no need to download it again. The repository can also be added by hand: `flatpak remote-add --user ludodex https://adrienpiechocki.github.io/Ludodex/ludodex.flatpakrepo`. If you installed an older bundle, which had no repository, reinstall once (your data in `~/.local/share/ludodex` is kept):

```sh
flatpak uninstall io.github.AdrienPiechocki.Ludodex   # without --delete-data
flatpak install --user ./ludodex.flatpak
```

The command line is bundled too: `flatpak run --command=ludodex-cli io.github.AdrienPiechocki.Ludodex <command>`
(every `python3 picker.py <command>` below becomes that). Community achievements, covers,
HowLongToBeat and exports all work from the package; nothing else needs installing.

### Linux

Dependencies: Python 3, PyGObject, GTK 4, libadwaita, Cairo and PyYAML (Debian/Ubuntu: `python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 python3-yaml`).

```sh
git clone <repo-url> ludodex
cd ludodex
python3 gui.py          # graphical interface
python3 picker.py --help  # command line
```

### Standalone build (PyInstaller)

`./build.sh` produces `build/ludodex/` with `ludodex` (interface), `ludodex-cli` (CLI) and `_internal/` (embedded Python, GTK4, libadwaita and translations). See `ludodex.spec`.

### Flatpak

`io.github.AdrienPiechocki.Ludodex.yml` builds the app from source with the GNOME
runtime (GTK4, libadwaita and PyGObject come from the runtime; only PyYAML is
installed at build time). Games are launched on the host through
`flatpak-spawn --host`, so the sandbox needs `--filesystem=host` and
`--talk-name=org.freedesktop.Flatpak`.

```sh
sudo pacman -S flatpak-builder        # (or your distribution's equivalent)
flatpak install --user flathub org.gnome.Platform//51 org.gnome.Sdk//51
flatpak-builder --force-clean --user --install --repo=build/repo build/flatpak io.github.AdrienPiechocki.Ludodex.yml
flatpak build-bundle build/repo build/ludodex.flatpak io.github.AdrienPiechocki.Ludodex
```

#### Publishing releases

Pushing a tag (`X.Y.Z` or `vX.Y.Z`) runs `.github/workflows/release.yml`, which builds the bundle, attaches it to the GitHub release and publishes the Flatpak repository on GitHub Pages (`tools/flatpak_publish.sh`). Set up once:

1. **Signing key** (without passphrase; keep a backup, as installed copies only accept updates signed with it):

   ```sh
   gpg --batch --passphrase '' --quick-generate-key "Ludodex Flatpak" ed25519 sign never
   gpg --armor --export-secret-keys "Ludodex Flatpak"
   ```

   Paste the whole output in **Settings → Secrets and variables → Actions → New repository secret**, named `FLATPAK_GPG_KEY`.
2. **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. **Settings → Environments → github-pages → Deployment branches and tags → Add rule**: a *tag* rule `*` (by default only the main branch may deploy, and releases run on tags).

Without the secret, the release still gets an unsigned bundle, with no updates. To build the bundle yourself (replace the last command's output path with `build/ludodex.flatpak`), install it with:

```sh
flatpak install --user ./ludodex.flatpak
```

Run it with `flatpak run io.github.AdrienPiechocki.Ludodex`; the CLI is exported as
`ludodex-cli` (or `flatpak run --command=ludodex-cli io.github.AdrienPiechocki.Ludodex …`).
The database stays at `~/.local/share/ludodex/games.db`, shared with any source checkout.
Sessions: the game process is watched through the host (`/proc` is namespaced inside
the sandbox), so sessions close as usual when a game exits; when no process motif is
known, the session falls back to closing on the next launch or when the app closes.

## Usage

```
python3 picker.py <command> [options]
# from the Flatpak: flatpak run --command=ludodex-cli io.github.AdrienPiechocki.Ludodex <command> [options]
```

| Command | Effect |
|---|---|
| `import` | Imports games from all enabled platforms |
| `pick` | Draw: `-t` minutes, `-m` moods, `-c` collection(s), `-x` excluded tags, `--mood-mode any/all` |
| `set` | Status, tags, session length, cover (`--status`, `--tags`, `--min`, `--cover`, `--clear-cover`) |
| `add` | Game outside platforms (launch command) |
| `rename` | Rename (survives re-imports; `""` restores the original name) |
| `note` | Shows the game's notes, or replaces the text of its first note (`""` clears it) |
| `exe` | Shows/replaces the launch command (`""` restores the default) |
| `list` | Lists games |
| `lang` | Shows or changes the language (no argument: current language) |
| `stats` | Week + month + year retrospective, then ranking by play time |
| `backfill` | Imports Steam history (local sessions, no API) |
| `hide` / `unhide` | Hides or brings back a game |
| `col` | Collections: `list`, `add`, `rename`, `del`, `show`, `add-game`, `remove-game` |
| `tags` | Fetches store tags (`-n` limit, `--retry`) |
| `diag` | Game diagnostic (name, status, tags, launch…) |
| `covers` | SteamGridDB covers (`-n`, `--retry`, `--status`) |
| `cover` | Forces a game's SteamGridDB ID |
| `tracker` | Achievements from a game log: `list`, `attach <game> <yaml> <log>`, `status`, `scan`, `clear`, `reset` |
| `export` | Retrospective to a file: `export week\|month\|year html\|png\|pdf [-o file] [--game text] [--date YYYY-MM-DD] [--inline] [--theme dark\|light]` |
| `hltb` | HowLongToBeat durations (optional, explicit): `fetch` (`-n`, `--retry`), `show`, `set <game> --main/--extra/--complete <h>`, `link <game> <id>` |
| `igdb` | IGDB cover fallback (optional): `login <client_id> <client_secret>`, `status`, `test`, `clear` |
| `repo` | Community achievements: `list`, `search`, `info`, `install <id> [--game <game> --log <file>] [--mod]`, `installed`, `update`, `uninstall`, `validate <file.yaml>`; `LUDODEX_REPO` overrides the source |
| `saves` | Game saves (Ludusavi, or RetroArch files): `backup`, `list`, `restore <game> <version>` |
| `ra` | RetroAchievements: `login <user> <api_key>`, `status`, `sync`, `show <game>`, `link <game> --game <id>` |

Examples:

```sh
python3 picker.py import
python3 picker.py pick -t 30 -m calm -c "To finish"
python3 picker.py stats
python3 picker.py note "Hollow Knight" "- [x] beat the final boss"
python3 picker.py tracker attach "OpenMW" achievements/openmw/openmw-achievements.yaml ~/.local/share/openmw/openmw.log
python3 picker.py tracker status "OpenMW"
```

## Cloudflare Worker (optional)

A single Worker serves all the web exports: the **price proxy** of the wishlist web page and the **live**
pages of the retrospective, the library, the achievements and the wishlist. Nothing to build, only to deploy; the free
Cloudflare plan is enough. Each live page is opt-in at its own export: the same address and token are reused,
and an empty address gives a static page and stops publishing that page only.

### 1. Get the template

In Ludodex, the **Export → Web page** dialog of the wishlist, the retrospective, the library or the achievements,
then **Download the Worker template**. It is also in the repository: `share/workers/ludodex-worker.js`.

### 2. Create the Worker (price proxy)

1. https://dash.cloudflare.com (create an account if needed).
2. **Workers & Pages → Create → Create Worker**, name it (e.g. `ludodex`), **Deploy**.
3. **Edit code**, replace all the code with `ludodex-worker.js`, **Deploy**.
4. Note its address: `https://ludodex.<your-account>.workers.dev`.

In Ludodex, the wishlist web page export uses the Worker address you give as its price proxy
(`https://ludodex.<your-account>.workers.dev/?url={url}`, built automatically); without a Worker address, the page
cannot refresh prices. The Worker only relays Steam and GOG price addresses; it is not an open proxy. On the exported page, prices can be refreshed once every 24 hours per country (counted from the last refresh in that browser for that country, or from the export); switching to another country allows a refresh right away.

### 3. Add the live pages (retrospective, library, achievements, wishlist)

1. **Storage & Databases → KV → Create**, e.g. `ludodex-live`.
2. In the Worker: **Settings → Bindings → Add → KV namespace**, variable name exactly **`LIVE`**, namespace
   `ludodex-live`.
3. Generate a long random token, e.g. `openssl rand -hex 32`.
4. In the Worker: **Settings → Variables and Secrets → Add**, type **Secret**, name **`LIVE_TOKEN`**, value = the
   token (then **Deploy** if asked).

In Ludodex: the **Web page** export of **Retrospective**, **Library** (Share), **Achievements** or **Wishlist**, Worker address
`https://ludodex.<your-account>.workers.dev` (without `/?url=`) and the same token. Ludodex publishes right away,
then:

- **retrospective** (`/live`): at each start and end of a game session;
- **library** (`/library`): after each import or change of the library (installed / not installed, added or
  removed games, collections);
- **achievements** (`/achievements`): whenever an achievement is unlocked or the list changes;
- **wishlist** (`/wishlist`): after each synchronisation of the stores, and after an import (the "in your library" mention).

The pages read their channel every 15 seconds (and when the tab becomes visible again), so they update without being reloaded; Cloudflare KV can delay a published change by up to about a minute. Update the Worker code with the
latest template if you deployed it before the library, achievements and wishlist pages existed.

### 4. Check

```
# proxy: should return Steam JSON
curl "https://ludodex.<your-account>.workers.dev/?url=https%3A%2F%2Fstore.steampowered.com%2Fapi%2Fappdetails%3Fappids%3D620%26cc%3DFR"

# live: should return what Ludodex published (after a "Web page" export with the Worker);
# same for /library, /achievements and /wishlist (null until something is published)
curl "https://ludodex.<your-account>.workers.dev/live"
```

- `KV namespace LIVE not bound` → the binding of step 3.2 is missing or not named `LIVE`.
- `Unauthorized` when publishing → the token in Ludodex differs from `LIVE_TOKEN`.

⚠ Anyone who knows the Worker address can read what is published on `/live`, `/library`, `/achievements` and `/wishlist`
(game being played, play times, game names, achievements, wishlist). Only the token holder can write to them.

## Data

The local database is a SQLite file: `~/.local/share/ludodex/games.db`

The data folder also holds the covers and the API keys, **each in its own file outside the database** (`steamgriddb.key`, `igdb.key`, `steam.key`, `ra.key`, mode 0600), so `games.db` can be copied or shared without leaking a secret. Keys left in the database by older versions are moved to these files automatically at the next start and erased from `games.db`. Schema changes are **versioned migrations** (`PRAGMA user_version`, one transaction each); a backup `games.db.bak-v<N>` (last 3 kept) is made before any migration, and a database from a newer Ludodex is refused instead of being damaged. IGDB / HowLongToBeat credentials and data stay local, and neither service is contacted unless you configure or trigger it.

A legacy `gamepicker` folder is picked up automatically (once). Backup = copy `games.db`.

## Languages

The base language is English: code strings are the keys, each language is a `lang/<code>.json` file (see `lang/fr.json`). To add a language, drop in a `lang/<code>.json` — nothing else to change. The language is detected at startup and can be changed in Settings or via the `lang` command.

## Project structure

```
gui.py        graphical entry (re-exports Win/App, run python3 gui.py)
picker.py     facade: re-exports core/* (used by gui and the CLI) and the CLI entry
i18n.py       translation engine (tr, detection, set_lang)
core/         logic: db, platform, sources, importers, steam, tags, covers,
              launch, stats, pick, game_collections, tracker, rules, ra, hltb,
              community, export, export_draw, library_share, wishlist_web,
              achievements_web, live, notes_backup, migrations, cli
overlay/      in-game overlay (separate process): app, config, data, shortcut
overlay_main.py  `ludodex-overlay` entry (--game ID | --toggle | --quit)
ui/           GTK4 interface: main, theme, pickview, library, retrospec,
              notes, markdown, achievements, settingsui
lang/         translations (en = base, fr)
achievements/ community YAML files, one folder per game + index.json (SHA-256)
tools/        build_index.py (regenerates achievements/index.json; CI checks it)
tests/        pytest suite (migrations, rules, covers, hltb, community, export)
share/        application logo: master PNG, hicolor sizes; workers/ludodex-worker.js
              (Cloudflare Worker template: price proxy for the web wishlist, live retrospective, library, achievements and wishlist)
local.ludodex.desktop  Linux launcher (installed to ~/.local/share/applications)
build.sh      standalone PyInstaller build (ludodex.spec)
requirements.txt   the only pip dependency (PyYAML); gi/cairo come from the OS
```

## License

MIT — © 2026 AdrienPiechocki.
