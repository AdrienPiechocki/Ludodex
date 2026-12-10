#!/usr/bin/env python3
"""Ludodex speedrun logger for Undertale (Linux native build).

Undertale writes no log. This launcher starts the game, reads the number of the current room in
its memory and writes a line at each change to ~/.config/UNDERTALE/ludodex-speedrun.log.
It only reads: neither the game files nor its memory are changed.

Steam launch options:  python3 /path/to/ludodex_speedrun_undertale.py %command%

  SESSION START | logger=1.0.0
  ROOM room_ruins1 | from=room_area1_2
"""
import os
import pathlib
import struct
import subprocess
import sys
import time

VERSION = "1.0.0"
LOG = pathlib.Path.home() / ".config/UNDERTALE/ludodex-speedrun.log"
POLL = 0.01
# the game's getter for its `room` variable: cvtsi2sd xmm0, dword [address]
GETTER = 0x0819AA8B
OPCODE = bytes.fromhex("f20f2a05")


def room_names(path):
    """Names of the rooms, by number, from the ROOM chunk of game.unx."""
    data = pathlib.Path(path).read_bytes()
    pos = 8
    while pos + 8 <= len(data):
        name, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        if name == b"ROOM":
            count = struct.unpack_from("<I", data, pos + 8)[0]
            names = []
            for room in struct.unpack_from(f"<{count}I", data, pos + 12):
                start = struct.unpack_from("<I", data, room)[0]
                names.append(data[start:data.index(b"\0", start)].decode("latin-1"))
            return names
        pos += 8 + size
    raise ValueError(f"no ROOM chunk in {path}")


def descendants(root):
    children = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                stat = pathlib.Path(f"/proc/{entry}/stat").read_text()
            except OSError:
                continue
            children.setdefault(int(stat.rsplit(")", 1)[1].split()[1]), []).append(int(entry))
    todo = [root]
    while todo:
        pid = todo.pop()
        yield pid
        todo += children.get(pid, [])


def find_game(root):
    for pid in descendants(root):
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            continue
        if os.path.basename(exe) == "runner":
            return pid, os.path.dirname(exe)
    return None


def read(mem, address, size):
    mem.seek(address)
    return mem.read(size)


def write(line):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {line}\n")


def follow(pid, folder, game):
    """Logs the room changes until the game closes."""
    names = room_names(os.path.join(folder, "assets", "game.unx"))
    with open(f"/proc/{pid}/mem", "rb", buffering=0) as mem:
        code = read(mem, GETTER, 8)
        if code[:4] != OPCODE:
            write("ERROR unknown version of the game: room not found")
            return
        address = struct.unpack("<I", code[4:])[0]
        last = None
        while game.poll() is None:
            room = struct.unpack("<i", read(mem, address, 4))[0]
            if room != last and 0 <= room < len(names):
                before = names[last] if last is not None else "-"
                write(f"ROOM {names[room]} | from={before}")
                last = room
            time.sleep(POLL)


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    LOG.parent.mkdir(parents=True, exist_ok=True)
    write(f"SESSION START | logger={VERSION}")
    game = subprocess.Popen(argv)
    while game.poll() is None:
        found = find_game(game.pid)
        if found:
            try:
                follow(*found, game)
            except (OSError, ValueError, struct.error) as e:
                # the game closing makes its memory unreadable: only report a failure while it runs
                if os.path.exists(f"/proc/{found[0]}/exe"):
                    write(f"ERROR {e}")
                    print(f"ludodex_speedrun_undertale: {e}", file=sys.stderr)
            break
        time.sleep(0.5)
    return game.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
