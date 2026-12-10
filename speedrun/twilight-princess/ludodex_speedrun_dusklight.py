#!/usr/bin/env python3
"""Ludodex speedrun logger for Twilight Princess on Dusklight (Linux).

This launcher starts Dusklight, reads the current stage in its memory and writes a line at each
change to ~/.local/share/TwilitRealm/Dusklight/ludodex-speedrun.log.
It only reads: neither the game files nor its memory are changed.

Launch command:  python3 /path/to/ludodex_speedrun_dusklight.py /path/to/Dusklight.AppImage

  SESSION START | logger=1.0.0
  STAGE F_SP108 | point=21 | room=1 | from=F_SP102
"""
import os
import pathlib
import re
import struct
import subprocess
import sys
import time

VERSION = "1.0.0"
LOG = pathlib.Path.home() / ".local/share/TwilitRealm/Dusklight/ludodex-speedrun.log"
POLL = 0.02
# the game's function that returns the address of the current stage: its name (8 bytes), the
# entry point (int16) and the room (int8). Found by name, so updates of Dusklight keep working.
ACCESSOR = b"_Z26dComIfGp_getStartStageNamev"


def symbol(path, name):
    """(address, size) of a symbol in the .symtab of a 64-bit ELF file."""
    with open(path, "rb") as f:
        head = f.read(64)
        if head[:5] != b"\x7fELF\x02":
            raise ValueError(f"{path}: not a 64-bit ELF file")
        shoff = struct.unpack_from("<Q", head, 40)[0]
        entsize, count = struct.unpack_from("<HH", head, 58)
        f.seek(shoff)
        table = f.read(entsize * count)
        sections = [struct.unpack_from("<IIQQQQIIQQ", table, i * entsize) for i in range(count)]
        for s in sections:
            if s[1] != 2:                                   # SHT_SYMTAB
                continue
            f.seek(sections[s[6]][4])
            strings = f.read(sections[s[6]][5])
            at = strings.find(name + b"\0")
            f.seek(s[4])
            symbols = f.read(s[5])
            for index, _info, _other, _section, value, size in struct.iter_unpack("<IBBHQQ", symbols):
                if at >= 0 and strings.startswith(name + b"\0", index):
                    return value, size
    raise ValueError(f"{path}: symbol {name.decode()} not found")


def stage_offset(path):
    """Address of the current stage, relative to where the program is loaded."""
    address, size = symbol(path, ACCESSOR)
    with open(path, "rb") as f:
        head = f.read(64)
        phoff = struct.unpack_from("<Q", head, 32)[0]
        entsize, count = struct.unpack_from("<HH", head, 54)
        for i in range(count):
            f.seek(phoff + i * entsize)
            kind, _flags, offset, vaddr, _paddr, filesize = struct.unpack("<IIQQQQ", f.read(40))
            if kind == 1 and vaddr <= address < vaddr + filesize:
                f.seek(offset + address - vaddr)
                code = f.read(size or 32)
                break
        else:
            raise ValueError("stage function outside the program")
    at = code.find(b"\x48\x8d\x05")                         # lea rax, [rip + displacement]
    if at < 0:
        raise ValueError("unknown version of Dusklight: stage not found")
    return address + at + 7 + struct.unpack_from("<i", code, at + 3)[0]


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
        if os.path.basename(exe) == "dusklight":
            return pid, exe
    return None


def load_address(pid, exe):
    for line in pathlib.Path(f"/proc/{pid}/maps").read_text().splitlines():
        parts = line.split(maxsplit=5)
        if len(parts) == 6 and parts[5] == exe and int(parts[2], 16) == 0:
            return int(parts[0].split("-")[0], 16)
    raise ValueError("Dusklight not found in its own memory map")


def write(line):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {line}\n")


def follow(pid, exe, game):
    """Logs the stage changes until the game closes."""
    # /proc/<pid>/exe also works while the AppImage is the only way to reach the file
    address = load_address(pid, exe) + stage_offset(f"/proc/{pid}/exe")
    last = "-"
    with open(f"/proc/{pid}/mem", "rb", buffering=0) as mem:
        while game.poll() is None:
            mem.seek(address)
            raw, point, room = struct.unpack("<8shb", mem.read(11))
            name = raw.split(b"\0")[0].decode("latin-1")
            if name != last and re.fullmatch(r"[A-Za-z0-9_]{3,8}", name):
                write(f"STAGE {name} | point={point} | room={room} | from={last}")
                last = name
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
            time.sleep(0.5)                                 # let the program finish loading
            try:
                follow(*found, game)
            except (OSError, ValueError, struct.error) as e:
                # the game closing makes its memory unreadable: only report a failure while it runs
                if game.poll() is None:
                    write(f"ERROR {e}")
                    print(f"ludodex_speedrun_dusklight: {e}", file=sys.stderr)
            break
        time.sleep(0.5)
    return game.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
