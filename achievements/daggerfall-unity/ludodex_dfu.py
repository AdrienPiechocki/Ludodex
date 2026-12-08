#!/usr/bin/env python3
"""LudodexLogger for Daggerfall Unity — save reader.

Daggerfall Unity's Player.log tells when quests start and where you travel. Everything else
(level, skills, guild ranks, houses, curses…) lives in the saves. This script merges every save
(Saves/SAVE*/SaveData.txt) into ludodex-dfu.log, next to Player.log. It only reads the saves.

  - Steam/Heroic launch options:  python3 /path/to/ludodex_dfu.py %command%
    (starts the game, refreshes the log every few seconds while you play and once more when
    the game closes), or
  - run it by hand after playing:  python3 ludodex_dfu.py [--save-dir <Saves folder>]

The log keeps every line it ever had: the quest and travel lines copied from Player.log (which
the game rewrites at each launch) and the lines of saves since deleted or overwritten.

Lines (one save's values each; Ludodex takes the best over all saves):
  LUDODEX DFU | logger=1.0.0 | saves=N
  PC level=12 | gold=5300 | race=Breton | class=Spellsword | spells=8 | houses=1 | ship=Small | bank=20000 | loan=0
  STAT Strength = 65        SKILL LongBlade = 70
  GUILD 40 rank=3           (faction id, see the YAML)
  REPUTATION Commoners = 12
  CURSE Vampirism-Curse     INFECTION Lycanthropy-Infection
  CRIME Murder
  ONETIME <quest>           (one-time quests accepted)
  ITEM <name>               (every distinct item carried, in the wagon or elsewhere)
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time

VERSION = "1.0.0"
LOG_NAME = "ludodex-dfu.log"
POLL = 5.0
REPS = ["Commoners", "Merchants", "Nobility", "Scholars", "Underworld", "SupernaturalBeings", "GuildMembers"]
CURSES = ["Vampirism-Curse", "Lycanthropy-Curse"]
INFECTIONS = ["Vampirism-Infection", "Lycanthropy-Infection"]


def config_dirs():
    home = pathlib.Path.home()
    out = [home / ".config/unity3d/Daggerfall Workshop/Daggerfall Unity"]
    out += sorted(home.glob(".var/app/*/config/unity3d/Daggerfall Workshop/Daggerfall Unity"))
    if os.environ.get("USERPROFILE"):
        out.append(pathlib.Path(os.environ["USERPROFILE"]) / "AppData/LocalLow/Daggerfall Workshop/Daggerfall Unity")
    return out


def save_dir_from(cfg):
    ini = cfg / "settings.ini"
    try:
        for line in ini.read_text("utf-8", "replace").splitlines():
            m = re.match(r"\s*MyDaggerfallUnitySavePath\s*=\s*(.*\S)?\s*$", line)
            if m and m.group(1) and pathlib.Path(m.group(1)).is_dir():
                return pathlib.Path(m.group(1))
    except OSError:
        pass
    return cfg / "Saves"


def kv(d):
    """FullSerializer writes Dictionary<int, X> as an object; tolerate a list of pairs too."""
    if isinstance(d, dict):
        return [(k, v) for k, v in d.items() if not k.startswith("$")]
    if isinstance(d, list):
        return [(str(e.get("Key", e.get("$k"))), e.get("Value", e.get("$v"))) for e in d if isinstance(e, dict)]
    return []


def name_of(x):
    if isinstance(x, dict):
        for k in ("Name", "name"):
            if isinstance(x.get(k), str):
                return x[k]
    return str(x) if x not in (None, "") else "?"


def read_save(path):
    raw = path.read_text("utf-8", "replace")
    out = []
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if data:
        pd = data.get("playerData") or {}
        pe = pd.get("playerEntity") or {}
        houses = len(((data.get("bankDeeds") or {}).get("houses")) or [])
        ship = (data.get("bankDeeds") or {}).get("shipType", "None")
        if isinstance(ship, int):
            ship = {0: "Small", 1: "Large"}.get(ship, "None")
        bank = sum(int(b.get("accountGold") or 0) for b in data.get("bankAccounts") or [] if isinstance(b, dict))
        loan = sum(int(b.get("loanTotal") or 0) for b in data.get("bankAccounts") or [] if isinstance(b, dict))
        out.append(f"PC level={pe.get('level', 0)} | gold={pe.get('goldPieces', 0)} | race={name_of(pe.get('raceTemplate'))}"
                   f" | class={name_of(pe.get('careerTemplate'))} | spells={len(pe.get('spellbook') or [])}"
                   f" | houses={houses} | ship={ship} | bank={bank} | loan={loan}")
        for k, v in kv(pe.get("stats")):
            if isinstance(v, int):
                out.append(f"STAT {k} = {v}")
        for k, v in kv(pe.get("skills")):
            if isinstance(v, int):
                out.append(f"SKILL {k} = {v}")
        for k, v in kv(pd.get("guildMemberships")):
            if isinstance(v, dict):
                out.append(f"GUILD {k} rank={v.get('rank', 0)}")
        for k, v in kv(pd.get("vampireMemberships")):
            if isinstance(v, dict):
                out.append(f"VAMPIRE CLAN {k} rank={v.get('rank', 0)}")
        for r in REPS:
            v = pe.get("reputation" + r)
            if isinstance(v, int):
                out.append(f"REPUTATION {r} = {v}")
        crime = pe.get("crimeCommitted")
        if crime not in (None, 0, "None"):
            out.append(f"CRIME {crime}")
        for q in pd.get("oneTimeQuestsAccepted") or []:
            out.append(f"ONETIME {q}")
        for key in ("items", "wagonItems", "otherItems"):
            for it in pe.get(key) or []:
                if isinstance(it, dict) and it.get("shortName"):
                    out.append(f"ITEM {it['shortName'].strip()}")
    for c in CURSES:
        if f'"{c}"' in raw:
            out.append(f"CURSE {c}")
    for c in INFECTIONS:
        if f'"{c}"' in raw:
            out.append(f"INFECTION {c}")
    return out


LOG_RX = re.compile(r"Parsing quest|Offering quest|Entering new map pixel")


def snapshot(cfg, save_dir):
    """Previous log lines + quest/travel lines of Player.log(-prev) + every save, deduplicated."""
    saves = sorted(save_dir.glob("*/SaveData.txt"))
    seen, lines = set(), []
    old = []
    try:
        old = (cfg / LOG_NAME).read_text("utf-8", "replace").splitlines()[1:]
    except OSError:
        pass
    game_lines = []
    for name in ("Player-prev.log", "Player.log"):
        try:
            game_lines += [l.rstrip() for l in (cfg / name).read_text("utf-8", "replace").splitlines() if LOG_RX.search(l)]
        except OSError:
            pass
    for l in old + game_lines:
        if l and l not in seen and not l.startswith("ERROR "):
            seen.add(l)
            lines.append(l)
    for s in saves:
        try:
            got = read_save(s)
        except Exception as e:
            got = [f"ERROR {s.parent.name}: {e}"]
        for l in got:
            if l not in seen:
                seen.add(l)
                lines.append(l)
    return "\n".join([f"LUDODEX DFU | logger={VERSION} | saves={len(saves)}"] + lines) + "\n"


def write(cfg, save_dir, last=None):
    text = snapshot(cfg, save_dir)
    if text != last:
        log = cfg / LOG_NAME
        tmp = cfg / (LOG_NAME + ".tmp")
        tmp.write_text(text, "utf-8")
        os.replace(tmp, log)
    return text


def main(argv):
    save_dir = None
    if len(argv) >= 2 and argv[0] == "--save-dir":
        save_dir, argv = pathlib.Path(argv[1]).expanduser(), argv[2:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    cfgs = config_dirs()
    cfg = next((c for c in cfgs if c.is_dir()), cfgs[0])
    cfg.mkdir(parents=True, exist_ok=True)
    if save_dir is None:
        save_dir = save_dir_from(cfg)
    last = write(cfg, save_dir)
    if not argv:
        print(f"{cfg / LOG_NAME} written ({save_dir})")
        return 0
    game = subprocess.Popen(argv)          # launched as a wrapper: %command%
    while game.poll() is None:
        time.sleep(POLL)
        try:
            last = write(cfg, save_dir, last)
        except Exception as e:
            print(f"ludodex_dfu: {e}", file=sys.stderr)
    time.sleep(1)
    write(cfg, save_dir, last)
    return game.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
