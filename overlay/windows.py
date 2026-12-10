"""windows.py — suivi de la fenêtre du jeu : son état « réduite » (l'overlay se cache avec elle).

Wayland n'offre à un client AUCUN moyen de voir les fenêtres des autres : chaque
compositeur s'interroge à sa façon. Trois sont pris en charge :

  * CyberRealm : `cyberrealm-exec windows` (sondage) ;
  * Hyprland   : `hyprctl clients -j` (sondage) ;
  * KDE/KWin   : un script KWin chargé par D-Bus, qui POUSSE l'état à l'overlay
                 (méthode `Update` de io.github.AdrienPiechocki.Ludodex.Overlay.Windows).

Là où le suivi marche, l'overlay ne se montre que sur la fenêtre du jeu : il reste caché tant
qu'elle n'est pas trouvée. Ailleurs (sway, GNOME…), rien n'est suivi : l'overlay est toujours là,
sur tout l'écran.

La fenêtre du jeu est reconnue par son PID (le processus lancé par Ludodex, ses
descendants, et les processus que `core.launch.motifs_jeu` rattache au jeu), à défaut
par le nom du jeu dans le titre ou l'app_id. Le calcul est pur (testable sans GTK)."""
import json, os, pathlib, re, shlex, shutil, time
from collections import namedtuple

from core import platform

Win = namedtuple("Win", "pid title app_id width height minimized active x y covered wid", defaults=(None, None, False, None))
# x, y : coin haut-gauche de la fenêtre dans l'espace global des sorties (None = inconnu)

BUS_PATH = "/io/github/AdrienPiechocki/Ludodex/Overlay/Windows"
BUS_IFACE = "io.github.AdrienPiechocki.Ludodex.Overlay.Windows"
KWIN_SCRIPT = "ludodex-overlay-windows"
# app_id (en minuscules) des lanceurs et de Ludodex : leurs fenêtres ne sont jamais celle du jeu.
# Les jeux lancés par Steam portent un autre app_id (« steam_app_<id> » sous Proton).
NOT_GAMES = frozenset((
    "steam", "steamwebhelper", "com.valvesoftware.steam",
    "heroic", "com.heroicgameslauncher.hgl",
    "lutris", "net.lutris.lutris",
    "itch", "io.itch.itch",
    "io.github.adrienpiechocki.ludodex",
))


# ---------------------------------------------------------------- calcul pur
def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def parse_cyberrealm(text):
    """Sortie de `cyberrealm-exec windows` (tableau JSON) -> [Win]."""
    return [Win(_int(w.get("pid")), str(w.get("title") or ""), str(w.get("app_id") or ""),
                _int(w.get("width")), _int(w.get("height")), bool(w.get("hidden")), False,
                _opt_int(w.get("x")), _opt_int(w.get("y")),     # x, y : seulement en mode focus
                bool(w.get("covered")), _opt_int(w.get("wid")))     # wid : identifiant côté CyberRealm
            for w in _array(text)]


HYPR_SEP = "@@LUDODEX@@"


def parse_hyprland(text):
    """Sortie de `hyprctl clients -j`, suivie de HYPR_SEP et de `hyprctl monitors -j`, -> [Win].

    Hyprland n'a pas de « réduire » : une fenêtre envoyée dans un workspace spécial (scratchpad) ou
    cachée est traitée comme réduite. « Recouverte » : hors du workspace affiché de son écran, ou
    chevauchée (> 2 %) par une fenêtre d'un autre processus du même workspace focalisée plus
    récemment (l'historique du focus tient lieu d'ordre d'empilement : une fenêtre flottante
    focalisée passe devant)."""
    clients, _, mons = text.partition(HYPR_SEP)
    shown = {(m.get("activeWorkspace") or {}).get("id") for m in _array(mons)} - {None}
    items = []
    for w in _array(clients):
        if not w.get("mapped", True):
            continue
        size = w.get("size") or [0, 0]
        at = w.get("at") or [None, None]
        ws = w.get("workspace") or {}
        hist = w.get("focusHistoryID")
        items.append(dict(
            pid=_int(w.get("pid")), title=str(w.get("title") or ""), app_id=str(w.get("class") or ""),
            width=_int(size[0]), height=_int(size[1]), x=_opt_int(at[0]), y=_opt_int(at[1]),
            hidden=bool(w.get("hidden")) or str(ws.get("name") or "").startswith("special"),
            active=hist == 0, ws=ws.get("id"), rank=hist if isinstance(hist, int) and hist >= 0 else 10**6))
    out = []
    for w in items:
        covered = bool(shown) and w["ws"] not in shown
        if not covered and w["x"] is not None:
            for o in items:
                if (o is not w and o["ws"] == w["ws"] and not o["hidden"] and o["pid"] != w["pid"]
                        and o["rank"] < w["rank"] and o["x"] is not None
                        and _overlap_pct(w, o) > 2):
                    covered = True
                    break
        out.append(Win(w["pid"], w["title"], w["app_id"], w["width"], w["height"], w["hidden"],
                       w["active"], w["x"], w["y"], covered))
    return out


def _overlap_pct(a, b):
    """Part (en %) de la surface de la fenêtre `a` cachée par `b` (dicts x, y, width, height)."""
    w = min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"])
    h = min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"])
    area = a["width"] * a["height"]
    return 100.0 * w * h / area if w > 0 and h > 0 and area > 0 else 0.0


def parse_kwin(text):
    """Tableau JSON poussé par le script KWin -> [Win]."""
    return [Win(_int(w.get("pid")), str(w.get("title") or ""), str(w.get("app_id") or ""),
                _int(w.get("width")), _int(w.get("height")), bool(w.get("minimized")),
                bool(w.get("active")), _opt_int(w.get("x")), _opt_int(w.get("y")), bool(w.get("covered")))
            for w in _array(text)]


def _opt_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def confine(win, monitors, tol=4):
    """Où poser l'overlay pour qu'il reste dans la fenêtre du jeu.

    `monitors` : [(x, y, w, h)] des sorties (espace global). Renvoie (index de la sortie qui
    contient le centre de la fenêtre, (gauche, haut, droite, bas)) : les marges, depuis les bords
    de cette sortie, d'une surface ancrée aux quatre bords. None si la position est inconnue
    (CyberRealm, sway…) : l'overlay couvre alors toute la sortie. Une fenêtre qui couvre la
    sortie (plein écran) donne des marges nulles ; une fenêtre qui déborde est rognée."""
    if win is None or win.x is None or win.y is None or win.width <= 0 or win.height <= 0:
        return None
    cx, cy = win.x + win.width / 2, win.y + win.height / 2
    best = None
    for i, (mx, my, mw, mh) in enumerate(monitors):
        if mx <= cx < mx + mw and my <= cy < my + mh:
            best = i
            break
    if best is None:
        return None
    mx, my, mw, mh = monitors[best]
    left, top = max(0, win.x - mx), max(0, win.y - my)
    right, bottom = max(0, mx + mw - (win.x + win.width)), max(0, my + mh - (win.y + win.height))
    m = [left, top, right, bottom]
    if left + right >= mw or top + bottom >= mh:
        return None
    return best, tuple(0 if v <= tol else v for v in m)


def _array(text):
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    return [w for w in data if isinstance(w, dict)] if isinstance(data, list) else []


def descendants(root, children):
    """`root` et tous ses descendants, d'après la table {pid: [enfants]}."""
    seen, todo = set(), [root]
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        todo.extend(children.get(p, ()))
    return seen


def process_children():
    """{ppid: [pid]} lu dans /proc (vide si illisible)."""
    out = {}
    try:
        entries = [e for e in os.listdir("/proc") if e.isdigit()]
    except OSError:
        return out
    for e in entries:
        try:
            stat = pathlib.Path(f"/proc/{e}/stat").read_text()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])   # après « (comm) » : état, ppid, …
        except (OSError, ValueError, IndexError):
            continue
        out.setdefault(ppid, []).append(int(e))
    return out


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


_STARTS = {}     # pid -> epoch de démarrage (ne change jamais pour un pid donné)


def _start_epoch(stat_text, uptime_text, now):
    """Epoch de démarrage d'après le texte de /proc/<pid>/stat et de /proc/uptime."""
    ticks = int(stat_text.rsplit(")", 1)[1].split()[19])               # starttime, en ticks depuis le boot
    boot = now - float(uptime_text.split()[0])
    return boot + ticks / os.sysconf("SC_CLK_TCK")


def process_started(pid):
    """Date de démarrage (epoch, s) du processus `pid`, ou None.

    Dans le bac à sable Flatpak, /proc ne voit pas les processus de l'HÔTE — or les PID des fenêtres
    sont ceux de l'hôte : la lecture passe alors par `flatpak-spawn --host`. Résultat mis en cache."""
    if pid in _STARTS:
        return _STARTS[pid]
    try:
        if platform.in_flatpak():
            import subprocess
            r = subprocess.run(platform.host_argv(["sh", "-c", 'cat /proc/uptime /proc/"$1"/stat', "sh", str(pid)]),
                               capture_output=True, text=True, timeout=3)
            if r.returncode != 0:
                return None
            uptime, _, stat = r.stdout.partition("\n")
            start = _start_epoch(stat, uptime, time.time())
        else:
            start = _start_epoch(pathlib.Path(f"/proc/{pid}/stat").read_text(),
                                 pathlib.Path("/proc/uptime").read_text(), time.time())
    except (OSError, ValueError, IndexError, Exception):
        return None
    _STARTS[pid] = start
    return start


def pick_window(wins, pids, name, since=None, started=process_started, wid_floor=None):
    """La fenêtre du jeu parmi `wins`, ou None. Les lanceurs (NOT_GAMES) sont écartés d'office : Steam
    démarré par le lancement du jeu passerait sinon pour le jeu.

    1. PID parmi `pids` (le plus sûr) ; plusieurs : la plus grande (une fenêtre de jeu est
       presque toujours la plus grande de son processus : le lanceur, les dialogues sont plus petits) ;
    2. sinon le nom du jeu (≥ 4 caractères) contenu dans le titre ou l'app_id ;
    3. sinon, la plus grande fenêtre dont le processus est né APRÈS le début de la session : une
       fenêtre qui n'existait pas avant le lancement n'est pas Ludodex, ni le terminal, ni le bureau.
       Rattrape les jeux dont le titre n'est pas le nom de la bibliothèque (OpenMW pour Morrowind)
       et les lanceurs qui se détachent (Proton, AppImage, Steam) ;
    4. CyberRealm : le PID d'une fenêtre X11 est parfois introuvable (-1). La plus grande fenêtre SANS
       PID connu apparue depuis le démarrage du suivi (identifiant > `wid_floor`)."""
    wins = [w for w in wins if w.app_id.lower() not in NOT_GAMES]
    by_pid = [w for w in wins if w.pid and w.pid in pids]
    if by_pid:
        return max(by_pid, key=lambda w: (w.active, w.width * w.height))
    n = _norm(name)
    if len(n) >= 4:
        named = [w for w in wins if n in _norm(w.title) or n in _norm(w.app_id)]
        if named:
            return max(named, key=lambda w: (w.active, w.width * w.height))
    if since:
        fresh = []
        for w in wins:
            born = started(w.pid) if w.pid else None
            if born is not None and born >= since - 3:
                fresh.append(w)
        if fresh:
            return max(fresh, key=lambda w: (w.active, w.width * w.height))
    if wid_floor is not None:
        unknown = [w for w in wins if w.wid is not None and w.wid > wid_floor and (w.pid or 0) <= 0]
        if unknown:
            return max(unknown, key=lambda w: w.width * w.height)
    return None


# ---------------------------------------------------------------- environnement
def detect(env=None):
    """« cyberrealm » | « hyprland » | « kwin » | None, d'après l'environnement."""
    env = os.environ if env is None else env
    if env.get("LUDODEX_OVERLAY_TRACKER") in ("cyberrealm", "hyprland", "kwin"):   # essais à la main
        return env["LUDODEX_OVERLAY_TRACKER"]
    if os.path.basename(env.get("WAYLAND_DISPLAY", "")).startswith("cyberrealm"):
        return "cyberrealm"
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    if "KDE" in env.get("XDG_CURRENT_DESKTOP", "").upper().split(":"):
        return "kwin"
    return None


def _cyberrealm_exec():
    p = shutil.which("cyberrealm-exec")
    if p:
        return p
    home = pathlib.Path.home() / ".local" / "bin" / "cyberrealm-exec"
    return str(home) if os.access(home, os.X_OK) else None


# ---------------------------------------------------------------- suivi (GLib)
class GameWindow:
    """Suit la fenêtre du jeu et appelle `on_change(Win | None)` à chaque changement de
    taille ou d'état. `get_pids()` : PIDs du jeu (mis en cache par l'appelant)."""

    def __init__(self, get_pids, name, on_change, get_since=lambda: None):
        self.get_pids, self.name, self.on_change, self.get_since = get_pids, name, on_change, get_since
        self.backend = None
        self.last = False          # ≠ de tout résultat possible : le premier est toujours notifié
        self.window = None         # dernière fenêtre du jeu trouvée (Win), None si inconnue
        self._busy = False
        self.available = False     # le suivi marche : « pas de fenêtre » veut dire « jeu pas à l'écran »
        self._answered, self._failures = False, 0
        self._kwin_loaded = False
        self._bound = None         # CyberRealm : wid déjà signalé au compositeur
        self._wid_floor = None     # CyberRealm : plus grand wid présent au démarrage du suivi

    def start(self, app, kind=None):
        """Démarre le suivi ; `app` : Gio.Application (connexion D-Bus pour KWin)."""
        from gi.repository import GLib
        self.kind = detect() if kind is None else kind
        if self.kind in ("cyberrealm", "hyprland"):
            exe = _cyberrealm_exec() if self.kind == "cyberrealm" else shutil.which("hyprctl")
            if exe is None and not platform.in_flatpak():
                self.kind = None
                return False
            if self.kind == "cyberrealm":
                self._argv = [exe or "cyberrealm-exec", "windows"]
            else:   # clients + écrans (workspace affiché), en un seul appel
                h = shlex.quote(exe or "hyprctl")
                self._argv = ["sh", "-c", f"{h} clients -j; echo {HYPR_SEP}; {h} monitors -j"]
            self._parse = parse_cyberrealm if self.kind == "cyberrealm" else parse_hyprland
            GLib.timeout_add(1500, self._poll)
            self.available = True
            return True
        if self.kind == "kwin":
            self.available = True
            if not self._start_kwin(app):
                self.available = False
            return self.available
        return False

    def _poll_failed(self):
        """Le compositeur n'a jamais répondu en trois essais : on renonce au suivi."""
        if not self._answered:
            self._failures += 1
            if self._failures >= 3:
                self._give_up()

    def _give_up(self):
        """Suivi impossible : l'overlay ne doit pas rester caché pour toujours."""
        if self.available:
            self.available = False
            self.on_change(None)

    def feed(self, wins):
        if self.kind == "cyberrealm" and self._wid_floor is None:
            # fenêtres déjà là au démarrage du suivi : jamais le jeu (il n'existait pas encore)
            self._wid_floor = max((w.wid for w in wins if w.wid is not None), default=0)
        pick = pick_window(wins, self.get_pids(), self.name, self.get_since(), wid_floor=self._wid_floor)
        self.window = pick
        self._bind(pick)
        key = None if pick is None else (pick.width, pick.height, pick.minimized, pick.x, pick.y, pick.covered)
        if key != self.last:
            self.last = key
            self.on_change(pick)

    def _bind(self, pick):
        """CyberRealm : dit au compositeur quelle fenêtre est le jeu, pour qu'il y plaque l'overlay
        quand elle est en 3D (`cyberrealm-exec overlay-bind <wid>`)."""
        if self.kind != "cyberrealm" or pick is None or pick.wid is None or pick.wid == self._bound:
            return
        from gi.repository import Gio
        self._bound = pick.wid
        try:
            Gio.Subprocess.new(platform.host_argv([self._argv[0], "overlay-bind", str(pick.wid)]),
                               Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
        except Exception:
            self._bound = None

    # -- sondage (CyberRealm, Hyprland)
    def _poll(self):
        from gi.repository import Gio
        if not self._busy:
            self._busy = True
            try:
                proc = Gio.Subprocess.new(platform.host_argv(self._argv),
                                          Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
                proc.communicate_utf8_async(None, None, self._polled)
            except Exception:
                self._busy = False
                self._poll_failed()
        return True

    def _polled(self, proc, res):
        self._busy = False
        try:
            ok, out, _err = proc.communicate_utf8_finish(res)
        except Exception:
            self._poll_failed()
            return
        if ok and proc.get_successful():
            self._answered = True
            self.feed(self._parse(out))
        else:
            self._poll_failed()

    # -- KWin : le script pousse l'état
    def _start_kwin(self, app):
        from gi.repository import Gio, GLib
        conn = app.get_dbus_connection()
        if conn is None:
            return False
        node = Gio.DBusNodeInfo.new_for_xml(
            f'<node><interface name="{BUS_IFACE}"><method name="Update">'
            '<arg type="s" name="json" direction="in"/></method></interface></node>')

        def call(_c, _sender, _path, _iface, method, params, inv):
            if method == "Update":
                self.feed(parse_kwin(params.unpack()[0]))
            inv.return_value(None)
        conn.register_object(BUS_PATH, node.interfaces[0], call, None, None)
        js = pathlib.Path(__file__).with_name("kwin_windows.js")
        # KWin est sur l'hôte : le script doit être lisible PAR LUI. Dans le bac à sable
        # Flatpak, $XDG_RUNTIME_DIR/app/<id> est le même dossier des deux côtés.
        run = pathlib.Path(GLib.get_user_runtime_dir())
        if platform.in_flatpak():
            run = run / "app" / os.environ["FLATPAK_ID"]
        try:
            dst = run / f"{KWIN_SCRIPT}.js"
            dst.write_text(js.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            return False
        self._kwin_path = str(dst)
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._bus = bus

        def loaded(b, res):
            try:
                sid = b.call_finish(res).unpack()[0]
            except GLib.Error:
                self._give_up()      # pas de KWin joignable
                return
            self._kwin_loaded = True
            b.call("org.kde.KWin", f"/Scripting/Script{sid}", "org.kde.kwin.Script", "run",
                   None, None, Gio.DBusCallFlags.NONE, -1, None, None, None)
        # un éventuel script d'une exécution précédente est d'abord déchargé
        bus.call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript",
                 GLib.Variant("(s)", (KWIN_SCRIPT,)), None, Gio.DBusCallFlags.NONE, -1, None,
                 lambda b, r: b.call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript",
                                     GLib.Variant("(ss)", (self._kwin_path, KWIN_SCRIPT)), None,
                                     Gio.DBusCallFlags.NONE, -1, None, loaded))
        return True

    def restore_focus(self):
        """KWin : rend l'activation au jeu après la fermeture de l'overlay (qui, sinon, la garde et
        laisse un jeu plein écran sous la barre des tâches). Raccourci du script, déclenché par D-Bus."""
        if not self._kwin_loaded:
            return
        from gi.repository import Gio, GLib
        self._bus.call("org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component",
                       "invokeShortcut", GLib.Variant("(s)", ("LudodexRestoreFocus",)), None,
                       Gio.DBusCallFlags.NONE, 1000, None, lambda b, r: None)

    def stop(self):
        from gi.repository import Gio, GLib
        if self._kwin_loaded:
            try:
                self._bus.call_sync("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript",
                                    GLib.Variant("(s)", (KWIN_SCRIPT,)), None, Gio.DBusCallFlags.NONE, 1000, None)
            except GLib.Error:
                pass
            self._kwin_loaded = False
