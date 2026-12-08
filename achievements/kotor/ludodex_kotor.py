#!/usr/bin/env python3
"""LudodexLogger for Star Wars: Knights of the Old Republic — save reader.

KOTOR writes no log: this script reads your saves and writes what they contain into
ludodex-kotor.log, next to swkotor.exe, which Ludodex reads. It only reads the game files.

Put it next to swkotor.exe, then either
  - Steam launch options:  python3 ludodex_kotor.py %command%
    (it starts the game, refreshes the log every few seconds while you play and once more
    when the game closes), or
  - run it by hand after playing:  python3 ludodex_kotor.py [--game-dir <folder with swkotor.exe>]

The log is rewritten whole and holds the union of every save in saves/:
  LUDODEX KOTOR | logger=1.0.0 | saves=3
  QUEST tar_duelring = 99            journal entry (plot tag = state), from PARTYTABLE.res
  NPC 6 Mission = available          party members you can pick (PT_AVAIL_NPCS)
  GOLD 1520                          credits
  PAZAAK card=4 | count=2            side-deck cards owned
  PC level=12 | xp=… | goodevil=85   the player character (module.ifo of the save)
  GLOBAL Tar_Duel = 5                every global variable (GLOBALVARS.res)
  Movie 0=33                         the [Movies Shown] section of swkotor.ini
"""
import os
import pathlib
import struct
import subprocess
import sys
import time

VERSION = "1.0.0"
LOG_NAME = "ludodex-kotor.log"
NPCS = ["Bastila", "Canderous", "Carth", "HK-47", "Jolee", "Juhani", "Mission", "T3-M4", "Zaalbar"]
POLL = 5.0


# ---- GFF (BioWare Generic File Format) ----
def gff(b):
    (_sig, _ver, so, _sc, fo, _fc, lo, _lc, fdo, _fdc, fio, _fic, lio, _lic) = struct.unpack_from("<4s4s12I", b, 0)

    def label(i):
        return b[lo + 16 * i:lo + 16 * i + 16].rstrip(b"\0").decode("latin-1")

    def field(i):
        t, l, d = struct.unpack_from("<3I", b, fo + 12 * i)
        if t in (0, 1):
            v = d & 0xFF
        elif t == 2:
            v = d & 0xFFFF
        elif t == 3:
            v = struct.unpack("<h", struct.pack("<H", d & 0xFFFF))[0]
        elif t == 4:
            v = d
        elif t == 5:
            v = struct.unpack("<i", struct.pack("<I", d))[0]
        elif t == 6:
            v = struct.unpack_from("<Q", b, fdo + d)[0]
        elif t == 7:
            v = struct.unpack_from("<q", b, fdo + d)[0]
        elif t == 8:
            v = struct.unpack("<f", struct.pack("<I", d))[0]
        elif t == 9:
            v = struct.unpack_from("<d", b, fdo + d)[0]
        elif t == 10:
            n = struct.unpack_from("<I", b, fdo + d)[0]
            v = b[fdo + d + 4:fdo + d + 4 + n].decode("cp1252", "replace")
        elif t == 11:
            n = b[fdo + d]
            v = b[fdo + d + 1:fdo + d + 1 + n].decode("cp1252", "replace")
        elif t == 13:
            n = struct.unpack_from("<I", b, fdo + d)[0]
            v = b[fdo + d + 4:fdo + d + 4 + n]
        elif t == 14:
            v = struct_(d)
        elif t == 15:
            n = struct.unpack_from("<I", b, lio + d)[0]
            v = [struct_(x) for x in struct.unpack_from("<%dI" % n, b, lio + d + 4)]
        else:
            v = None                       # localized strings & co: not needed here
        return label(l), v

    def struct_(i):
        _t, d, c = struct.unpack_from("<3I", b, so + 12 * i)
        idxs = [d] if c == 1 else (struct.unpack_from("<%dI" % c, b, fio + d) if c else [])
        return dict(field(fi) for fi in idxs)

    return struct_(0)


# ---- ERF / SAV archives ----
def erf(b):
    """[(resref, type, bytes)] of an ERF/MOD/SAV archive."""
    _sig, _ver, _nlang, _lsize, n, _ol, okeys, ores = struct.unpack_from("<4s4s6I", b, 0)
    out = []
    for i in range(n):
        name, _rid, typ, _u = struct.unpack_from("<16sIHH", b, okeys + 24 * i)
        off, size = struct.unpack_from("<II", b, ores + 8 * i)
        out.append((name.rstrip(b"\0").decode("latin-1").lower(), typ, b[off:off + size]))
    return out


T_IFO, T_SAV = 2014, 2057


def find_pc(savegame):
    """The player creature (Mod_PlayerList[0]) of the most complete module.ifo in SAVEGAME.sav."""
    def walk(blob, depth=0):
        for _name, typ, data in erf(blob):
            if typ == T_IFO:
                try:
                    ifo = gff(data)
                except Exception:
                    continue
                players = ifo.get("Mod_PlayerList") or []
                if players:
                    yield players[0]
            elif typ == T_SAV and depth < 2:
                try:
                    yield from walk(data, depth + 1)
                except Exception:
                    continue
    best = None
    for pc in walk(savegame):
        if best is None or (pc.get("Experience") or 0) > (best.get("Experience") or 0):
            best = pc
    return best


def read_save(folder):
    lines = []
    p = folder / "PARTYTABLE.res"
    if p.exists():
        pt = gff(p.read_bytes())
        for e in pt.get("JNL_Entries") or []:
            tag, state = e.get("JNL_PlotID"), e.get("JNL_State")
            if tag:
                lines.append(f"QUEST {tag} = {state}")
        for i, npc in enumerate(pt.get("PT_AVAIL_NPCS") or []):
            if npc.get("PT_NPC_AVAIL"):
                lines.append(f"NPC {i} {NPCS[i] if i < len(NPCS) else '?'} = available")
        if pt.get("PT_GOLD") is not None:
            lines.append(f"GOLD {pt['PT_GOLD']}")
        for i, card in enumerate(pt.get("PT_PAZAAKCARDS") or []):
            n = card.get("PT_PAZAAKCOUNT") or 0
            if n:
                lines.append(f"PAZAAK card={i} | count={n}")
        if pt.get("PT_CHEAT_USED"):
            lines.append("CHEAT USED")
    p = folder / "GLOBALVARS.res"
    if p.exists():
        gv = gff(p.read_bytes())
        bools, bits = gv.get("CatBoolean") or [], gv.get("ValBoolean") or b""
        for i, c in enumerate(bools):
            if i // 8 < len(bits):
                lines.append(f"GLOBAL {c.get('Name')} = {(bits[i // 8] >> (7 - i % 8)) & 1}")
        nums, vals = gv.get("CatNumber") or [], gv.get("ValNumber") or b""
        for i, c in enumerate(nums):
            if i < len(vals):
                lines.append(f"GLOBAL {c.get('Name')} = {vals[i]}")
    p = folder / "SAVEGAME.sav"
    if p.exists():
        try:
            pc = find_pc(p.read_bytes())
        except Exception:
            pc = None
        if pc:
            classes = pc.get("ClassList") or []
            level = sum(c.get("ClassLevel") or 0 for c in classes)
            cls = "/".join(str(c.get("Class")) for c in classes)
            lines.append(f"PC level={level} | xp={pc.get('Experience', 0)} | goodevil={pc.get('GoodEvil', 50)} | classes={cls}")
    return lines


def movies(game_dir):
    ini = game_dir / "swkotor.ini"
    out, inside = [], False
    try:
        text = ini.read_text("latin-1")
    except OSError:
        return out
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            inside = s.lower() == "[movies shown]"
        elif inside and s:
            out.append(s)
    return out


def snapshot(game_dir):
    saves = game_dir / "saves"
    seen, lines, n = set(), [], 0
    folders = sorted((d for d in saves.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime) if saves.is_dir() else []
    for d in folders:
        try:
            got = read_save(d)
        except Exception as e:             # a save being written: next pass
            got = [f"ERROR {d.name}: {e}"]
        n += 1
        for line in got:
            if line not in seen:
                seen.add(line)
                lines.append(line)
    head = f"LUDODEX KOTOR | logger={VERSION} | saves={n}"
    return "\n".join([head] + movies(game_dir) + lines) + "\n"


def write(game_dir, last=None):
    try:
        text = snapshot(game_dir)
    except Exception as e:
        print(f"ludodex_kotor: {e}", file=sys.stderr)
        return last
    if text != last:
        tmp = game_dir / (LOG_NAME + ".tmp")
        tmp.write_text(text, "utf-8")
        os.replace(tmp, game_dir / LOG_NAME)
    return text


def main(argv):
    game_dir = pathlib.Path(__file__).resolve().parent
    if len(argv) >= 2 and argv[0] == "--game-dir":
        game_dir, argv = pathlib.Path(argv[1]).expanduser().resolve(), argv[2:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not (game_dir / "swkotor.exe").exists() and not (game_dir / "saves").exists():
        print(f"ludodex_kotor: no swkotor.exe in {game_dir} (use --game-dir)", file=sys.stderr)
    last = write(game_dir)
    if not argv:
        print(f"{game_dir / LOG_NAME} written")
        return 0
    game = subprocess.Popen(argv)              # launched as a wrapper: %command%
    while game.poll() is None:
        time.sleep(POLL)
        last = write(game_dir, last)
    time.sleep(1)
    write(game_dir, last)
    return game.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
