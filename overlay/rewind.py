"""rewind.py — captures de l'overlay (widget Rewind) : tampon de replay, extraits, captures d'écran.

Rien n'est injecté dans le jeu : l'enregistrement est confié à **gpu-screen-recorder** (encodage
GPU, capture KMS ou portail), lancé en mode replay (`-r`) avec un socket IPC (`-ipc`). Le socket
permet d'enregistrer un nombre ARBITRAIRE de secondes du tampon (`save-replay` + `seconds`) et
rend le chemin du fichier écrit. Les captures d'écran passent par gpu-screen-recorder aussi
(`-o fichier.png`), sinon par `grim` (wlroots) ou `spectacle` (KDE).

Dans le Flatpak, ces outils sont ceux de l'HÔTE (`platform.host_argv`) : le socket est posé dans
`$XDG_RUNTIME_DIR/app/<id>`, visible au même chemin des deux côtés.

Les parties sans effet de bord (noms de fichiers, lignes de commande, dossiers) sont pures et testées ;
`Recorder` fait tourner les appels bloquants dans des fils et rend la main par callback (que
l'appelant ramène dans la boucle GTK)."""
import datetime, hashlib, json, os, pathlib, re, shutil, signal, socket, subprocess, threading, time, \
    urllib.request

from core import platform
from core.platform import data_dir

GSR = "gpu-screen-recorder"
SOUND_FILE = "/usr/share/sounds/freedesktop/stereo/complete.oga"


# ---------- noms et dossiers (purs) ----------
def safe_name(name):
    """Nom de dossier sûr pour un jeu (pas de / ni de caractères de contrôle, longueur bornée)."""
    s = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", name or "").strip(" .")
    return re.sub(r"\s+", " ", s)[:80] or "Game"


LABEL_BYTES = 120     # nom de fichier ≤ 255 octets : jeu (80 car.) + date + suffixe + succès


def label_part(label, limit=LABEL_BYTES):
    """Succès d'une capture automatique, sûr pour un nom de fichier et borné à `limit` octets
    (UTF-8, sans couper un caractère) ; « … » s'il a fallu tronquer."""
    s = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", label or "")
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s.encode()) <= limit:
        return s
    cut = s.encode()[:limit - len("…".encode())].decode(errors="ignore").rstrip(" ,.")
    return cut + "…"


def capture_file(base, game, kind, when, ext, label=""):
    """Chemin d'une capture : <base>/Ludodex/<jeu>/<jeu> AAAA-MM-JJ HH-MM-SS[ suffixe][ - succès].<ext>
    (`label` : titre(s) du ou des succès d'une capture automatique)."""
    stamp = datetime.datetime.fromtimestamp(when).strftime("%Y-%m-%d %H-%M-%S")
    suffix = {"clip": " clip", "replay": " replay", "run": " run"}.get(kind, "")
    ach = label_part(label)
    if ach:
        suffix += f" - {ach}"
    folder = pathlib.Path(base) / "Ludodex" / safe_name(game)
    return folder / f"{safe_name(game)} {stamp}{suffix}.{ext}"


def unique(path):
    """`path`, ou `path (2)`, `(3)`… s'il existe déjà (deux captures dans la même seconde)."""
    path = pathlib.Path(path)
    n = 2
    out = path
    while out.exists():
        out = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return out


def user_dir(kind):
    """Dossier Images / Vidéos de l'utilisateur (XDG), sinon ~/Pictures / ~/Videos."""
    from gi.repository import GLib
    which = GLib.UserDirectory.DIRECTORY_PICTURES if kind == "pictures" else GLib.UserDirectory.DIRECTORY_VIDEOS
    d = GLib.get_user_special_dir(which)
    return pathlib.Path(d) if d else pathlib.Path.home() / ("Pictures" if kind == "pictures" else "Videos")


def socket_path(env=None):
    env = os.environ if env is None else env
    rt = env.get("XDG_RUNTIME_DIR") or "/tmp"
    if env.get("FLATPAK_ID"):
        return os.path.join(rt, "app", env["FLATPAK_ID"], "ludodex-gsr.sock")
    return os.path.join(rt, f"ludodex-gsr-{os.getuid()}.sock")


def replay_argv(target, buffer_sec, fps, audio, bitrate, outdir, sock, portal_restore=True):
    """Ligne de commande du tampon de replay. `target` : connecteur d'écran (« DP-1 »), « screen »
    ou « portal ». `audio` : source(s) gpu-screen-recorder (« default_output », « app:Nom|app:Autre »),
    '' ou None = pas de son. Débit constant (CBR) : la mémoire du tampon reste bornée (≈ débit × durée)."""
    argv = [GSR, "-w", target or "screen", "-c", "mp4", "-f", str(int(fps)), "-r", str(int(buffer_sec)),
            "-bm", "cbr", "-q", str(int(bitrate)), "-o", str(outdir), "-ipc", str(sock), "-v", "no"]
    if target == "portal":
        argv += ["-restore-portal-session", "yes" if portal_restore else "no"]
    if audio:
        argv += ["-a", audio]
    return argv


def audio_source(names):
    """Source gpu-screen-recorder pour le son de ces applications seulement (« app:A|app:B »)."""
    return "|".join(f"app:{n}" for n in names)


def game_audio_names(pids, dump):
    """Noms d'application (au sens de PipeWire, ceux qu'attend `-a app:`) des flux audio de
    sortie dont le processus est l'un des `pids`. `dump` : sortie JSON de `pw-dump`."""
    try:
        objs = json.loads(dump) if isinstance(dump, str) else dump
    except ValueError:
        return []
    names = []
    pids = {str(p) for p in pids}
    for o in objs if isinstance(objs, list) else []:
        props = ((o or {}).get("info") or {}).get("props") or {}
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        if str(props.get("application.process.id", "")) not in pids:
            continue
        name = props.get("application.name") or props.get("application.process.binary")
        if name and name not in names and "|" not in name:
            names.append(name)
    return names


def find_game_audio(pids):
    """`game_audio_names` sur l'état actuel de PipeWire (sur l'hôte dans le Flatpak) ; [] si inconnu."""
    if not pids:
        return []
    try:
        r = subprocess.run(_host(["pw-dump"]), capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return game_audio_names(pids, r.stdout) if r.returncode == 0 else []


def screenshot_argvs(target, dest, tools, gsr_ok=True, portal_restore=True):
    """Commandes possibles pour une capture d'écran de `target`, dans l'ordre de préférence,
    parmi les outils présents (`tools` : ensemble de noms). `gsr_ok` False : `target` n'est pas un
    écran que gpu-screen-recorder connaît (sortie virtuelle d'un compositeur imbriqué) — on ne
    passe alors que par grim, sur cette sortie précise, jamais sur un autre écran."""
    out = []
    if target == "portal":              # portail : cette source-là seulement, jamais un écran au hasard
        return [[GSR, "-w", "portal", "-restore-portal-session", "yes" if portal_restore else "no",
                 "-o", str(dest)]] if GSR in tools else []
    if not gsr_ok:
        return [["grim", "-o", target, str(dest)]] if "grim" in tools and target else []
    if GSR in tools:
        out.append([GSR, "-w", target if target and target != "portal" else "screen", "-o", str(dest)])
    if "grim" in tools:
        out.append(["grim"] + (["-o", target] if target and target not in ("screen", "portal") else []) + [str(dest)])
    if "spectacle" in tools:
        out.append(["spectacle", "-b", "-n", "-f", "-o", str(dest)])
    return out


def ipc_request(name, data=None, rid=1):
    req = {"id": rid, "name": name}
    if data is not None:
        req["data"] = data
    return (json.dumps(req) + "\n").encode()


# ---------- outils de l'hôte ----------
_tools_cache = None


def host_tools():
    """Outils de capture présents (sur l'hôte dans le Flatpak). Cherchés une seule fois."""
    global _tools_cache
    if _tools_cache is None:
        names = (GSR, "grim", "spectacle", "canberra-gtk-play", "pw-play", "paplay")
        if platform.in_flatpak():
            try:
                r = subprocess.run(platform.host_argv(["sh", "-c", "for t in \"$@\"; do command -v \"$t\" "
                                                       ">/dev/null && echo \"$t\"; done", "sh", *names]),
                                   capture_output=True, text=True, timeout=5)
                _tools_cache = set(r.stdout.split())
            except (OSError, subprocess.SubprocessError):
                _tools_cache = set()
        else:
            _tools_cache = {n for n in names if shutil.which(n)}
    return _tools_cache


_monitors_cache = None


def gsr_monitors():
    """Écrans que gpu-screen-recorder sait capturer (« DP-1 »…), cherchés une fois ; [] si inconnu."""
    global _monitors_cache
    if _monitors_cache is None:
        _monitors_cache = []
        if GSR in host_tools():
            try:
                r = subprocess.run(_host([GSR, "--list-monitors"]), capture_output=True, text=True, timeout=10)
                _monitors_cache = [l.split("|")[0].strip() for l in r.stdout.splitlines() if "|" in l]
            except (OSError, subprocess.SubprocessError):
                pass
    return _monitors_cache


CYBERREALM_AUTO = "cyberrealm-capture-auto"


def cyberrealm_auto_choice(choice):
    """CyberRealm : désigne d'avance la fenêtre (app_id ou titre) que son portail de capture doit
    donner à la prochaine demande, à la place du sélecteur affiché dans le jeu. Le fichier est dans
    le `$XDG_RUNTIME_DIR` de l'HÔTE (masqué au bac à sable Flatpak : écrit via `sh` sur l'hôte) ;
    le jeu le consomme, et l'ignore au-delà de 30 s."""
    choice = (choice or "").replace("\n", " ").strip()
    if not choice:
        return False
    script = 'printf "%s\\n" "$1" > "$XDG_RUNTIME_DIR/' + CYBERREALM_AUTO + '"'
    try:
        return subprocess.run(_host(["sh", "-c", script, "sh", choice]), capture_output=True,
                              timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _host(argv):
    return platform.host_argv(argv) if platform.in_flatpak() else argv


def play_sound():
    """Petit son de succès (best effort, jamais bloquant)."""
    tools = host_tools()
    if "canberra-gtk-play" in tools:
        argv = ["canberra-gtk-play", "-i", "complete"]
    elif "pw-play" in tools:
        argv = ["pw-play", SOUND_FILE]
    elif "paplay" in tools:
        argv = ["paplay", SOUND_FILE]
    else:
        return
    try:
        subprocess.Popen(_host(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


# ---------- icônes de succès (cache local) ----------
_icon_lock = threading.Lock()
_icon_pending = set()


def icon_cache_dir():
    return data_dir() / "cache" / "achievement-icons"


def icon_path(url):
    return icon_cache_dir() / (hashlib.sha1(url.encode()).hexdigest() + ".img")


def cached_icon(url, on_ready=None):
    """Fichier local de l'icône `url` s'il est déjà en cache ; sinon None, et le téléchargement
    part en arrière-plan (`on_ready(path)` appelé depuis le fil quand il a réussi)."""
    if not url:
        return None
    path = icon_path(url)
    if path.is_file() and path.stat().st_size > 0:
        return path
    with _icon_lock:
        if url in _icon_pending:
            return None
        _icon_pending.add(url)

    def fetch():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Ludodex"})
            with urllib.request.urlopen(req, timeout=15) as r:
                blob = r.read(2_000_000)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(blob)
            os.replace(tmp, path)
            if on_ready:
                on_ready(path)
        except Exception:
            pass
        finally:
            with _icon_lock:
                _icon_pending.discard(url)
    threading.Thread(target=fetch, daemon=True).start()
    return None


# ---------- enregistreur ----------
class Recorder:
    """Pilote gpu-screen-recorder. `on_state(text, ok)` : l'état a changé (appelé depuis n'importe
    quel fil — l'appelant le ramène dans la boucle GTK)."""

    def __init__(self, on_state):
        self.on_state = on_state
        self.proc = None
        self.sock = socket_path()
        self.buffer_sec = 0
        self.started_at = 0.0
        self.error = ""
        self._rid = 0
        self._lock = threading.Lock()

    @staticmethod
    def available():
        return GSR in host_tools()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, target, buffer_sec, fps, audio, bitrate, portal_restore=True):
        """(Re)lance le tampon de replay. Les replays bruts sont écrits dans un dossier tampon,
        puis déplacés à leur place définitive par `save`."""
        self.stop()
        if not self.available():
            self.error = "missing"
            self.on_state("missing", False)
            return False
        tmp = user_dir("videos") / "Ludodex" / ".rewind"
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            pathlib.Path(self.sock).parent.mkdir(parents=True, exist_ok=True)
            if os.path.exists(self.sock):
                os.unlink(self.sock)     # socket d'une instance morte
        except OSError:
            pass
        argv = replay_argv(target, buffer_sec, fps, audio, bitrate, tmp, self.sock, portal_restore)
        try:
            self.proc = subprocess.Popen(_host(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, start_new_session=True)
        except OSError as e:
            self.proc, self.error = None, str(e)
            self.on_state("error", False)
            return False
        self.buffer_sec, self.started_at, self.error = buffer_sec, time.monotonic(), ""
        threading.Thread(target=self._watch, args=(self.proc,), daemon=True).start()
        self.on_state("recording", True)
        return True

    def _watch(self, proc):
        """Fin inattendue (encodeur indisponible, portail refusé…) : on garde la dernière ligne d'erreur."""
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        code = proc.wait()
        if proc is self.proc:
            self.proc = None
            lines = [l for l in err.strip().splitlines() if l.strip()]
            self.error = lines[-1][:200] if lines else f"exit {code}"
            self.on_state("stopped" if code in (0, -signal.SIGINT) else "error", False)

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            try:
                # dans le Flatpak, `proc` est flatpak-spawn : il relaie le signal au processus de l'hôte
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass

    def buffered(self):
        """Secondes réellement disponibles dans le tampon (il se remplit depuis le démarrage)."""
        if not self.running():
            return 0
        return min(self.buffer_sec, int(time.monotonic() - self.started_at))

    def _ipc(self, name, data=None, timeout=60):
        with self._lock:
            self._rid += 1
            rid = self._rid
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(self.sock)
            s.sendall(ipc_request(name, data, rid))
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        reply = json.loads(buf.decode() or "{}")
        if reply.get("result") != "ok":
            raise RuntimeError(str(reply.get("data") or "error"))
        return reply.get("data")

    def save(self, seconds, dest, done, post=None):
        """Enregistre les `seconds` dernières secondes du tampon vers `dest` (fil d'arrière-plan) ;
        `done(path_or_None, erreur)`. `post(path)` retouche la vidéo écrite ; l'erreur qu'il rend
        accompagne le chemin (la vidéo existe quand même)."""
        def run():
            try:
                if not self.running():
                    raise RuntimeError("replay buffer is not running")
                src = self._ipc("save-replay", {"seconds": max(1, int(seconds))})
                if not src or not os.path.isfile(src):
                    raise RuntimeError("no file saved")
                out = unique(dest)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(src, out)
                done(out, post(out) if post else None)
            except (OSError, ValueError, RuntimeError) as e:
                done(None, str(e))
        threading.Thread(target=run, daemon=True).start()

    def screenshot(self, target, dest, done, gsr_ok=True, portal_restore=True):
        """Capture d'écran de `target` vers `dest` (fil) ; essaie les outils présents dans l'ordre."""
        def run():
            out = unique(dest)
            try:
                out.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                done(None, str(e))
                return
            err = "no screenshot tool (gpu-screen-recorder, grim, spectacle)"
            for argv in screenshot_argvs(target, out, host_tools(), gsr_ok, portal_restore):
                try:
                    r = subprocess.run(_host(argv), stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
                except (OSError, subprocess.SubprocessError) as e:
                    err = str(e)
                    continue
                if r.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                    done(out, None)
                    return
                lines = r.stderr.decode(errors="replace").strip().splitlines()
                err = lines[-1][:200] if lines else f"{argv[0]}: exit {r.returncode}"
            done(None, err)
        threading.Thread(target=run, daemon=True).start()
