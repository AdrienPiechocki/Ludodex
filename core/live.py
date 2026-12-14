"""live.py — pages Web « en direct » : Ludodex publie ses données sur un Worker Cloudflare.

Un même Worker (adresse + jeton) sert cinq canaux, chacun activé à part, à l'export de la page
correspondante :
  - « live » : la rétrospective (le jeu en cours et chaque période), publiée quand une session s'ouvre
    ou se ferme ;
  - « library » : la bibliothèque, avec l'état installé / non installé de chaque jeu, publiée après
    un import ou tout changement de la bibliothèque ;
  - « achievements » : les succès, publiés quand un succès est obtenu ou que la liste change
    (remise à zéro, jeu ajouté ou retiré, source activée ou non…) ;
  - « wishlist » : la liste de souhaits, publiée après chaque synchronisation des magasins ou import ;
  - « speedrun » : les statistiques de speedrun, publiées après chaque run ou changement des splits.
Les données ne vivent que dans la base locale, d'où ce sens unique : Ludodex écrit (jeton secret),
la page lit (sans jeton). Cf. share/workers/ludodex-worker.js (`worker_template`).

La publication est regroupée sur quelques secondes (`notify`) : lancer un jeu ferme la session
précédente puis ouvre la nouvelle, un seul envoi suffit. Pour la bibliothèque, les succès, les souhaits et les speedruns, rien
n'est envoyé si le contenu n'a pas changé depuis le dernier envoi. Rien n'est envoyé tant que
l'adresse et le jeton ne sont pas réglés, ni pour un canal dont l'export n'a pas choisi le Worker.
"""
import hashlib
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
MAX_LIVE_CHARS = 4_500_000        # le Worker refuse plus de 5 Mio

CHANNELS = ("live", "library", "achievements", "wishlist", "speedrun")
_FLAG = {"live": "live_retro", "library": "live_library", "achievements": "live_achievements",
         "wishlist": "live_wishlist", "speedrun": "live_speedrun"}

_lock = threading.Lock()
_timers = {}                      # canal → minuteur en attente
_digests = {}                     # canal → empreinte du dernier contenu envoyé (library, achievements)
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


def enabled(con, channel="live"):
    """Ludodex publie-t-il ce canal ? Le Worker doit être réglé ; la rétrospective publie dès lors (sauf
    refus explicite à son export), les autres canaux seulement si leur export l'a choisi."""
    if not configured(con):
        return False
    flag = get_setting(con, _FLAG[channel])
    return flag != "0" if channel == "live" else flag == "1"


def set_channel(con, channel, url, token=None):
    """Réglage fait à l'export d'une page : adresse non vide → le canal publie (adresse et jeton, communs aux
    cinq canaux, sont retenus) ; vide → page statique, ce canal ne publie plus, les autres ne changent pas."""
    url = (url or "").strip().rstrip("/")
    if url:
        set_config(con, url, token)
    set_setting(con, _FLAG[channel], "1" if url else "0")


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


# Jaquettes des pages « en direct » (bibliothèque, succès) : la page exportée embarque les siennes, et la
# publication n'envoie que celles qui lui manquent. `key` est le réglage où l'export note les premières.
def cover_stamp(f):
    """Identité d'un fichier de jaquette (change avec l'image), ou '' sans jaquette."""
    return f"{f.name}:{f.stat().st_mtime_ns}" if f else ""


def record_page_covers(con, key, games, file_of):
    """À l'export d'une page « en direct » : note les jaquettes qu'elle embarque."""
    set_setting(con, key, json.dumps({g["id"]: cover_stamp(file_of(g["id"])) for g in games if g["cover"]}))


def add_missing_covers(con, out, key, file_of, uri_of):
    """Ajoute à `out["games"]` les jaquettes que la page n'a pas (jeu ajouté, jaquette trouvée ou changée
    depuis l'export). Les jeux les plus récents passent d'abord ; ce qui ne tient pas dans la limite du
    Worker attend le prochain export."""
    try:
        embedded = json.loads(get_setting(con, key))
    except ValueError:               # aucune page exportée depuis que les jaquettes sont notées
        return out
    room = MAX_LIVE_CHARS - len(json.dumps(out, ensure_ascii=False))
    for game in sorted(out["games"], key=lambda g: g["id"], reverse=True):
        stamp = cover_stamp(file_of(game["id"]))
        if not stamp or embedded.get(str(game["id"])) == stamp:
            continue
        uri = uri_of(game["id"])
        if len(uri) + 16 <= room:
            game["cover"] = uri
            room -= len(uri) + 16
    return out


def payload_for(con, channel="live"):
    """Contenu publié sur un canal. Bibliothèque et succès : les mêmes données que la page, sans les jaquettes
    qu'elle a déjà (cf. `add_missing_covers`)."""
    if channel == "library":
        from . import library_share as LS
        return LS.live_data(con)
    if channel == "wishlist":
        from . import wishlist_web as WW
        return WW.live_data(con)
    if channel == "speedrun":
        from . import speedrun_web as SW
        return SW.live_data(con)
    if channel == "achievements":
        from . import achievements_web as AW
        return AW.live_data(con)
    return payload(con)


def _digest(data):
    body = {k: v for k, v in data.items() if k != "updated"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def push(con, fetch=None, channel="live", force=True):
    """Envoie le contenu d'un canal au Worker (PUT /<canal>). Lève OSError/HTTPError en cas d'échec.
    Sans `force`, un contenu identique au dernier envoyé n'est pas renvoyé (None)."""
    data = payload_for(con, channel)
    dig = _digest(data)
    if not force and _digests.get(channel) == dig:
        return None
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(live_url(con) + "/" + channel, data=body, method="PUT", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + keystore.read(TOKEN),
        "User-Agent": "Ludodex"})
    if fetch is not None:
        res = fetch(req)
    else:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as r:
            res = r.status
    _digests[channel] = dig
    return res


def _run(channel="live"):
    global last_error
    with _lock:
        _timers.pop(channel, None)
    from .db import db
    try:
        con = db()
        try:
            if enabled(con, channel):
                push(con, channel=channel, force=False)
                last_error = ""
        finally:
            con.close()
    except urllib.error.HTTPError as e:
        last_error = f"HTTP {e.code}"
    except Exception as e:              # réseau, base occupée… : la publication suivante réessaiera
        last_error = str(e)


_ACH_KEYS = ("tracker_yaml_", "tracker_log_", "ra_game_", "ra_enabled", "steam_enabled", "gog_enabled",
             "ach_show_hidden")
_LIB_KEYS = ("import_off",)
_WISH_KEYS = ("wishlist_synced", "wishlist_itch_collection", "wishlist_country")
_RETRO_KEYS = ("retro_hide_min", "retro_hide_short", "retro_enable_", "retro_top")


def setting_changed(con, key):
    """Appelé à chaque réglage écrit : ceux qui changent ce que montrent les succès (suivi d'un jeu, lien RA,
    source activée, succès cachés) ou la bibliothèque (plateforme importée ou non) relancent la publication."""
    if key.startswith(_ACH_KEYS):
        notify(con, "achievements")
    elif key in _LIB_KEYS:
        notify(con, "library")
        notify(con, "wishlist")                              # « dans ta bibliothèque » en dépend
    elif key in _WISH_KEYS:
        notify(con, "wishlist")
    elif key.startswith(_RETRO_KEYS) or key == "web_owner":  # seuil des sessions courtes, périodes, nom affiché
        notify(con, "live")
        if key == "web_owner":
            notify(con, "speedrun")


def notify(con, channel="live"):
    """Un canal a changé (session ouverte ou fermée, import, succès…) : publication dans quelques secondes.

    Le fil n'est pas un démon : quitter l'application ou la commande juste après attend la fin de
    l'envoi (borné par TIMEOUT_SEC), sinon la dernière modification ne serait jamais publiée."""
    try:
        if not enabled(con, channel):
            return
    except Exception:
        return
    with _lock:
        old = _timers.get(channel)
        if old is not None:
            old.cancel()
        timer = threading.Timer(DEBOUNCE_SEC, _run, (channel,))
        timer.daemon = False
        _timers[channel] = timer
        timer.start()
