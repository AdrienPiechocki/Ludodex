#!/usr/bin/env python3
"""LudodexLogger for Arx Fatalis (Arx Libertatis) — patch generator.

Reads the quest scripts from YOUR copy of the game (data.pak / data2.pak) and writes patched
copies into the Arx Libertatis user folder (~/.local/share/arx/graph/…), which Arx Libertatis
loads instead of the packed ones. Nothing of the game is shipped with this script.

Each `QUEST [key]` command in a script also sets the global `#ldxq_<key>` to 1 and dumps the
global variables (SHOWGLOBALS) into arx.log, which Ludodex reads; so do a few story variables
when they change and the end of the game (`#ldx_end`). The player script also dumps them when
a game is loaded and every 5 minutes, and keeps a few counters of its own: `#ldx_level` (levels
gained), `#ldx_runes` (runes learnt) and `#ldx_gold` (gold carried).

    python3 ludodex_arx_patch.py "<folder with data.pak>" [--user-dir ~/.local/share/arx]
    python3 ludodex_arx_patch.py --remove [--user-dir …]
"""
import argparse
import pathlib
import re
import struct
import sys

PAK_KEY = (b"AVQF3FCKE50GRIAYXJP2AMEYO5QGA0JGIIH2NHBTVOA1VOGGU5H3GSSIARKPRQPQKKYEOIAQG1XRX0J4F5OEAEFI4DD3LL"
           b"45VJTVOA1VOGGUKE50GRIAYX")
VERSION = "1.1.0"
MARKER = "// LUDODEX PATCH"
PLAYER = "graph/obj3d/interactive/player/player.asl"


# ---- PKWARE DCL "implode" decompression (port of Mark Adler's blast.c) ----
class _Bits:
    def __init__(self, data):
        self.data, self.pos, self.buf, self.cnt = data, 0, 0, 0

    def bits(self, need):
        val, cnt = self.buf, self.cnt
        while cnt < need:
            if self.pos >= len(self.data):
                raise ValueError("truncated input")
            val |= self.data[self.pos] << cnt
            self.pos += 1
            cnt += 8
        self.buf, self.cnt = val >> need, cnt - need
        return val & ((1 << need) - 1)


def _construct(rep):
    lengths = []
    for b in rep:
        lengths += [b & 15] * ((b >> 4) + 1)
    count = [0] * 14
    for ln in lengths:
        count[ln] += 1
    offs = [0] * 14
    for ln in range(1, 13):
        offs[ln + 1] = offs[ln] + count[ln]
    symbol = [0] * len(lengths)
    for sym, ln in enumerate(lengths):
        if ln:
            symbol[offs[ln]] = sym
            offs[ln] += 1
    return count, symbol


def _decode(s, h):
    count, symbol = h
    code = first = index = 0
    for ln in range(1, 14):
        code |= s.bits(1) ^ 1          # codes are stored bit-inverted
        c = count[ln]
        if code < first + c:
            return symbol[index + (code - first)]
        index += c
        first = (first + c) << 1
        code <<= 1
    raise ValueError("ran out of codes")


_LITCODE = _construct(bytes([11, 124, 8, 7, 28, 7, 188, 13, 76, 4, 10, 8, 12, 10, 12, 10, 8, 23, 8, 9, 7, 6, 7, 8, 7, 6,
                             55, 8, 23, 24, 12, 11, 7, 9, 11, 12, 6, 7, 22, 5, 7, 24, 6, 11, 9, 6, 7, 22, 7, 11, 38, 7,
                             9, 8, 25, 11, 8, 11, 9, 12, 8, 12, 5, 38, 5, 38, 5, 11, 7, 5, 6, 21, 6, 10, 53, 8, 7, 24,
                             10, 27, 44, 253, 253, 253, 252, 252, 252, 13, 12, 45, 12, 45, 12, 61, 12, 45, 44, 173]))
_LENCODE = _construct(bytes([2, 35, 36, 53, 38, 23]))
_DISTCODE = _construct(bytes([2, 20, 53, 230, 247, 151, 248]))
_BASE = [3, 2, 4, 5, 6, 7, 8, 9, 10, 12, 16, 24, 40, 72, 136, 264]
_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8]


def blast(data):
    s = _Bits(data)
    lit, dictbits = s.bits(8), s.bits(8)
    if lit > 1 or not 4 <= dictbits <= 6:
        raise ValueError("bad implode header")
    out = bytearray()
    while True:
        if s.bits(1):
            sym = _decode(s, _LENCODE)
            length = _BASE[sym] + s.bits(_EXTRA[sym])
            if length == 519:
                return bytes(out)
            sym = 2 if length == 2 else dictbits
            dist = (_decode(s, _DISTCODE) << sym) + s.bits(sym) + 1
            if dist > len(out):
                raise ValueError("distance too far")
            for _ in range(length):
                out.append(out[-dist])
        else:
            out.append(_decode(s, _LITCODE) if lit else s.bits(8))


# ---- .pak archives ----
def read_pak(path):
    """{lowercase path: bytes} of every .asl script in an Arx .pak archive."""
    raw = pathlib.Path(path).read_bytes()
    fat_off = struct.unpack_from("<I", raw, 0)[0]
    fat_size = struct.unpack_from("<I", raw, fat_off)[0]
    fat = bytearray(raw[fat_off + 4:fat_off + 4 + fat_size])
    plain = bytes(b ^ PAK_KEY[i % len(PAK_KEY)] for i, b in enumerate(fat))
    fat = plain if plain[:1].isascii() and b"\0" in plain[:256] else bytes(fat)
    pos, out = 0, {}

    def cstr():
        nonlocal pos
        end = fat.index(b"\0", pos)
        s = fat[pos:end].decode("latin-1")
        pos = end + 1
        return s

    while pos < len(fat):
        d = cstr().replace("\\", "/")
        (n,) = struct.unpack_from("<I", fat, pos)
        pos += 4
        for _ in range(n):
            name = cstr()
            off, flags, usize, size = struct.unpack_from("<4I", fat, pos)
            pos += 16
            if not name.lower().endswith(".asl"):
                continue
            blob = raw[off:off + size]
            if flags & 1 and size:
                blob = blast(blob)
            out[(d + name).lower()] = blob
    return out


QUEST_RX = re.compile(rb"(?i)\bquest\s+\[([a-z0-9_]+)\]")
END_RX = re.compile(rb"(?i)(?<![a-z0-9_/])endgame\b")
# story globals worth a dump as soon as they change
WATCH = ("iserbius_dead", "krahoz_free", "alia_free", "treasure_gob_found", "statue_destroyed",
         "assassin_killed", "dragon_egg", "weapon_enchanted", "superweapon", "helped_kultar",
         # 1.1.0: side events and fates, some of them short-lived (garlic, drunk, amulet)
         "drunk", "garlic_eaten", "lordpoisoned", "poison_bacao", "troll_amulet", "amulet_identified",
         "king_dead", "alotar_dead", "ortiern_dead", "tafiok_dead", "rinco_dead", "calpale_dead",
         "guitar_player_dead", "zalnashh_dead", "snake_dead", "alia_dead", "gob_jail_dead",
         "kingdom_enemy", "dissident_enemy", "carlo_in_jail", "shield_elder_retrieved", "mirrors",
         "secret_passage_temple", "gingle_played", "player_knows_ylsides", "falan_key")
WATCH_RX = re.compile(rb"(?i)\b(?:set|inc|dec)\s+#(" + "|".join(WATCH).encode() + rb")\s+-?\d+(?![\w.])")
RUNE_RX = re.compile(rb"(?i)\brune\s+-a\s+~\xa3rune_name~")


def patch_script(text):
    # each patch is wrapped in a block: after an IF without braces only the next command is
    # conditional, so the extra commands must stay inside it.
    def quest(m):
        key = m.group(1).decode("ascii").lower()
        return b"{ " + m.group(0) + f" SET #ldxq_{key} 1 SHOWGLOBALS }}".encode("ascii")
    text = QUEST_RX.sub(quest, text)
    def watch(m):
        # a command run later by a timer on the same line (TIMERx 1 60 SET #a 0) stays untouched
        line = text[text.rfind(b"\n", 0, m.start()) + 1:m.start()]
        if re.search(rb"(?i)\btimer", line):
            return m.group(0)
        return b"{ " + m.group(0) + b" SHOWGLOBALS }"
    text = WATCH_RX.sub(watch, text)
    text = RUNE_RX.sub(lambda m: b"{ " + m.group(0) + b" INC #ldx_runes 1 SHOWGLOBALS }", text)
    return END_RX.sub(lambda m: b"{ SET #ldx_end 1 SHOWGLOBALS " + m.group(0) + b" }", text)


def needs_patch(text):
    return bool(QUEST_RX.search(text) or WATCH_RX.search(text) or END_RX.search(text) or RUNE_RX.search(text))


def patch_player(text):
    text = patch_script(text)
    hook = b"\r\nON LDXTICK {\r\n SET #ldx_gold ^player_gold\r\n SHOWGLOBALS\r\n ACCEPT\r\n}\r\n"
    text = re.sub(rb"(?i)(ON\s+GAME_READY\s*\{)",
                  b'\\1\r\n TIMERldx 0 300 SENDEVENT LDXTICK PLAYER ""\r\n SET #ldx_gold ^player_gold\r\n SHOWGLOBALS',
                  text, count=1)
    text = re.sub(rb"(?i)(ON\s+LEVEL_UP\s*\{)", b"\\1\r\n INC #ldx_level 1\r\n SHOWGLOBALS", text, count=1)
    return text + hook


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("game_dir", nargs="?", help="folder that contains data.pak and data2.pak")
    ap.add_argument("--user-dir", default=str(pathlib.Path.home() / ".local/share/arx"))
    ap.add_argument("--remove", action="store_true", help="delete the files written by this script")
    args = ap.parse_args()
    user = pathlib.Path(args.user_dir).expanduser()
    if args.remove:
        n = 0
        for p in (user / "graph").rglob("*.asl"):
            if MARKER.encode() in p.read_bytes()[:64]:
                p.unlink()
                n += 1
        print(f"{n} patched script(s) removed from {user}")
        return 0
    if not args.game_dir:
        ap.error("give the game folder (with data.pak)")
    game = pathlib.Path(args.game_dir).expanduser()
    scripts = {}
    for name in ("data.pak", "data2.pak"):      # data2 (patch 1.21) overrides data
        pak = next((p for p in game.iterdir() if p.name.lower() == name), None)
        if pak:
            scripts.update(read_pak(pak))
    if PLAYER not in scripts:
        print(f"player script not found in {game}: is it the folder with data.pak / data2.pak?", file=sys.stderr)
        return 1
    written = 0
    for path, text in scripts.items():
        if path == PLAYER:
            new = patch_player(text)
        elif needs_patch(text):
            new = patch_script(text)
        else:
            continue
        dest = user / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(MARKER.encode() + b"\r\n" + new)
        written += 1
    print(f"LudodexLogger {VERSION}: {written} script(s) written to {user / 'graph'}; arx.log: {user / 'arx.log'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
