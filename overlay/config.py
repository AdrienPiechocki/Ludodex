"""config.py — réglages de l'overlay (JSON) et formats purs (sans GTK, testables).

Fichier : <dossier de données de Ludodex>/overlay.json. Chargement tolérant : un
fichier absent, illisible ou aux valeurs absurdes retombe sur les défauts, sans
jamais lever — l'overlay ne doit pas empêcher un jeu de se lancer."""
import copy, json, os, pathlib, tempfile

from core.platform import data_dir

WIDGETS = ("clock", "achievements", "tracked", "notes", "rewind", "speedrun")
# Widgets rattachés à un module de l'application : module désactivé → widget désactivé.
WIDGET_MODULES = {"achievements": "achievements", "tracked": "achievements",
                  "notes": "notes", "speedrun": "speedrun"}
LIST_FILTERS = ("all", "unlocked", "locked")
LIST_SORTS = ("origin", "recent", "progress", "points")
LIST_SOURCES = ("all", "log", "ra", "steam", "gog")
CLOCK_MODES = ("clock", "session", "stopwatch", "countdown")
CAPTURE_ON_ACH = ("none", "screenshot", "clip")
CAPTURE_SOURCES = ("monitor", "portal")
AUDIO_SOURCES = ("game", "desktop", "none")   # son du jeu seul (PipeWire), tout le bureau, aucun
RUN_VIDEO = ("off", "pb", "finished", "all")   # quels runs garder en vidéo
LIMIT_REPEAT_SEC = 600   # limite de session dépassée : rappel toutes les 10 min

# Raccourcis globaux : action → (déclencheur par défaut, identifiant au portail, description).
# '' = pas de raccourci. Le déclencheur suit l'écriture du portail : « CTRL+SHIFT+a », « SHIFT+F9 ».
SHORTCUTS = {
    "toggle": ("SHIFT+Tab", "toggle-overlay", "Toggle the Ludodex overlay"),
    "screenshot": ("SHIFT+F12", "rewind-screenshot", "Ludodex: screenshot"),
    "save_replay": ("SHIFT+F11", "rewind-save", "Ludodex: save the replay"),
    "split": ("SHIFT+F9", "speedrun-split", "Ludodex: start / split"),
    "pause": ("SHIFT+F8", "speedrun-pause", "Ludodex: pause the run"),
    "reset": ("SHIFT+F10", "speedrun-reset", "Ludodex: reset the run"),
    "undo": ("", "speedrun-undo", "Ludodex: undo the last split"),
    "skip": ("", "speedrun-skip", "Ludodex: skip the split"),
}
MODIFIERS = ("CTRL", "SHIFT", "ALT", "LOGO")
_MOD_LABELS = {"CTRL": "Ctrl", "SHIFT": "Shift", "ALT": "Alt", "LOGO": "Super"}
# touches utilisables seules ; les autres exigent Ctrl, Alt ou Super (ou Maj pour une touche non imprimable) :
# un raccourci global les retirerait à toutes les applications
_ALONE = {f"F{n}" for n in range(1, 25)} | {"Pause", "Print", "Scroll_Lock"}
_MODIFIER_KEYS = ("Shift", "Control", "Alt", "Super", "Meta", "Hyper", "ISO_Level", "Caps_Lock", "Num_Lock")

DEFAULTS = {
    "monitor": "",        # nom de sortie (ex. « DP-1 ») ; vide = celle que choisit le compositeur
    "dim": 0.35,          # assombrissement du fond quand l'overlay est ouvert
    "widgets": {
        # x, y : position en FRACTION de l'espace libre (0 = bord gauche/haut, 1 = bord droit/bas),
        # donc indépendante de la résolution et toujours à l'écran.
        "clock": {"enabled": True, "pinned": True, "x": 0.98, "y": 0.02, "opacity": 0.85,
                  "mode": "clock", "hour24": True, "seconds": False, "countdown_min": 30,
                  "size": 28,
                  # rappel de pause toutes les N min de session, limite de session (0 = aucune)
                  "reminder": False, "reminder_min": 60, "limit_min": 0},
        "achievements": {"enabled": True, "pinned": True, "x": 0.5, "y": 0.04, "opacity": 0.95,
                         "duration": 6,
                         # sous-menu « liste des succès » (overlay ouvert) : déplié ?, taille, filtre
                         "list_open": False, "width": 420, "height": 420, "size": 13, "filter": "all",
                         "sort": "origin", "source": "all",
                         "sound": False,    # son à chaque succès
                         "icons": True},    # vraies icônes (Steam, RetroAchievements, GOG), en cache local
        # succès suivis : ceux épinglés (📌) dans la liste ; aucun → les plus avancés si « auto »
        "tracked": {"enabled": True, "pinned": True, "x": 0.02, "y": 0.3, "opacity": 0.9,
                    "auto": True, "count": 3, "width": 300, "size": 13},
        "notes": {"enabled": True, "pinned": False, "x": 0.98, "y": 0.5, "opacity": 0.92,
                  "width": 380, "height": 320, "size": 13},
        # Rewind : tampon de replay (gpu-screen-recorder), captures, récap de la session précédente
        "rewind": {"enabled": True, "pinned": False, "x": 0.02, "y": 0.98, "opacity": 0.92,
                   "replay": True, "buffer_min": 5, "save_min": 2, "fps": 60, "audio_src": "game",
                   "bitrate": 10000, "capture": "monitor",
                   "on_achievement": "screenshot", "clip_sec": 30,
                   # commandes de la manette incrustées dans les vidéos (jamais à l'écran)
                   "show_inputs": False,
                   "recap": True, "recap_hours": 8},
        # Speedrun : chronomètre et splits ; n'apparaît que pour un jeu qui a une catégorie
        "speedrun": {"enabled": True, "pinned": True, "x": 0.02, "y": 0.08, "opacity": 0.92,
                     "width": 320, "size": 34, "rows": 8, "show_stats": True,
                     "video": "off"},     # enregistrer les runs en vidéo : off | pb | finished | all
    },
    "shortcuts": {action: spec[0] for action, spec in SHORTCUTS.items()},
    "tracked": {},        # {id du jeu (texte): [clés « source:id » des succès épinglés]}
}

LIMITS = {"opacity": (0.2, 1.0), "x": (0.0, 1.0), "y": (0.0, 1.0), "dim": (0.0, 0.8),
          "countdown_min": (1, 600), "size": (8, 120), "duration": (2, 30),
          "width": (200, 1200), "height": (120, 1000),
          "reminder_min": (5, 600), "limit_min": (0, 1440), "count": (1, 10),
          "buffer_min": (1, 30), "save_min": (1, 30), "fps": (15, 144), "bitrate": (2000, 100000),
          "clip_sec": (5, 120), "recap_hours": (0, 720), "rows": (3, 30)}


def config_path():
    return data_dir() / "overlay.json"


def _clean(key, value, default):
    """`value` ramené au type et aux bornes de `default` ; `default` si inutilisable."""
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        lo, hi = LIMITS.get(key, (value, value))
        value = min(max(value, lo), hi)
        return int(round(value)) if isinstance(default, int) else float(value)
    if isinstance(default, str):
        if not isinstance(value, str):
            return default
        allowed = {"mode": CLOCK_MODES, "filter": LIST_FILTERS, "sort": LIST_SORTS, "source": LIST_SOURCES,
                   "on_achievement": CAPTURE_ON_ACH, "capture": CAPTURE_SOURCES,
                   "audio_src": AUDIO_SOURCES, "video": RUN_VIDEO}.get(key)
        return value if allowed is None or value in allowed else default
    return default


def normalize(raw):
    """Configuration complète et valide à partir de n'importe quel JSON."""
    raw = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(DEFAULTS)
    for k in ("monitor", "dim"):
        out[k] = _clean(k, raw.get(k), DEFAULTS[k])
    given = raw.get("widgets") if isinstance(raw.get("widgets"), dict) else {}
    for name, defaults in DEFAULTS["widgets"].items():
        w = given.get(name) if isinstance(given.get(name), dict) else {}
        for k, d in defaults.items():
            out["widgets"][name][k] = _clean(k, w.get(k), d)
    out["shortcuts"] = clean_shortcuts(raw.get("shortcuts"))
    tracked = raw.get("tracked") if isinstance(raw.get("tracked"), dict) else {}
    out["tracked"] = {str(g): [k for k in keys if isinstance(k, str)][:50]
                      for g, keys in tracked.items() if isinstance(keys, list) and keys}
    return out


def load(path=None):
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            return normalize(json.load(f))
    except (OSError, ValueError):
        return normalize(None)


def save(cfg, path=None):
    """Écriture atomique (un plantage en cours d'écriture ne tronque pas le fichier)."""
    path = pathlib.Path(path or config_path())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".overlay-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


# ---------- raccourcis ----------
def make_trigger(key, mods=()):
    """Déclencheur à partir d'un nom de touche xkb (« F9 », « a », « Tab ») et de modificateurs ;
    '' si la combinaison ne peut pas servir de raccourci global."""
    if not key or "+" in key or " " in key or key.startswith(_MODIFIER_KEYS) or key == "Escape":
        return ""
    if key == "ISO_Left_Tab":           # ce que donne Maj+Tab
        key = "Tab"
    elif len(key) == 1:
        key = key.lower()
    held = [m for m in MODIFIERS if m in mods]
    strong = any(m != "SHIFT" for m in held)
    if not (strong or key in _ALONE or (held and len(key) > 1)):
        return ""
    return "+".join([*held, key])


def parse_trigger(text):
    """Déclencheur remis en forme (ordre des modificateurs), '' s'il est inutilisable."""
    if not isinstance(text, str):
        return ""
    *mods, key = text.split("+")
    mods = [m.upper() for m in mods]
    if any(m not in MODIFIERS for m in mods):
        return ""
    return make_trigger(key, mods)


def trigger_label(trigger):
    """« SHIFT+F9 » → « Shift+F9 » ; '' → ''."""
    if not trigger:
        return ""
    *mods, key = trigger.split("+")
    return "+".join([*(_MOD_LABELS.get(m, m) for m in mods), key.upper() if len(key) == 1 else key])


def clean_shortcuts(given):
    """{action: déclencheur} complet. Ouvrir l'overlay a toujours un raccourci ; deux actions ne
    partagent jamais le même (la première le garde)."""
    given = given if isinstance(given, dict) else {}
    out, used = {}, set()
    for action, (default, _id, _desc) in SHORTCUTS.items():
        value = given.get(action, default)
        trigger = "" if value == "" and action != "toggle" else parse_trigger(value) or default
        if trigger in used:
            trigger = ""
        used.add(trigger)
        out[action] = trigger
    return out


def portal_id(action, trigger):
    """Identifiant du raccourci au portail. Les compositeurs retiennent la première liaison d'un
    identifiant et ignorent ensuite la touche proposée : un raccourci modifié en prend un nouveau."""
    default, base, _desc = SHORTCUTS[action]
    if trigger == default:
        return base
    return base + "-" + trigger.lower().replace("+", "-")


# ---------- formats (sans locale : prévisibles, testables) ----------
def clock_text(now, hour24=True, seconds=False):
    """Heure de `now` (datetime) : « 14:05 », « 14:05:09 », « 2:05 PM »."""
    if hour24:
        return now.strftime("%H:%M:%S" if seconds else "%H:%M")
    h = now.hour % 12 or 12
    s = f"{h}:{now.minute:02d}" + (f":{now.second:02d}" if seconds else "")
    return s + (" PM" if now.hour >= 12 else " AM")


def duration_text(sec, seconds=True):
    """Durée en « h:mm:ss » (ou « mm:ss » sous l'heure) ; sans secondes : « h:mm »."""
    sec = max(0, int(sec))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    if not seconds:
        return f"{h}:{m:02d}"
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def due_alert(elapsed, every_min=0, limit_min=0):
    """Dernière échéance d'horloge atteinte après `elapsed` secondes de session :
    ("limit", k) au-delà de la limite (k augmente toutes les LIMIT_REPEAT_SEC), sinon
    ("break", n) au n-ième rappel de pause, sinon None. 0 = rappel / limite désactivés.
    L'appelant annonce une alerte quand la clé change."""
    elapsed = max(0, elapsed)
    if limit_min and elapsed >= limit_min * 60:
        return ("limit", int((elapsed - limit_min * 60) // LIMIT_REPEAT_SEC))
    if every_min and elapsed >= every_min * 60:
        return ("break", int(elapsed // (every_min * 60)))
    return None


def place(frac_x, frac_y, area_w, area_h, w, h):
    """Coin haut-gauche (px) d'un widget w×h : la fraction répartit l'espace libre,
    donc le widget ne sort jamais de l'écran (même si l'écran change de taille)."""
    return (round(min(max(frac_x, 0), 1) * max(0, area_w - w)),
            round(min(max(frac_y, 0), 1) * max(0, area_h - h)))


def fraction(px, py, area_w, area_h, w, h):
    """Réciproque de `place` : fractions (bornées à 0..1) d'une position en pixels."""
    fx = px / (area_w - w) if area_w > w else 0.0
    fy = py / (area_h - h) if area_h > h else 0.0
    return min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)
