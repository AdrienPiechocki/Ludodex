#!/usr/bin/env python3
"""gog.py — succès GOG des jeux importés par Heroic (même principe que `steam.py`).

Ludodex a sa PROPRE session GOG : la page de connexion officielle de GOG (client
Galaxy) renvoie un code que l'utilisateur colle dans les réglages ; il est échangé
contre un jeton de rafraîchissement gardé dans `gog.key` (0600, hors de la base).
La session de Heroic n'est jamais lue ni rafraîchie : GOG peut faire tourner les
jetons de rafraîchissement, et en consommer un de Heroic le déconnecterait.

Les succès d'un jeu se lisent sur `gameplay.gog.com/clients/<client_id>/users/<user_id>/achievements`
avec le jeton Galaxy. Le `client_id` du jeu (différent de son identifiant produit)
vient du `goggame-<id>.info` d'une installation, sinon du manifeste de build public
de `content-system.gog.com`, puis est mis en cache dans les réglages. Lecture seule :
aucune écriture n'est jamais envoyée à l'API des succès."""
import datetime
import json
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from i18n import tr
from . import keystore, platform
from .db import get_setting, set_setting

GOG_UA = "Ludodex (GOG achievements sync)"
# Identifiants PUBLICS du client GOG Galaxy (les mêmes que gogdl, lgogdownloader…) :
# ils désignent l'application, pas le compte — aucun secret de l'utilisateur.
GALAXY_CLIENT_ID = "46899977096215655"
GALAXY_CLIENT_SECRET = "9d85c43b1482497dbbce61f6e4aa173a433796eeae2ca8c5f6129f2dc4de46d9"
GOG_REDIRECT = "https://embed.gog.com/on_login_success?origin=client"
GOG_AUTH = "https://auth.gog.com"
GOG_GAMEPLAY = "https://gameplay.gog.com"
GOG_CONTENT = "https://content-system.gog.com"
NO_CLIENT = "-"            # cache : produit sans build connu (donc sans succès lisibles)


class GogError(ValueError):
    """Erreur de synchronisation des succès GOG (`code` : statut HTTP, 0 sinon)."""

    def __init__(self, msg, code=0):
        super().__init__(msg)
        self.code = code


class GogAuthError(GogError):
    """Pas de session GOG, ou session refusée (à refaire)."""


# ---------- réglages ----------
def gog_enabled(con):
    """L'intégration des succès GOG est-elle active ? Activée par défaut, comme Steam."""
    return get_setting(con, "gog_enabled") != "0"


def set_gog_enabled(con, on):
    set_setting(con, "gog_enabled", "1" if on else "0")


def gog_user_id(con):
    return get_setting(con, "gog_user_id")


def gog_logged_in(con):
    return bool(keystore.read("gog_refresh") and gog_user_id(con))


def gog_login_url():
    """Page de connexion officielle ; après connexion, GOG redirige vers une URL
    `on_login_success?…&code=…` dont il faut recopier le code (ou l'URL entière)."""
    return f"{GOG_AUTH}/auth?" + urllib.parse.urlencode({
        "client_id": GALAXY_CLIENT_ID, "redirect_uri": GOG_REDIRECT,
        "response_type": "code", "layout": "client2"})


def gog_code_from(text):
    """Code d'autorisation tiré de ce que l'utilisateur colle : l'URL complète de
    redirection ou le code seul. '' si rien d'exploitable."""
    text = (text or "").strip()
    if "code=" in text:
        q = urllib.parse.urlparse(text).query or text.split("?", 1)[-1]
        return (urllib.parse.parse_qs(q).get("code") or [""])[0].strip()
    return text if text and "/" not in text and " " not in text else ""


# ---------- accès HTTP ----------
def _gog_fetch(url, headers=None, timeout=20):
    """Corps brut d'une réponse (le manifeste de build est compressé : pas de JSON ici)."""
    req = urllib.request.Request(url, headers={"User-Agent": GOG_UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _gog_json(raw):
    if isinstance(raw, (dict, list)):
        return raw               # faux `fetch` des tests : déjà décodé
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    return json.loads(raw.decode("utf-8", "replace"))


def _gog_get(url, headers=None, fetch=None):
    fetch = fetch or _gog_fetch
    try:
        return _gog_json(fetch(url, headers or {}))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise GogAuthError(tr("GOG: session rejected, log in again ({code})", code=e.code),
                               e.code) from e
        raise GogError(tr("GOG: network error ({code})", code=e.code), e.code) from e
    except urllib.error.URLError as e:
        raise GogError(tr("GOG: unreachable ({e})", e=e.reason)) from e
    except ValueError as e:
        raise GogError(tr("GOG: unexpected answer")) from e


# ---------- session ----------
_TOKEN = {}                 # {"access": jeton, "until": epoch} — en mémoire seulement


def _store_tokens(con, data):
    if not isinstance(data, dict) or not data.get("access_token") or not data.get("refresh_token"):
        raise GogAuthError(tr("GOG: login refused"))
    keystore.write("gog_refresh", data["refresh_token"])   # GOG peut le faire tourner : on garde le dernier
    if data.get("user_id"):
        set_setting(con, "gog_user_id", str(data["user_id"]))
    _TOKEN.update(access=data["access_token"],
                  until=time.time() + int(data.get("expires_in") or 3600) - 60)
    return data["access_token"]


def gog_login(con, pasted, fetch=None):
    """Échange le code collé (ou l'URL de redirection) contre une session durable."""
    code = gog_code_from(pasted)
    if not code:
        raise GogAuthError(tr("GOG: paste the address of the page shown after logging in"))
    url = f"{GOG_AUTH}/token?" + urllib.parse.urlencode({
        "client_id": GALAXY_CLIENT_ID, "client_secret": GALAXY_CLIENT_SECRET,
        "grant_type": "authorization_code", "code": code, "redirect_uri": GOG_REDIRECT})
    try:
        return _store_tokens(con, _gog_get(url, fetch=fetch))
    except GogAuthError:
        raise
    except GogError as e:
        if e.code == 400:              # code périmé ou déjà utilisé
            raise GogAuthError(tr("GOG: login refused"), 400) from e
        raise


def gog_logout(con):
    keystore.write("gog_refresh", "")
    set_setting(con, "gog_user_id", "")
    _TOKEN.clear()


def gog_access_token(con, fetch=None):
    """Jeton d'accès valide, rafraîchi au besoin. GogAuthError sans session."""
    if _TOKEN.get("access") and _TOKEN.get("until", 0) > time.time():
        return _TOKEN["access"]
    refresh = keystore.read("gog_refresh")
    if not refresh:
        raise GogAuthError(tr("GOG: log in from the achievements settings"))
    url = f"{GOG_AUTH}/token?" + urllib.parse.urlencode({
        "client_id": GALAXY_CLIENT_ID, "client_secret": GALAXY_CLIENT_SECRET,
        "grant_type": "refresh_token", "refresh_token": refresh})
    try:
        return _store_tokens(con, _gog_get(url, fetch=fetch))
    except GogAuthError:
        raise
    except GogError as e:
        # 400 « invalid_grant » : la session a expiré côté GOG — il faut se reconnecter.
        if e.code == 400:
            raise GogAuthError(tr("GOG: session expired, log in again"), 400) from e
        raise


# ---------- jeux GOG ----------
def gog_product_id(g):
    """Identifiant produit GOG d'un jeu importé par Heroic (Epic = identifiant non numérique)."""
    if g is None or g["source"] != "heroic":
        return None
    ext = str(g["ext_id"] or "")
    return ext if ext.isdigit() else None


def gog_product(con, gid):
    return gog_product_id(con.execute("SELECT source, ext_id FROM games WHERE id=?",
                                      (gid,)).fetchone())


def heroic_install_path(product_id):
    """Dossier d'installation Heroic d'un produit GOG, ou None."""
    for d in platform.heroic_dirs():
        f = d / "gog_store" / "installed.json"
        try:
            data = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        for e in data.get("installed") or [] if isinstance(data, dict) else []:
            if isinstance(e, dict) and str(e.get("appName")) == product_id and e.get("install_path"):
                return pathlib.Path(e["install_path"])
    return None


def heroic_timestamps():
    """`store/timestamp.json` de Heroic : réécrit au lancement et à la fermeture d'un jeu."""
    for d in platform.heroic_dirs():
        f = d / "store" / "timestamp.json"
        if f.exists():
            return f
    return None


def _client_id_from_info(product_id):
    base = heroic_install_path(product_id)
    if base is None:
        return ""
    for f in [base / f"goggame-{product_id}.info", *base.glob("goggame-*.info")]:
        try:
            cid = json.loads(f.read_text(encoding="utf-8", errors="ignore")).get("clientId")
        except (OSError, ValueError, AttributeError):
            continue
        if cid:
            return str(cid)
    return ""


def _client_id_from_builds(product_id, fetch=None):
    for os_name in ("windows", "osx", "linux"):
        builds = _gog_get(f"{GOG_CONTENT}/products/{product_id}/os/{os_name}/builds?generation=2",
                          fetch=fetch)
        items = builds.get("items") if isinstance(builds, dict) else None
        for b in items or []:
            if not isinstance(b, dict) or not b.get("link"):
                continue
            man = _gog_get(b["link"], fetch=fetch)
            if isinstance(man, dict) and man.get("clientId"):
                return str(man["clientId"])
            break                      # le build le plus récent n'a rien : inutile d'aller plus loin
    return ""


def gog_client_id(con, product_id, fetch=None):
    """`client_id` Galaxy du produit (cache des réglages) ; '' s'il n'en a pas."""
    key = f"gog_client_{product_id}"
    cached = get_setting(con, key)
    if cached:
        return "" if cached == NO_CLIENT else cached
    cid = _client_id_from_info(product_id) or _client_id_from_builds(product_id, fetch=fetch)
    set_setting(con, key, cid or NO_CLIENT)
    return cid


# ---------- lecture des réponses ----------
def _gog_date(v):
    """`date_unlocked` (« 2024-05-01T12:34:56+0000 ») → epoch ; 0 = verrouillé."""
    if not v:
        return 0
    s = str(v)
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return int(datetime.datetime.strptime(s, fmt).timestamp())
        except ValueError:
            continue
    try:
        return int(datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 1                       # débloqué, date illisible : compte quand même


def parse_gog_achievements(data):
    """Réponse de l'API → [{ach_id, title, description, icon, hidden, earned_at}].

    `visible: false` est le drapeau spoiler de GOG (il n'y a pas de `hidden`)."""
    items = data.get("items") if isinstance(data, dict) else None
    out = []
    for a in items or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("achievement_key") or a.get("achievement_id") or "")
        if not aid:
            continue
        out.append({"ach_id": aid,
                    "title": str(a.get("name") or aid),
                    "description": str(a.get("description") or ""),
                    "icon": str(a.get("image_url_unlocked") or ""),
                    "hidden": 0 if a.get("visible", True) else 1,
                    "earned_at": _gog_date(a.get("date_unlocked"))})
    return out


def _notify_achievements(con):
    from . import live          # import tardif : live dépend de db
    live.notify(con, "achievements")


# ---------- stockage ----------
def save_gog_achievements(con, gid, achievements):
    con.execute("DELETE FROM gog_achievements WHERE game_id=?", (gid,))
    for a in achievements:
        con.execute(
            "INSERT OR REPLACE INTO gog_achievements "
            "(game_id, ach_id, title, description, icon, hidden, earned_at) VALUES (?,?,?,?,?,?,?)",
            (gid, a["ach_id"], a["title"], a["description"], a.get("icon", ""),
             int(a.get("hidden") or 0), a["earned_at"]))
    con.commit()
    _notify_achievements(con)


def gog_achievements(con, gid):
    """Succès GOG en cache : débloqués d'abord, puis par titre."""
    return [dict(r) for r in con.execute(
        "SELECT ach_id, title, description, icon, hidden, earned_at FROM gog_achievements "
        "WHERE game_id=? ORDER BY (earned_at=0), title COLLATE NOCASE", (gid,))]


def has_gog(con, gid):
    return con.execute("SELECT 1 FROM gog_achievements WHERE game_id=? LIMIT 1",
                       (gid,)).fetchone() is not None


def forget_gog(con, gid):
    con.execute("DELETE FROM gog_achievements WHERE game_id=?", (gid,))
    con.commit()
    _notify_achievements(con)


# ---------- synchronisation ----------
def fetch_gog_achievements(con, product_id, fetch=None):
    """Succès du compte pour un produit GOG ; [] s'il n'en a aucun."""
    cid = gog_client_id(con, product_id, fetch=fetch)
    if not cid:
        return []
    token = gog_access_token(con, fetch=fetch)
    uid = gog_user_id(con)
    lang = "fr" if get_setting(con, "lang") == "fr" else "en"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "X-Gog-Lc": lang}
    base = f"{GOG_GAMEPLAY}/clients/{cid}/users/{uid}/achievements"
    out, url, seen = [], base, set()
    for _ in range(20):               # pagination : bornée, au cas où le curseur bouclerait
        data = _gog_get(url, headers=headers, fetch=fetch)
        out += parse_gog_achievements(data)
        nxt = data.get("page_token") if isinstance(data, dict) else None
        total = data.get("total_count") if isinstance(data, dict) else None
        if not nxt or nxt in seen or (isinstance(total, int) and len(out) >= total):
            break
        seen.add(nxt)
        url = f"{base}?" + urllib.parse.urlencode({"page_token": nxt})
    return out


def sync_gog_game(con, gid, fetch=None):
    """Récupère et stocke les succès GOG d'un jeu. Renvoie leur nombre."""
    pid = gog_product(con, gid)
    if pid is None:
        raise GogError(tr("this game is not from GOG"))
    out = fetch_gog_achievements(con, pid, fetch=fetch)
    out.sort(key=lambda a: (a["earned_at"] == 0, a["title"].lower()))
    save_gog_achievements(con, gid, out)
    return len(out)


def sync_gog_games(con, fetch=None, progress=None):
    """Télécharge les succès de tous les jeux GOG de la bibliothèque non encore en cache.

    Installés ou non, joués ou non : la page Succès d'un jeu doit exister avant
    qu'on y joue (et les parties jouées hors de Heroic ne laissent aucune trace
    locale). Un jeu sans succès est marqué (`gog_noach_<id>`) pour ne pas être
    réinterrogé à chaque synchro ; sa 🔄 le réinterroge. Renvoie le nombre de
    jeux enregistrés."""
    gog_access_token(con, fetch=fetch)   # session vérifiée une fois, avant la boucle
    rows = con.execute("SELECT id, source, ext_id, installed, playtime_min FROM games "
                       "WHERE source='heroic' AND removed=0").fetchall()
    rows = [r for r in rows if gog_product_id(r)
            and get_setting(con, f"gog_noach_{r['id']}") != "1"]
    n = 0
    for i, r in enumerate(rows, 1):
        gid = r["id"]
        try:
            if not has_gog(con, gid):
                achs = fetch_gog_achievements(con, gog_product_id(r), fetch=fetch)
                if achs:
                    achs.sort(key=lambda a: (a["earned_at"] == 0, a["title"].lower()))
                    save_gog_achievements(con, gid, achs)
                    n += 1
                else:
                    set_setting(con, f"gog_noach_{gid}", "1")
        except GogAuthError:
            raise                      # session perdue : inutile d'insister jeu par jeu
        except (GogError, OSError):
            pass
        if progress:
            progress(i, len(rows))
    return n
