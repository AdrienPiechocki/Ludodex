"""live.py — rétrospective « en direct » : Ludodex publie ses données sur un Worker Cloudflare.

Une page de rétrospective exportée avec l'adresse du Worker (`export(..., live_url=…)`) relit
régulièrement ce que Ludodex y a publié : le jeu en cours et la rétrospective de chaque période.
Les sessions ne vivent que dans la base locale, d'où ce sens unique : Ludodex écrit (jeton secret),
la page lit (sans jeton). Cf. share/workers/ludodex-worker.js (`worker_template`).

La publication a lieu quand une session s'ouvre ou se ferme (`notify`), regroupée sur quelques
secondes : lancer un jeu ferme la session précédente puis ouvre la nouvelle, un seul envoi suffit.
Rien n'est envoyé tant que l'adresse et le jeton ne sont pas réglés.
"""
import json
import threading
import time
import urllib.error
import urllib.request

from . import keystore
from .db import get_setting, set_setting

URL_KEY = "live_url"
TOKEN = "live_token"              # nom keystore : le jeton reste hors de la base
DEBOUNCE_SEC = 3
TIMEOUT_SEC = 15

_lock = threading.Lock()
_timer = None
last_error = ""                   # dernière erreur d'envoi ('' si le dernier envoi a réussi)


def worker_template():
    """Chemin du modèle de Worker Cloudflare (share/workers/ludodex-worker.js) : dans le bundle gelé
    (PyInstaller), sinon à côté du code (dépôt, Flatpak). None s'il est introuvable."""
    import pathlib, sys
    here = pathlib.Path(__file__).resolve().parent.parent
    for base in (getattr(sys, "_MEIPASS", None), here):
        if base:
            f = pathlib.Path(base) / "share" / "workers" / "ludodex-worker.js"
            if f.is_file():
                return f
    return None


def live_url(con):
    return get_setting(con, URL_KEY).strip().rstrip("/")


def configured(con):
    return bool(live_url(con) and keystore.read(TOKEN))


def set_config(con, url, token=None):
    """Adresse du Worker ('' désactive) ; `token` None garde le jeton actuel."""
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith("https://"):
        raise ValueError("https://…")
    set_setting(con, URL_KEY, url)
    if token is not None:
        keystore.write(TOKEN, token)


def now_playing(con):
    """Jeu de la session ouverte (la plus récente), ou None."""
    from .export import _cover_uri          # import tardif : export tire GTK/Pillow au besoin
    from .covers import cover_file
    r = con.execute("SELECT g.*, s.started AS s_started FROM sessions s JOIN games g ON g.id=s.game_id "
                    "WHERE s.ended=0 ORDER BY s.id DESC LIMIT 1").fetchone()
    if r is None:
        return None
    f = cover_file(r)
    return {"name": r["name"], "started": r["s_started"], "cover": _cover_uri(f) if f else ""}


def payload(con, now=None):
    """Ce qui est publié : jeu en cours et contenu de la page pour chaque période."""
    from . import export as E
    now = time.time() if now is None else now
    return {"updated": int(now), "now": now_playing(con),
            "retro": {k: E.render_body(E.collect(con, k, now=now)) for k in E.KINDS}}


def push(con, fetch=None):
    """Envoie `payload` au Worker (PUT /live). Lève OSError/HTTPError en cas d'échec."""
    body = json.dumps(payload(con), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(live_url(con) + "/live", data=body, method="PUT", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + keystore.read(TOKEN),
        "User-Agent": "Ludodex"})
    if fetch is not None:
        return fetch(req)
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as r:
        return r.status


def _run():
    global _timer, last_error
    with _lock:
        _timer = None
    from .db import db
    try:
        con = db()
        try:
            if configured(con):
                push(con)
                last_error = ""
        finally:
            con.close()
    except urllib.error.HTTPError as e:
        last_error = f"HTTP {e.code}"
    except Exception as e:              # réseau, base occupée… : la publication suivante réessaiera
        last_error = str(e)


def notify(con):
    """Une session vient de s'ouvrir ou de se fermer : publication dans quelques secondes.

    Le fil n'est pas un démon : quitter l'application ou la commande juste après attend la fin de
    l'envoi (borné par TIMEOUT_SEC), sinon la fin de session ne serait jamais publiée."""
    global _timer
    try:
        if not configured(con):
            return
    except Exception:
        return
    with _lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(DEBOUNCE_SEC, _run)
        _timer.daemon = False
        _timer.start()
