"""inputs.py — option « Afficher les commandes » du Rewind : les commandes de la manette incrustées
dans la vidéo enregistrée, jamais à l'écran.

On lit les manettes du noyau (`/dev/input/event*`), lisibles par l'utilisateur de la session ; le
clavier et la souris ne sont jamais ouverts. Les appuis restent en mémoire, le temps du tampon de
replay.

À l'enregistrement d'un extrait, `burn` traduit les appuis en sous-titres ASS que ffmpeg incruste
dans l'image (la vidéo est réencodée, le son copié).

Le décodage et la mise en page sont purs (testés) ; `Reader` lit les manettes dans un fil."""
import collections, fcntl, json, os, pathlib, select, struct, subprocess, threading, time

from . import rewind

EVENT = struct.Struct("llHHi")      # struct input_event : timeval, type, code, value
EV_KEY, EV_ABS = 1, 3
BTN_SOUTH = 0x130

BUTTONS = {
    0x130: "Ⓐ", 0x131: "Ⓑ", 0x133: "Ⓧ", 0x134: "Ⓨ", 0x136: "LB", 0x137: "RB", 0x138: "LT", 0x139: "RT",
    0x13a: "Select", 0x13b: "Start", 0x13c: "Guide", 0x13d: "L3", 0x13e: "R3",
    0x220: "D-pad ↑", 0x221: "D-pad ↓", 0x222: "D-pad ←", 0x223: "D-pad →",
}
# axes de manette -> (libellé en négatif, libellé en positif)
HATS = {16: ("D-pad ←", "D-pad →"), 17: ("D-pad ↑", "D-pad ↓")}
STICKS = {0: ("L ←", "L →"), 1: ("L ↑", "L ↓"), 3: ("R ←", "R →"), 4: ("R ↑", "R ↓")}
TRIGGERS = {2: "LT", 5: "RT"}
STICK_ON, TRIGGER_ON = 0.5, 0.25      # course à partir de laquelle un stick / une gâchette compte

MIN_SHOWN = 0.2       # un appui très bref reste lisible


# ---------- décodage (pur) ----------
def has_bit(caps, bit):
    """`caps` : fichier sysfs `capabilities/key` (mots hexadécimaux, poids fort en premier)."""
    words = caps.split()
    size = struct.calcsize("l") * 8
    i, b = divmod(bit, size)
    return i < len(words) and bool(int(words[-1 - i], 16) >> b & 1)


def is_gamepad(caps):
    return has_bit(caps, BTN_SOUTH)


def decode(etype, code, value, ranges=None):
    """Événement d'une manette -> [(commande, enfoncée ?)]. `ranges` : {axe: (min, max)}."""
    if etype == EV_KEY:
        return [(BUTTONS[code], bool(value))] if code in BUTTONS and value != 2 else []
    if etype != EV_ABS:
        return []
    if code in HATS:
        neg, pos = HATS[code]
        return [(neg, value < 0), (pos, value > 0)]
    lo, hi = (ranges or {}).get(code, (0, 0))
    if hi <= lo:
        return []
    if code in TRIGGERS:
        return [(TRIGGERS[code], (value - lo) / (hi - lo) > TRIGGER_ON)]
    if code in STICKS:
        pos_ratio = (value - lo) / (hi - lo) * 2 - 1
        neg, pos = STICKS[code]
        return [(neg, pos_ratio < -STICK_ON), (pos, pos_ratio > STICK_ON)]
    return []


class History:
    """Appuis récents (en mémoire seulement) : de quoi reconstituer les `keep` dernières secondes."""

    def __init__(self, keep):
        self.keep = keep
        self.events = collections.deque()     # (instant, périphérique, jeton, enfoncé)
        self.base = {}                        # {(périphérique, jeton): instant} déjà enfoncés avant
        self.held = set()
        self._lock = threading.Lock()

    def add(self, t, dev, token, down):
        with self._lock:
            key = (dev, token)
            if down != (key in self.held):
                self.held.symmetric_difference_update((key,))
                self.events.append((t, dev, token, down))
            while self.events and self.events[0][0] < t - self.keep:
                at, d, tok, was_down = self.events.popleft()
                if was_down:
                    self.base[(d, tok)] = at
                else:
                    self.base.pop((d, tok), None)

    def release_all(self, t, dev=None):
        """Relâche tout (saisie suspendue, périphérique débranché)."""
        for d, token in list(self.held):
            if dev is None or d == dev:
                self.add(t, d, token, False)

    def snapshot(self):
        with self._lock:
            return [(at, d, tok, True) for (d, tok), at in self.base.items()] + list(self.events)


def segments(events, start, end):
    """Découpe [start, end] en plages [(début, fin, [jetons enfoncés])], en secondes depuis `start`.
    Les plages sans rien d'enfoncé sont omises."""
    spans, opened = [], {}
    for t, dev, token, down in sorted(events, key=lambda e: e[0]):
        if down:
            opened.setdefault((dev, token), t)
        elif (dev, token) in opened:
            t0 = opened.pop((dev, token))
            spans.append((t0, max(t, t0 + MIN_SHOWN), token))
    spans += [(t0, end, token) for (_dev, token), t0 in opened.items()]
    edges = []
    for t0, t1, token in spans:
        t0, t1 = max(t0, start), min(t1, end)
        if t1 > t0:
            edges += [(t0 - start, 1, token), (t1 - start, -1, token)]
    edges.sort(key=lambda e: (e[0], e[1]))
    out, active, last = [], {}, 0.0
    for t, step, token in edges:
        if t > last and active:
            shown = list(active)
            if out and out[-1][1] == last and out[-1][2] == shown:
                out[-1] = (out[-1][0], t, shown)
            else:
                out.append((last, t, shown))
        last = t
        active[token] = active.get(token, 0) + step
        if active[token] <= 0:
            del active[token]
    return out


def _ass_time(sec):
    cs = max(0, int(round(sec * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_script(segs, width, height):
    """Sous-titres ASS : les commandes enfoncées, en bas au centre, chacune sur son cartouche."""
    size, margin = max(12, round(height / 27)), round(height / 18)
    head = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\n"
            f"PlayResX: {width}\nPlayResY: {height}\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, "
            "Bold, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV\n"
            f"Style: Inputs,DejaVu Sans,{size},&H00FFFFFF,&H50101010,&H50101010,-1,3,{max(2, size // 4)},0,2,"
            f"{margin},{margin},{margin}\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Text\n")
    lines = []
    for t0, t1, tokens in segs:
        # l'espace entre deux cartouches est transparent (contour et texte)
        gap = r"{\alpha&HFF&}\h\h\h{\alpha&H00&\3a&H50&\4a&H50&}"
        text = gap.join(rf"\h{n}\h".replace(" ", r"\h") for n in dict.fromkeys(tokens))   # deux manettes : une fois
        lines.append(f"Dialogue: 0,{_ass_time(t0)},{_ass_time(t1)},Inputs,{text}")
    return head + "\n".join(lines) + "\n"


# ---------- incrustation ----------
def burn(video, events, end, bitrate, workdir):
    """Incruste dans `video` les appuis de `events` ; `end` : instant (monotone) de la dernière image.
    La vidéo est remplacée. Rend None, ou le message d'erreur (la vidéo d'origine est alors intacte)."""
    video, workdir = pathlib.Path(video), pathlib.Path(workdir)
    script = workdir / f"inputs-{os.getpid()}-{time.monotonic_ns()}.ass"
    out = video.with_name(f".{script.stem}.mp4")
    try:
        r = subprocess.run(rewind._host(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                         "stream=width,height:format=duration", "-of", "json", str(video)]),
                           capture_output=True, text=True, timeout=60)
        info = json.loads(r.stdout or "{}")
        width, height = info["streams"][0]["width"], info["streams"][0]["height"]
        duration = float(info["format"]["duration"])
        segs = segments(events, end - duration, end)
        if not segs:
            return None                      # rien d'appuyé : la vidéo reste telle quelle
        workdir.mkdir(parents=True, exist_ok=True)
        script.write_text(ass_script(segs, width, height), encoding="utf-8")
        # `env -C` : le filtre reçoit un nom simple, sans échappement du chemin
        argv = ["env", "-C", str(workdir), "nice", "ffmpeg", "-v", "error", "-y", "-i", str(video),
                "-vf", f"ass={script.name}", "-c:v", "libx264", "-preset", "veryfast",
                "-b:v", f"{int(bitrate)}k", "-pix_fmt", "yuv420p", "-c:a", "copy",
                "-movflags", "+faststart", str(out)]
        r = subprocess.run(rewind._host(argv), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=max(300, duration * 4))
        if r.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
            lines = r.stderr.strip().splitlines()
            return lines[-1][:200] if lines else f"ffmpeg: exit {r.returncode}"
        os.replace(out, video)
        return None
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as e:
        return f"ffmpeg: {e}"[:200]
    finally:
        for f in (script, out):
            try:
                f.unlink()
            except OSError:
                pass


# ---------- lecture des périphériques ----------
def _abs_range(fd, axis):
    """(min, max) d'un axe (ioctl EVIOCGABS), (0, 0) si absent."""
    try:
        raw = fcntl.ioctl(fd, (2 << 30) | (24 << 16) | (ord("E") << 8) | (0x40 + axis), bytes(24))
    except OSError:
        return 0, 0
    _value, lo, hi = struct.unpack("iii", raw[:12])
    return lo, hi


class Reader:
    """Lit les manettes dans un fil et remplit `history`. `paused` : rien n'est retenu (overlay
    ouvert, jeu pas au premier plan)."""
    RESCAN_SEC = 3

    def __init__(self, keep, sysfs="/sys/class/input", devdir="/dev/input"):
        self.history = History(keep)
        self.sysfs, self.devdir = pathlib.Path(sysfs), pathlib.Path(devdir)
        self.paused = False
        self._stop = threading.Event()
        self._devices = {}                    # fd -> (nom, plages des axes)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def pause(self, on):
        if on and not self.paused:
            self.paused = True
            self.history.release_all(time.monotonic())
        elif not on:
            self.paused = False

    def _scan(self):
        known = {name for name, _ranges in self._devices.values()}
        for entry in self.sysfs.glob("event*"):
            if entry.name in known:
                continue
            try:
                if not is_gamepad((entry / "device/capabilities/key").read_text()):
                    continue
                fd = os.open(self.devdir / entry.name, os.O_RDONLY | os.O_NONBLOCK)
            except (OSError, ValueError):
                continue
            self._devices[fd] = (entry.name, {a: _abs_range(fd, a) for a in (*STICKS, *TRIGGERS)})

    def _drop(self, fd):
        name = self._devices.pop(fd)[0]
        self.history.release_all(time.monotonic(), name)
        os.close(fd)

    def _run(self):
        next_scan = 0.0
        try:
            while not self._stop.is_set():
                if time.monotonic() >= next_scan:
                    self._scan()
                    next_scan = time.monotonic() + self.RESCAN_SEC
                if not self._devices:
                    self._stop.wait(0.5)
                    continue
                ready, _, _ = select.select(list(self._devices), [], [], 0.5)
                for fd in ready:
                    try:
                        data = os.read(fd, EVENT.size * 64)
                    except BlockingIOError:
                        continue
                    except OSError:           # débranché
                        self._drop(fd)
                        continue
                    if not data:
                        self._drop(fd)
                        continue
                    self.feed(fd, data)
        finally:
            for fd in list(self._devices):
                self._drop(fd)

    def feed(self, fd, data):
        name, ranges = self._devices[fd]
        now = time.monotonic()
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _s, _us, etype, code, value = EVENT.unpack_from(data, off)
            for token, down in decode(etype, code, value, ranges):
                if not self.paused:
                    self.history.add(now, name, token, down)
