#!/usr/bin/env python3
"""LudodexLogger for Undertale — save reader.

Undertale writes no log. This script merges what the game keeps in its save folder into
ludodex-undertale.log (in the same folder), which Ludodex reads. It only reads the game files.

  - Steam launch options:  python3 /path/to/ludodex_undertale.py %command%
    (starts the game, refreshes the log every few seconds while you play and once more when
    the game closes), or
  - run it by hand after playing:  python3 ludodex_undertale.py [--save-dir <folder>]

The log holds:
  LUDODEX UNDERTALE | logger=1.0.0
  [General] / Love="3.000000" / …   undertale.ini, copied as is (long-term memory)
  SAVE lv=3 | exp=42 | gold=120 | kills=2 | plot=101      from file0
  FLAG 45 = 5                       every non-zero flag of file0 (line 31 + n)
Lines from earlier playthroughs are kept (the file0 of a new game replaces the old one), so the
log remembers what every run did.
"""
import os
import pathlib
import subprocess
import sys
import time

VERSION = "1.0.0"
LOG_NAME = "ludodex-undertale.log"
POLL = 5.0
HEAD = "LUDODEX UNDERTALE"


def default_dirs():
    home = pathlib.Path.home()
    out = [home / ".config/UNDERTALE"]
    if os.environ.get("LOCALAPPDATA"):
        out.append(pathlib.Path(os.environ["LOCALAPPDATA"]) / "UNDERTALE")
    out += sorted(home.glob(".local/share/Steam/steamapps/compatdata/391540/pfx/drive_c/users/*/AppData/Local/UNDERTALE"))
    out += sorted(home.glob("Library/Application Support/com.tobyfox.undertale"))
    return out


def num(s):
    s = s.strip()
    try:
        f = float(s)
    except ValueError:
        return s
    return str(int(f)) if f == int(f) else str(f)


def read_file0(path):
    try:
        lines = path.read_text("latin-1").splitlines()
    except OSError:
        return []
    if len(lines) < 543:
        return []
    get = lambda n: num(lines[n - 1]) if n <= len(lines) else "0"
    out = [f"SAVE lv={get(2)} | exp={get(10)} | gold={get(11)} | kills={get(12)} | plot={get(543)}"]
    for i in range(512):
        v = get(31 + i)
        if v not in ("0", ""):
            out.append(f"FLAG {i} = {v}")
    return out


def snapshot(save_dir, old):
    ini = save_dir / "undertale.ini"
    try:
        ini_lines = [l.rstrip() for l in ini.read_text("latin-1").splitlines() if l.strip()]
    except OSError:
        ini_lines = []
    seen, mine = set(), []
    # keep the SAVE/FLAG lines of earlier runs, then add the current save's
    for line in old + read_file0(save_dir / "file0"):
        if line.startswith(("SAVE ", "FLAG ")) and line not in seen:
            seen.add(line)
            mine.append(line)
    return "\n".join([f"{HEAD} | logger={VERSION}"] + ini_lines + [f"{HEAD} SAVE DATA"] + mine) + "\n"


def write(save_dir, last=None):
    log = save_dir / LOG_NAME
    try:
        old = log.read_text("utf-8").splitlines() if log.exists() else []
        text = snapshot(save_dir, old)
    except Exception as e:
        print(f"ludodex_undertale: {e}", file=sys.stderr)
        return last
    if text != last:
        tmp = save_dir / (LOG_NAME + ".tmp")
        tmp.write_text(text, "utf-8")
        os.replace(tmp, log)
    return text


def main(argv):
    save_dir = None
    if len(argv) >= 2 and argv[0] == "--save-dir":
        save_dir, argv = pathlib.Path(argv[1]).expanduser(), argv[2:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    if save_dir is None:
        dirs = default_dirs()
        save_dir = next((d for d in dirs if d.is_dir()), dirs[0])
    save_dir.mkdir(parents=True, exist_ok=True)
    last = write(save_dir)
    if not argv:
        print(f"{save_dir / LOG_NAME} written")
        return 0
    game = subprocess.Popen(argv)              # launched as a wrapper: %command%
    while game.poll() is None:
        time.sleep(POLL)
        last = write(save_dir, last)
    time.sleep(1)
    write(save_dir, last)
    return game.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
