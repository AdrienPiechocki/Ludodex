#!/usr/bin/env python3
"""wishlist.py — listes de souhaits unifiées entre les magasins.

Synchronisées : Steam (liste publique du compte), GOG (session des réglages Succès), Epic Games
(session de Heroic, lue sans jamais la renouveler) et itch.io (une collection publique choisie :
itch.io n'a pas de liste de souhaits à lire). Un même jeu souhaité dans
plusieurs magasins est regroupé sur une seule ligne, avec le meilleur prix en tête.
"""
import datetime, hashlib
from html import unescape
from html.parser import HTMLParser
import json, re, time, unicodedata, urllib.error, urllib.parse, urllib.request

from i18n import get_lang, tr
from .db import get_setting, set_setting
from .tags import GOG_EA_API, clean_tags, parse_itch_in_development
from .gog import GogError, GogAuthError, gog_access_token, gog_logged_in, _gog_get
from .steam import steam_id64
from . import platform

UA = "Mozilla/5.0 (X11; Linux x86_64)"
STORES = [("steam", "Steam"), ("gog", "GOG"), ("epic", "Epic Games"), ("itch", "Itch"), ("other", "Other")]
STORE_LABEL = dict(STORES)
WISHLIST_STORES = [("steam", "Steam"), ("gog", "GOG"), ("epic", "Epic Games"), ("itch", "Itch")]   # filtre
SYMBOLS = {"EUR": "€", "USD": "$"}
STEAM_IMAGE = ("https://cdn.cloudflare.steamstatic.com/steam/apps/{0}/library_600x900.jpg"
               "|https://cdn.cloudflare.steamstatic.com/steam/apps/{0}/header.jpg")   # repli : « | »
STEAM_WISHLIST = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/?steamid={}"
STEAM_ITEMS = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?"
GOG_WISHLIST = "https://embed.gog.com/user/wishlist.json"
GOG_PRODUCT = "https://api.gog.com/products/{}"
ITCH_COLLECTION = "https://itch.io/c/{}/{}"
ITCH_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
GOG_PRICES = "https://api.gog.com/products/{}/prices?countryCode={}"
SYNC_EVERY = 6 * 3600


class WishlistError(ValueError):
    def __init__(self, msg="", code=None):
        super().__init__(msg)
        self.code = code        # code HTTP quand l'erreur vient d'une réponse


# ---------- réglages ----------
def country(con):
    """Pays des prix : réglage `wishlist_country`, sinon FR en français et US sinon."""
    c = get_setting(con, "wishlist_country").strip().upper()
    return c if c in ("FR", "US") else ("FR" if get_lang() == "fr" else "US")


def currency(con):
    return "EUR" if country(con) == "FR" else "USD"


# ---------- accès HTTP (`fetch` est injectable : les tests n'ouvrent aucune connexion) ----------
def _fetch(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _json(url, headers=None, fetch=None):
    try:
        raw = (fetch or _fetch)(url, headers or {})
        return raw if isinstance(raw, (dict, list)) else json.loads(raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise WishlistError(tr("Wishlist: network error ({code})", code=e.code), e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WishlistError(tr("Wishlist: unreachable ({e})", e=e)) from e
    except ValueError as e:
        raise WishlistError(tr("Wishlist: unexpected answer")) from e


# ---------- dates de sortie ----------
# Date approximative : `release` porte un jour arbitraire de la période, `release_text` dit ce qui est annoncé
RELEASE_PRECISIONS = ("year", "quarter", "month")


def _release_date(stamp, precision):
    """Date de sortie telle qu'annoncée : « 2027 », « T1 2027 », « 03/2027 » ou le jour complet."""
    d = time.localtime(stamp)
    if precision == "year":
        return str(d.tm_year)
    if precision == "quarter":
        return tr("Q{n} {year}", n=(d.tm_mon - 1) // 3 + 1, year=d.tm_year)
    fr = get_lang() == "fr"
    if precision == "month":
        return time.strftime("%m/%Y" if fr else "%Y-%m", d)
    return time.strftime("%d/%m/%Y" if fr else "%Y-%m-%d", d)


def release_label(e, now=None):
    """Sortie PRÉVUE d'une entrée sans prix ou gratuite (« Releases 12/03/2027 », « Coming soon »), '' sinon :
    une sortie déjà passée, ou un jeu qui a un prix, n'affiche rien."""
    if e["price"] > 0:
        return ""
    if e["release"] and e["release"] > (now or time.time()):
        return tr("Releases {date}", date=_release_date(e["release"], e["release_text"]))
    if e["release_text"] and e["release_text"] not in ("-", *RELEASE_PRECISIONS):
        return tr("Releases {date}", date=e["release_text"]) if e["release_text"] != "Coming soon" else tr("Coming soon")
    return ""


# ---------- stockage ----------
def _save(con, source, ext_id, name, url="", added=0, price=-1, regular=-1, discount=0, cur="",
          release=0, release_text="", tags="", image="", demo="", listed=1):
    con.execute(
        """INSERT INTO wishlist (source, ext_id, name, url, added, price, regular, discount, currency, fetched,
                                 release, release_text, tags, image, demo_url, listed)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(source, ext_id) DO UPDATE SET
             name=excluded.name, url=CASE WHEN excluded.url != '' THEN excluded.url ELSE url END,
             added=CASE WHEN excluded.added > 0 THEN excluded.added ELSE added END,
             price=excluded.price, regular=excluded.regular, discount=excluded.discount,
             currency=excluded.currency, fetched=excluded.fetched,
             release=excluded.release, release_text=excluded.release_text,
             tags=CASE WHEN excluded.tags != '' THEN excluded.tags ELSE tags END,
             image=CASE WHEN excluded.image != '' THEN excluded.image ELSE image END,
             demo_url=CASE WHEN excluded.demo_url != '' THEN excluded.demo_url ELSE demo_url END,
             listed=MAX(listed, excluded.listed)""",
        (source, ext_id, name, url, added, price, regular, discount, cur, int(time.time()),
         release, release_text, tags, image, demo, listed))


def _prune(con, source, keep_ids):
    """Retire les jeux synchronisés qui ne sont plus souhaités (les saisies manuelles restent)."""
    for r in con.execute("SELECT id, ext_id FROM wishlist WHERE source=? AND listed=1", (source,)).fetchall():
        if r["ext_id"] not in keep_ids:
            con.execute("DELETE FROM wishlist WHERE id=?", (r["id"],))


def _set_early_access(con, source, ext_id, early):
    con.execute("UPDATE wishlist SET early_access=? WHERE source=? AND ext_id=?", (int(bool(early)), source, ext_id))


# ---------- Steam ----------
def parse_steam_wishlist(data):
    """[(appid, date_ajout)] d'une réponse IWishlistService/GetWishlist."""
    items = ((data or {}).get("response") or {}).get("items") or []
    return [(str(i["appid"]), int(i.get("date_added") or 0)) for i in items if i.get("appid")]


def parse_steam_item(it, cur):
    """(prix, prix_normal, réduction, devise) d'un élément de GetItems ; -1 si aucun prix (gratuit, à venir)."""
    opt = it.get("best_purchase_option") or {}
    try:
        price = int(opt.get("final_price_in_cents"))
    except (TypeError, ValueError):
        if it.get("is_free"):
            return 0, 0, 0, cur     # gratuit (free to play) : prix 0, et non « pas de prix »
        return -1, -1, 0, ""
    try:
        regular = int(opt.get("original_price_in_cents") or price)
    except (TypeError, ValueError):
        regular = price
    return price, regular, int(opt.get("discount_pct") or 0), cur


_TAGNAMES = {}


def steam_tag_names(fetch=None):
    """{tagid: nom anglais} de la liste publique des tags Steam (récupérée une fois par session).
    {} si elle est injoignable : les souhaits n'auront alors pas de tags cette fois-ci."""
    if not _TAGNAMES:
        try:
            d = _json("https://api.steampowered.com/IStoreService/GetTagList/v1/?language=english", fetch=fetch)
            _TAGNAMES.update({t["tagid"]: t["name"] for t in (d.get("response") or {}).get("tags") or []})
        except (WishlistError, KeyError, AttributeError):
            pass
    return _TAGNAMES


ASSETS = "https://shared.akamai.steamstatic.com/store_item_assets/"


def steam_image(it, appid):
    """Adresses candidates de la jaquette, séparées par « | » (la première qui répond sert). Les jeux récents
    rangent leurs images sous un chemin à empreinte (`assets`) et n'ont plus les anciennes adresses : on essaie
    d'abord ce chemin, puis l'ancien en repli."""
    assets = it.get("assets") or {}
    fmt = assets.get("asset_url_format") or ""
    urls = []
    if fmt and "${FILENAME}" in fmt:
        for key in ("library_capsule", "header"):
            if assets.get(key):
                urls.append(ASSETS + fmt.replace("${FILENAME}", assets[key]))
    legacy = STEAM_IMAGE.format(appid).split("|")
    return "|".join(urls[:1] + legacy[:1] + urls[1:] + legacy[1:])


def steam_demo_url(it):
    """Fiche de la démo d'un jeu Steam d'après `related_items` ('-' si le magasin n'en annonce aucune)."""
    demos = (it.get("related_items") or {}).get("demo_appid") or []
    return f"https://store.steampowered.com/app/{demos[0]}/" if demos else "-"


def parse_steam_release(it):
    """(epoch, texte) de sortie d'un élément de GetItems : la date si Steam la donne (le texte dit alors sa
    précision quand ce n'est qu'une année, un trimestre ou un mois), sinon son message libre (« Q4 2026 »),
    sinon « Coming soon » pour un jeu annoncé sans date."""
    rel = it.get("release") or {}
    try:
        stamp = int(rel.get("steam_release_date") or 0)
    except (TypeError, ValueError):
        stamp = 0
    text = " ".join(str(rel.get("custom_release_date_message") or "").split())[:60]
    if not stamp and not text and (it.get("is_coming_soon") or rel.get("is_coming_soon")):
        text = "Coming soon"
    precision = str(rel.get("coming_soon_display") or "").removeprefix("date_")
    if stamp and precision in RELEASE_PRECISIONS:
        text = precision
    return stamp, text


def sync_steam(con, fetch=None):
    sid = steam_id64(con)
    if not sid:
        return 0
    wished = parse_steam_wishlist(_json(STEAM_WISHLIST.format(sid), fetch=fetch))
    cc, lang = country(con), ("french" if get_lang() == "fr" else "english")
    n, tagnames = 0, steam_tag_names(fetch)
    for i in range(0, len(wished), 50):
        chunk = wished[i:i + 50]
        added = dict(chunk)
        q = json.dumps({"ids": [{"appid": int(a)} for a, _ in chunk],
                        "context": {"language": lang, "country_code": cc},
                        "data_request": {"include_basic_info": True, "include_release": True,
                                         "include_tag_count": 10, "include_assets": True}})
        data = _json(STEAM_ITEMS + urllib.parse.urlencode({"input_json": q}), fetch=fetch)
        for it in ((data or {}).get("response") or {}).get("store_items") or []:
            appid = str(it.get("appid") or "")
            if not appid or not it.get("name"):
                continue
            p, reg, disc, cur = parse_steam_item(it, currency(con))
            rel, rtext = parse_steam_release(it)
            _save(con, "steam", appid, it["name"], f"https://store.steampowered.com/app/{appid}/",
                  added.get(appid, 0), p, reg, disc, cur, release=rel, release_text=rtext,
                  tags=clean_tags(tagnames.get(t) for t in it.get("tagids") or []),
                  image=steam_image(it, appid), demo=steam_demo_url(it))
            _set_early_access(con, "steam", appid, (it.get("release") or {}).get("is_early_access"))
            n += 1
        con.commit()
    _prune(con, "steam", {a for a, _ in wished})
    con.commit()
    return n


# ---------- GOG ----------
def parse_gog_price(data, cur):
    """(prix, prix_normal, réduction, devise) d'une réponse /products/<id>/prices, en centimes."""
    for p in ((data or {}).get("_embedded") or {}).get("prices") or []:
        if (p.get("currency") or {}).get("code") != cur:
            continue
        try:
            final = int(str(p["finalPrice"]).split()[0])
            base = int(str(p["basePrice"]).split()[0])
        except (KeyError, ValueError, IndexError):
            return -1, -1, 0, ""
        return final, base, (round(100 - final * 100 / base) if base > final > 0 else 0), cur
    return -1, -1, 0, ""


def parse_gog_release(text):
    """Epoch d'un `release_date` GOG (« 2027-03-12T00:00:00+0100 ») ; 0 si absent ou illisible."""
    try:
        return int(datetime.datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%S%z").timestamp())
    except ValueError:
        return 0


GOG_CATALOG = "https://catalog.gog.com/v1/catalog?limit=48&productType=in:game&locale=en-US&query=like:{}"


def fetch_gog_tags(pid, name, fetch=None):
    """(tags, jaquette, démo) GOG d'un produit, trouvés en cherchant son titre dans le catalogue ; ('', '', '')
    si le produit n'y est pas. La démo est un produit à part (« <titre> Demo ») de la même réponse ; '-' si
    elle n'y figure pas."""
    try:
        d = _json(GOG_CATALOG.format(urllib.parse.quote(name)), fetch=fetch)
    except WishlistError:
        return "", "", ""
    prods = d.get("products") or []
    for p in prods:
        if str(p.get("id")) == str(pid):
            cover = p.get("coverVertical") or ""
            key = norm_name(name)
            demo = next((q.get("storeLink") for q in prods if norm_name(q.get("title")) == key + "demo"
                         and str(q.get("storeLink") or "").startswith("https://")), "-")
            return (clean_tags([x.get("name") for x in (p.get("genres") or []) + (p.get("tags") or [])]),
                    cover[:-4] + "_product_card_v2_thumbnail_271.jpg" if cover.endswith((".jpg", ".png")) else "",
                    demo)
    return "", "", ""


def gog_catalog_release(pid, name, fetch=None):
    """Date de sortie d'après le catalogue GOG (« 2013.11.15 »), quand la fiche produit n'en donne pas ; 0 sinon."""
    try:
        d = _json(GOG_CATALOG.format(urllib.parse.quote(name)), fetch=fetch)
    except WishlistError:
        return 0
    for p in d.get("products") or []:
        if str(p.get("id")) == str(pid):
            try:
                y, m, day = (int(x) for x in str(p.get("releaseDate") or "").split("."))
                return int(datetime.datetime(y, m, day, 12, tzinfo=datetime.timezone.utc).timestamp())
            except ValueError:
                return 0
    return 0


def gog_early_access_ids(fetch=None):
    """Identifiants des jeux GOG en accès anticipé (catalogue public) ; None s'il est injoignable."""
    ids, page, pages = set(), 1, 1
    try:
        while page <= pages and page <= 20:
            d = _json(GOG_EA_API.format(page), {"User-Agent": ITCH_UA}, fetch=fetch)
            pages = int(d.get("pages") or 1)
            ids.update(str(p["id"]) for p in d.get("products") or [] if p.get("id"))
            page += 1
    except WishlistError:
        return None
    return ids


def sync_gog(con, fetch=None):
    if not gog_logged_in(con):
        return 0
    token = gog_access_token(con, fetch=fetch)
    try:
        data = _gog_get(GOG_WISHLIST, {"Authorization": f"Bearer {token}", "Accept": "application/json"}, fetch=fetch)
    except GogAuthError:
        raise
    except GogError as e:
        raise WishlistError(str(e)) from e
    ids = [str(i) for i in ((data or {}).get("wishlist") or {})]
    cc, cur, n = country(con), currency(con), 0
    for pid in ids:
        old = con.execute("SELECT name, url, price, release, release_text, tags, image, demo_url FROM wishlist "
                          "WHERE source='gog' AND ext_id=?", (pid,)).fetchone()
        name, url = (old["name"], old["url"]) if old else (None, "")
        rel, rtext = (old["release"], old["release_text"]) if old else (0, "")
        try:
            if not name or old["price"] < 0 or (not old["release"] and old["release_text"] != "-"):
                # fiche relue tant qu'il n'y a pas de prix (la sortie bouge) ou que la date n'est pas connue
                prod = _json(GOG_PRODUCT.format(pid), fetch=fetch)
                name = prod.get("title") or name or ""
                url = ((prod.get("links") or {}).get("product_card")) or url
                rel = parse_gog_release(prod.get("release_date")) or rel
                if not rel:                 # la fiche n'a pas toujours la date : le catalogue, si
                    rel = gog_catalog_release(pid, name, fetch=fetch)
                if not rel and not rtext:
                    rtext = "-"          # GOG ne donne pas de date : on ne la redemande pas à chaque fois
            if not name:
                continue
            price = parse_gog_price(_json(GOG_PRICES.format(pid, cc), fetch=fetch), cur)
        except WishlistError:
            continue   # un produit retiré du catalogue ne bloque pas les autres
        tags, image, demo = (old["tags"], old["image"], old["demo_url"]) \
            if old and old["tags"] and old["image"] and old["demo_url"] else fetch_gog_tags(pid, name, fetch=fetch)
        _save(con, "gog", pid, name, url, 0, *price, release=rel, release_text=rtext,
              tags=tags or (old["tags"] if old else ""), image=image or (old["image"] if old else ""),
              demo=demo or (old["demo_url"] if old else ""))
        con.commit()          # pas de verrou d'écriture gardé pendant les requêtes réseau suivantes
        n += 1
    early = gog_early_access_ids(fetch) if ids else None
    if early is not None:
        for pid in ids:
            _set_early_access(con, "gog", pid, pid in early)
    _prune(con, "gog", set(ids))
    con.commit()
    return n


# ---------- Epic Games Store : via la session de Heroic ----------
EPIC_GRAPHQL = "https://store.epicgames.com/graphql"
EPIC_FIELDS = """title releaseDate productSlug urlSlug
  keyImages { type url }
  price(country: $c) { totalPrice { discountPrice originalPrice currencyCode } }
  offerMappings { pageSlug pageType }
  catalogNs { mappings(pageType: "productHome") { pageSlug } }
  tags { name groupName }"""
EPIC_WISHLIST_Q = ("query($c: String!, $l: String) { Wishlist { wishlistItems { elements { offerId namespace "
                   "offer(locale: $l) { " + EPIC_FIELDS + " } } } } }")
EPIC_SEARCH_Q = ("query($c: String!, $l: String, $k: String) { Catalog { searchStore(keywords: $k, count: 20, "
                 "country: $c, locale: $l, category: \"games/edition/base\") { elements { id namespace "
                 + EPIC_FIELDS + " } } } }")


def epic_session():
    """Jeton d'accès Epic de Heroic (Legendary) ; None sans session. On ne le RAFRAÎCHIT jamais : Epic
    ferait tourner le jeton de rafraîchissement et Heroic perdrait sa connexion. Heroic le renouvelle seul."""
    for d in platform.legendary_dirs():
        try:
            u = json.loads((d / "user.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(u, dict) or not u.get("access_token"):
            continue
        try:
            until = datetime.datetime.fromisoformat(str(u.get("expires_at")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            until = 0
        if until <= time.time() + 60:
            raise WishlistError(tr("Epic: session expired, open Heroic to renew it"))
        return u["access_token"]
    return None


def _epic_query(query, variables, token=None, fetch=None):
    body = json.dumps({"query": query, "variables": variables}).encode()
    headers = {"Content-Type": "application/json", "User-Agent": ITCH_UA}
    if token:
        headers["Cookie"] = f"EPIC_EG1={token}"     # le magasin lit la session dans ce cookie
    if fetch:
        return fetch(EPIC_GRAPHQL, {**headers, "_body": body})
    req = urllib.request.Request(EPIC_GRAPHQL, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise WishlistError(tr("Wishlist: network error ({code})", code=e.code), e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WishlistError(tr("Wishlist: unreachable ({e})", e=e)) from e
    except ValueError as e:
        raise WishlistError(tr("Wishlist: unexpected answer")) from e


def parse_epic_offer(o, cur):
    """Champs d'une offre Epic : (titre, adresse, prix, normal, réduction, devise, sortie, texte, tags, image)."""
    slug = o.get("productSlug") or next((m.get("pageSlug") for m in o.get("offerMappings") or []
                                         if m.get("pageType") == "productHome"), None) \
        or next((m.get("pageSlug") for m in ((o.get("catalogNs") or {}).get("mappings") or [])), None) \
        or o.get("urlSlug") or ""
    url = f"https://store.epicgames.com/{'fr' if get_lang() == 'fr' else 'en-US'}/p/{slug}" if slug else ""
    tp = ((o.get("price") or {}).get("totalPrice") or {})
    if tp.get("currencyCode") == cur and isinstance(tp.get("discountPrice"), int):
        price, regular = tp["discountPrice"], tp.get("originalPrice") or tp["discountPrice"]
        disc = round(100 - price * 100 / regular) if regular > price > 0 else 0
    else:
        price, regular, disc, cur = -1, -1, 0, ""
    rel, rtext = 0, ""
    try:
        dt = datetime.datetime.fromisoformat(str(o.get("releaseDate")).replace("Z", "+00:00"))
        if dt.year >= 2099:
            rtext = "Coming soon"        # Epic note « à venir » par une date fictive lointaine
        else:
            rel = int(dt.timestamp())
    except ValueError:
        pass
    if rtext or rel > time.time():
        price, regular, disc, cur = -1, -1, 0, ""    # pas encore sorti : le prix d'Epic est factice (0 ou autre)
    tags = clean_tags(t.get("name") for t in o.get("tags") or [] if t.get("groupName") == "genre")
    imgs = {i.get("type"): i.get("url") for i in o.get("keyImages") or [] if i.get("url")}
    image = next((imgs[k] for k in ("OfferImageTall", "DieselStoreFrontTall", "Thumbnail") if k in imgs), "")
    if image.startswith("https://"):
        image += ("&" if "?" in image else "?") + "h=180&w=120&resize=1"
    return o.get("title") or "", url, price, regular, disc, cur, rel, rtext, tags, image


def sync_epic(con, fetch=None):
    token = epic_session()
    if not token:
        return 0
    data = _epic_query(EPIC_WISHLIST_Q, {"c": country(con), "l": "en-US"}, token, fetch)
    wl = (((data or {}).get("data") or {}).get("Wishlist") or {}).get("wishlistItems")
    if wl is None:            # réponse d'erreur (session refusée…) : ne surtout pas vider la liste
        raise WishlistError(tr("Epic: wishlist unavailable, log in again in Heroic"))
    keep, n = set(), 0
    for el in wl.get("elements") or []:
        o = el.get("offer") or {}
        ext = f"{el.get('namespace')}:{el.get('offerId')}"
        title, url, price, regular, disc, cur, rel, rtext, tags, image = parse_epic_offer(o, currency(con))
        if not title:
            continue
        keep.add(ext)
        _save(con, "epic", ext, title, url, 0, price, regular, disc, cur, release=rel, release_text=rtext,
              tags=tags, image=image, demo="-")
        n += 1
    _prune(con, "epic", keep)
    con.commit()
    return n


def find_epic_price(name, cc, cur, fetch=None):
    """(id, url, prix, normal, réduction) du jeu au même titre exact sur l'Epic Games Store, ou None.
    Pas encore sorti : prix -1, suivi de la sortie (epoch, texte)."""
    data = _epic_query(EPIC_SEARCH_Q, {"c": cc, "l": "en-US", "k": name}, None, fetch)
    key = norm_name(name)
    for o in ((((data or {}).get("data") or {}).get("Catalog") or {}).get("searchStore") or {}).get("elements") or []:
        if norm_name(o.get("title")) != key:
            continue
        title, url, price, regular, disc, c, rel, rtext, *_ = parse_epic_offer(o, cur)
        when = (rel, rtext) if rtext or rel > time.time() else ()
        if not url or (price < 0 and not when):
            return None
        return (f"{o.get('namespace')}:{o.get('id')}", url, price, regular, disc, *when)
    return None


# ---------- itch.io : une collection publique choisie par l'utilisateur ----------
def itch_collection_id(text):
    """Identifiant numérique d'une collection d'après son adresse (itch.io/c/<id>/<nom>) ; None sinon."""
    m = re.search(r"itch\.io/c/(\d+)", text or "") or re.fullmatch(r"\s*(\d+)\s*", text or "")
    return m.group(1) if m else None


def get_itch_collection(con):
    return get_setting(con, "wishlist_itch_collection")


def set_itch_collection(con, text):
    """Mémorise la collection ('' l'oublie) ; ValueError si l'adresse n'en est pas une."""
    text = (text or "").strip()
    cid = itch_collection_id(text) if text else ""
    if text and not cid:
        raise WishlistError(tr("not an itch.io collection link (https://itch.io/c/…)"))
    set_setting(con, "wishlist_itch_collection", cid or "")
    if not cid:
        _prune(con, "itch", set())
        con.commit()


class _ItchCells(HTMLParser):
    """Jeux d'une page de collection : [adresse, titre, genre, prix, remise] ; `next` si une page suit.

    Le prix (« $5.99 ») et la remise (« -20% ») sont les étiquettes de la cellule ; un jeu sans étiquette de
    prix est gratuit ou à prix libre."""

    def __init__(self):
        super().__init__()
        self.games, self.next, self._cur = [], False, None
        self._field = None               # index de la donnée en cours de lecture (2 genre, 3 prix, 4 remise)
        self.images, self._thumb = {}, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and a.get("rel") == "next":
            self.next = True
        cls = (a.get("class") or "").split()
        if tag == "div" and self.games:  # genre, prix, remise : rattachés au dernier titre lu (l'ordre varie)
            for name, idx in (("game_genre", 2), ("price_value", 3), ("sale_tag", 4)):
                if name in cls:
                    self._field = idx
        if tag == "a" and a.get("href") and "thumb_link" in (a.get("class") or "").split():
            self._thumb = a["href"]       # la vignette porte l'adresse du jeu : l'image s'y rattache sans ambiguïté
        if tag == "img" and self._thumb:
            self.images.setdefault(self._thumb, a.get("data-lazy_src") or a.get("src") or "")
        if tag == "a" and a.get("href"):
            c = (a.get("class") or "").split()
            if "game_title" in c or ("title" in c and "game_link" in c):
                self._cur = [a["href"], ""]

    def handle_data(self, data):
        if self._cur is not None:
            self._cur[1] += data
        elif self._field is not None:
            self.games[-1][self._field] += data

    def handle_endtag(self, tag):
        if tag == "div":
            self._field = None
        if tag == "a" and self._thumb:
            self._thumb = None
        if tag == "a" and self._cur:
            self.games.append([self._cur[0], " ".join(self._cur[1].split()), "", "", ""])
            self._cur = None


def parse_itch_collection(html):
    p = _ItchCells()
    p.feed(html)
    return [(u, t, " ".join(g.split()), p.images.get(u, ""), pr.strip(), sale.strip())
            for u, t, g, pr, sale in p.games if u.startswith("https://") and ".itch.io/" in u and t], p.next


_ITCH_CURRENCIES = {"$": "USD", "€": "EUR", "£": "GBP"}


def parse_itch_price(text):
    """(centimes, devise) d'une étiquette de prix itch.io (« $5.99 », « $10 », « €4,99 ») ; None si illisible."""
    m = re.search(r"[\d.,]+", text or "")
    cur = next((c for sym, c in _ITCH_CURRENCIES.items() if sym in (text or "")), "")
    if not m or not cur:
        return None
    num = m[0].rstrip(".,")
    if re.search(r"[.,]\d{2}$", num):
        cents = int(re.sub(r"\D", "", num))
    else:
        cents = int(re.sub(r"\D", "", num) or 0) * 100
    return cents, cur


def itch_price(price_text, sale_text, cur):
    """(prix, prix normal, remise, devise) à enregistrer pour un jeu itch.io. Sans étiquette de prix, le jeu
    est à prix libre (« Pay what you want ») : compté à 0, dans la devise courante pour être comparé."""
    parsed = parse_itch_price(price_text) if price_text else None
    if parsed is None:
        return (-1, -1, 0, "") if price_text else (0, 0, 0, cur)
    cents, pcur = parsed
    m = re.search(r"(\d+)\s*%", sale_text or "")
    disc = int(m[1]) if m and 0 < int(m[1]) < 100 else 0
    regular = round(cents * 100 / (100 - disc)) if disc else cents
    return cents, regular, disc, pcur


_MONTHS = {m: i for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                       "September", "October", "November", "December"), 1)}


def parse_itch_release(html):
    """Epoch de la ligne « Release date » (sinon « Published ») d'une page de jeu itch.io ; 0 si absente.
    Les mois sont lus à la main : `strptime` dépend de la langue du système."""
    for label in ("Release date", "Published"):
        m = re.search(r"<td[^>]*>\s*" + label + r"\s*</td>\s*<td[^>]*>\s*<abbr title=\"(\d{1,2}) (\w+) (\d{4}) @ (\d{1,2}):(\d{2})",
                      html or "")
        if m and m[2] in _MONTHS:
            dt = datetime.datetime(int(m[3]), _MONTHS[m[2]], int(m[1]), int(m[4]), int(m[5]),
                                   tzinfo=datetime.timezone.utc)
            return int(dt.timestamp())
    return 0


def fill_itch_releases(con, fetch=None, limit=300, delay=0.5):
    """Date de sortie et accès anticipé (« In development ») des jeux itch.io, lus sur leur page : une fois
    (« - » quand elle ne donne pas de date), puis tous les 7 jours tant que le jeu est en développement."""
    now = int(time.time())
    rows = con.execute("SELECT id, url, release, early_access FROM wishlist WHERE source='itch' AND url != '' AND "
                       "(ea_fetched=0 OR (release=0 AND release_text='') OR (early_access=1 AND ea_fetched < ?)) "
                       "ORDER BY ea_fetched LIMIT ?", (now - 7 * 86400, limit)).fetchall()
    n = 0
    for r in rows:
        try:
            raw = (fetch or _fetch)(r["url"], {"User-Agent": ITCH_UA})
        except urllib.error.HTTPError as e:
            if e.code not in (404, 410):
                break               # limitation ou blocage : on reprendra au prochain passage
            raw = b""
        except (urllib.error.URLError, TimeoutError, OSError):
            break
        page = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
        rel = parse_itch_release(page) or r["release"]
        early = parse_itch_in_development(page)          # None : page non reconnue, on garde l'ancien état
        con.execute("UPDATE wishlist SET release=?, release_text=?, early_access=?, ea_fetched=? WHERE id=?",
                    (rel, "" if rel else "-", r["early_access"] if early is None else int(early), now, r["id"]))
        con.commit()
        n += 1
        time.sleep(delay)
    return n


def sync_itch(con, fetch=None):
    cid = get_itch_collection(con)
    if not cid:
        return 0
    games, seen = {}, set()
    for page in range(1, 41):         # borné : une collection de 1 200 jeux au plus
        # l'adresse porte déjà le nom final : un autre nom est redirigé vers /discoveries en perdant ?page=
        url = ITCH_COLLECTION.format(cid, "discoveries") + (f"?page={page}" if page > 1 else "")
        try:
            raw = (fetch or _fetch)(url, {"User-Agent": ITCH_UA})
        except urllib.error.HTTPError as e:
            if e.code == 404 and page > 1:
                break                 # la dernière page annonce une suivante qui n'existe pas : fin de la liste
            if e.code == 404:
                raise WishlistError(tr("itch.io: collection not found or private")) from e
            raise WishlistError(tr("Wishlist: network error ({code})", code=e.code)) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise WishlistError(tr("Wishlist: unreachable ({e})", e=e)) from e
        found, more = parse_itch_collection(raw if isinstance(raw, str) else raw.decode("utf-8", "replace"))
        new = {u: (t, g, im, pr, sa) for u, t, g, im, pr, sa in found if u not in seen}
        if not new:
            break
        seen.update(new)
        games.update(new)
        for u, t, g, im, pr, sa in found:  # une même vue peut répéter un jeu : on garde ce qui a été trouvé
            if u in games and (g or im or pr or sa):
                o = games[u]
                games[u] = (o[0], g or o[1], im or o[2], pr or o[3], sa or o[4])
        if not more:
            break
    cur = currency(con)
    # la collection ne donne pas les dates : on garde celles déjà lues sur les pages des jeux
    dates = {r["ext_id"]: (r["release"], r["release_text"]) for r in
             con.execute("SELECT ext_id, release, release_text FROM wishlist WHERE source='itch'")}
    for u, (t, g, im, pr, sa) in games.items():
        price, regular, disc, pcur = itch_price(unescape(pr), unescape(sa), cur)
        rel, rtext = dates.get(u, (0, ""))
        _save(con, "itch", u, unescape(t), u, 0, price, regular, disc, pcur, release=rel, release_text=rtext,
              tags=clean_tags([unescape(g)] if g else []),
              image=im if im.startswith("https://") else "")
    _prune(con, "itch", set(games))
    con.commit()
    fill_itch_releases(con, fetch=fetch)
    return len(games)


# ---------- comparaison : le prix des autres magasins, même hors de leur liste de souhaits ----------
GOG_SEARCH = ("https://catalog.gog.com/v1/catalog?limit=48&productType=in:game&locale=en-US"
              "&countryCode={}&currencyCode={}&query=like:{}")
STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/?term={}&l=english&cc={}"
COMPARE_STORES = ("steam", "gog", "epic")
PRICE_TTL, MISS_TTL = 86400, 14 * 86400


def _cents(text):
    try:
        return int(round(float(text) * 100))
    except (TypeError, ValueError):
        return None


def find_gog_price(name, cc, cur, fetch=None):
    """(id, url, prix, normal, réduction) du jeu au même titre exact sur GOG, ou None."""
    d = _json(GOG_SEARCH.format(cc, cur, urllib.parse.quote(name)), fetch=fetch)
    key = norm_name(name)
    for p in d.get("products") or []:
        if norm_name(p.get("title")) != key:
            continue
        money = (p.get("price") or {})
        final, base = _cents((money.get("finalMoney") or {}).get("amount")), _cents((money.get("baseMoney") or {}).get("amount"))
        if final is None or (money.get("finalMoney") or {}).get("currency") != cur:
            return None
        base = base if base is not None else final
        return (str(p["id"]), p.get("storeLink") or "", final, base,
                round(100 - final * 100 / base) if base > final > 0 else 0)
    return None


def find_steam_price(name, cc, cur, fetch=None):
    """Idem sur Steam (recherche du magasin, titre exact)."""
    d = _json(STEAM_SEARCH.format(urllib.parse.quote(name), cc), fetch=fetch)
    key = norm_name(name)
    for it in d.get("items") or []:
        pr = it.get("price") or {}
        if norm_name(it.get("name")) != key or pr.get("currency") != cur or "final" not in pr:
            continue
        final, base = int(pr["final"]), int(pr.get("initial") or pr["final"])
        return (str(it["id"]), f"https://store.steampowered.com/app/{it['id']}/", final, base,
                round(100 - final * 100 / base) if base > final > 0 else 0)
    return None


def compare_prices(con, fetch=None, limit=300, delay=0.15, progress=None):
    """Pour chaque jeu souhaité quelque part, cherche son prix sur Steam et GOG quand il n'y est pas souhaité.
    Ces lignes (`listed` = 0) ne servent qu'à comparer : prix rafraîchi chaque jour, absence revérifiée
    toutes les deux semaines (au plus `limit` rafraîchissements par passage). Seuls les titres EXACTEMENT identiques sont retenus, pour ne jamais comparer
    deux jeux différents. Renvoie le nombre de recherches faites."""
    cc, cur, now = country(con), currency(con), int(time.time())
    have = {}                               # (magasin, nom normalisé) → ligne existante
    for r in con.execute("SELECT id, source, name, url, price, fetched, listed FROM wishlist"):
        have.setdefault((r["source"], norm_name(r["name"])), r)
    groups = [g for g in wishlist_groups(con)]
    keys = {g["key"] for g in groups}
    for r in con.execute("SELECT id, source, name, listed FROM wishlist WHERE listed=0").fetchall():
        if norm_name(r["name"]) not in keys:
            con.execute("DELETE FROM wishlist WHERE id=?", (r["id"],))    # plus souhaité nulle part : on oublie
    todo = []
    for g in groups:
        for store in COMPARE_STORES:
            row = have.get((store, g["key"]))
            if row is None:
                todo.append((0, g, store))
            elif not row["listed"]:
                age = now - row["fetched"]
                if age > (PRICE_TTL if row["price"] >= 0 or row["url"] else MISS_TTL):   # url : fiche trouvée
                    todo.append((1, g, store))
    # tout jeu jamais cherché l'est dans ce passage (sinon la comparaison resterait incomplète pendant des
    # lancements) ; seuls les rafraîchissements de prix sont plafonnés par `limit`
    first = [t for t in todo if t[0] == 0]
    todo = first + [t for t in todo if t[0] == 1][:limit]
    done, blocked = 0, set()
    for _prio, g, store in todo:
        if store in blocked:
            continue
        try:
            finder = {"gog": find_gog_price, "steam": find_steam_price, "epic": find_epic_price}[store]
            found = finder(g["name"], cc, cur, fetch=fetch)
        except WishlistError as e:
            if e.code in (400, 404):     # requête refusée pour CE titre (caractères, longueur…) : il compte comme absent
                found = None
            else:
                if progress:
                    progress(f"! {store}: {e}")
                blocked.add(store)
                continue
        if found:
            pid, url, price, regular, disc, *when = found
            rel, rtext = when or (0, "")
            con.execute("DELETE FROM wishlist WHERE source=? AND listed=0 AND ext_id LIKE 'n:%' AND name=?",
                        (store, g["name"]))
            _save(con, store, pid, g["name"], url, 0, price, regular, disc, cur, release=rel, release_text=rtext,
                  listed=0)
        else:                                # absent (ou titre différent) : on le note pour ne pas redemander
            _save(con, store, "n:" + g["key"], g["name"], "", 0, -1, -1, 0, "", listed=0)
        con.commit()
        done += 1
        time.sleep(delay)
    _hide_unreleased_prices(con, now)
    return done


def _unreleased(e, now):
    """Sortie future, datée ou non (« À déterminer », « Coming soon »)."""
    return e["release"] > now if e["release"] else e["release_text"] not in ("", "-")


def _hide_unreleased_prices(con, now):
    """Un jeu pas encore sorti chez l'un des magasins n'a pas de vrai prix ailleurs : les fiches trouvées pour
    comparer perdent leur prix et reprennent sa sortie (« Bientôt »)."""
    soon = {}
    for r in con.execute("SELECT name, release, release_text FROM wishlist ORDER BY listed, release").fetchall():
        if _unreleased(r, now):
            soon[norm_name(r["name"])] = (r["release"], r["release_text"])      # la liste souhaitée l'emporte
    for r in con.execute("SELECT id, name FROM wishlist WHERE listed=0 AND url != ''").fetchall():
        when = soon.get(norm_name(r["name"]))
        if when:
            con.execute("UPDATE wishlist SET price=-1, regular=-1, discount=0, currency='', release=?, "
                        "release_text=? WHERE id=?", (*when, r["id"]))
    con.commit()


def wishlist_sync_all(con, fetch=None, progress=None):
    """Synchronise les magasins qui le permettent ; renvoie {magasin: nombre | message d'erreur}."""
    out = {}
    con.execute("PRAGMA busy_timeout = 30000")   # une autre instance de Ludodex peut écrire en même temps
    for src, fn in (("steam", sync_steam), ("gog", sync_gog), ("epic", sync_epic), ("itch", sync_itch)):
        try:
            out[src] = fn(con, fetch=fetch)
        except (WishlistError, GogError) as e:
            out[src] = str(e)
            if progress:
                progress(f"! {src}: {e}")
    try:
        out["compare"] = compare_prices(con, fetch=fetch, progress=progress)
    except (WishlistError, GogError) as e:
        out["compare"] = str(e)
    set_setting(con, "wishlist_synced", str(int(time.time())))
    return out


def sync_due(con):
    try:
        return time.time() - int(get_setting(con, "wishlist_synced") or 0) > SYNC_EVERY
    except ValueError:
        return True


# ---------- lecture : un jeu = une ligne, tous magasins confondus ----------
def norm_name(name):
    s = unicodedata.normalize("NFKD", re.sub("[™®©]", "", name or "")).casefold()
    return re.sub(r"[^a-z0-9]+", "", s)


def price_label(e):
    """Texte du bouton d'un magasin : prix (ou « Free to play » chez Steam), puis la sortie prévue s'il y a lieu."""
    free = {"steam": tr("Free to play"), "itch": tr("Pay what you want")}.get(e["source"])
    return " · ".join(t for t in (format_price(e["price"], e["currency"], free), release_label(e)) if t)


def format_price(cents, cur, free=None):
    """Prix affiché ; `free` remplace « Gratuit » pour un prix nul (« Free to play » chez Steam)."""
    if cents is None or cents < 0:
        return ""
    if cents == 0:
        return free or tr("Free")
    sym = SYMBOLS.get(cur, cur)
    txt = f"{cents / 100:.2f}"
    return f"{txt.replace('.', ',')} {sym}" if cur == "EUR" else f"{sym}{txt}"


def wishlist_groups(con):
    """[dict] : un par jeu, avec ses entrées par magasin et la moins chère (`best`) ; `owned` si le
    jeu est déjà dans la bibliothèque. Les prix ne se comparent que dans la devise courante."""
    cur = currency(con)
    owned = {norm_name(r["name"]) for r in con.execute("SELECT name FROM games")}
    groups, canon = {}, {}      # canon : « rpg » et « RPG » ne font qu'un tag (première graphie rencontrée)
    for r in con.execute("SELECT * FROM wishlist ORDER BY listed DESC, id"):
        if not r["listed"] and (norm_name(r["name"]) not in groups or (r["price"] < 0 and not release_label(r))):
            continue                # comparaison : seulement pour un jeu réellement souhaité, avec prix ou sortie
        g = groups.setdefault(norm_name(r["name"]), {"key": norm_name(r["name"]), "name": r["name"],
                                                     "entries": [], "added": 0})
        g["entries"].append(dict(r))
        g["added"] = max(g["added"], r["added"])
        g.setdefault("tags", set()).update(canon.setdefault(t.casefold(), t) for t in r["tags"].split(",") if t)
    out = []
    for g in groups.values():
        priced = [e for e in g["entries"] if e["price"] >= 0 and e["currency"] == cur]
        g["best"] = min(priced, key=lambda e: e["price"]) if priced else None
        g["discount"] = max((e["discount"] for e in g["entries"]), default=0)
        g["owned"] = g["key"] in owned
        g["early_access"] = any(e["early_access"] for e in g["entries"])
        g["entries"].sort(key=lambda e: (e["price"] < 0, e["price"]))
        out.append(g)
    return out


# ---------- jaquettes (petites, téléchargées à part) ----------
def wishlist_cover_file(url):
    """Fichier local d'une jaquette de souhait (peut ne pas exister encore)."""
    from .covers import covers_dir
    return covers_dir() / "wishlist" / (hashlib.sha1(url.encode()).hexdigest()[:20] + ".jpg")


def group_image(g):
    """Adresse de la jaquette à montrer pour un jeu : la première trouvée, dans l'ordre des magasins."""
    return next((e["image"] for e in g["entries"] if e.get("image")), "")


def strictly_best(g):
    """L'entrée au prix le plus bas SI elle bat nettement les autres prix comparables (même devise) ;
    None s'il y a égalité ou rien à comparer."""
    priced = [e for e in g["entries"] if e["price"] >= 0 and e["currency"] == (g["best"] or {}).get("currency")]
    if len(priced) < 2:
        return None
    low = min(e["price"] for e in priced)
    winners = [e for e in priced if e["price"] == low]
    return winners[0] if len(winners) == 1 else None


def group_demo(g):
    """Lien vers la démo d'un jeu (celle du premier magasin qui en annonce une), '' s'il n'y en a pas."""
    return next((e["demo_url"] for e in g["entries"] if e["demo_url"].startswith("https://")), "")


def _demo_key(url):
    """Clé d'un lien de démo : « steam:<appid> » ou « gog:<nom> » ; None pour tout autre lien."""
    m = re.search(r"store\.steampowered\.com/app/(\d+)", url or "")
    if m:
        return "steam:" + m[1]
    m = re.search(r"gog\.com/(?:[a-z-]+/)?game/([^/?#]+)", url or "")
    return "gog:" + m[1] if m else None


def owned_demo_keys(con):
    """Clés des jeux de la bibliothèque qui peuvent être une démo de souhait (Steam par appid, GOG par nom)."""
    keys = set()
    for r in con.execute("SELECT source, ext_id, store_url FROM games WHERE source IN ('steam', 'heroic')"):
        if r["source"] == "steam":
            keys.add("steam:" + str(r["ext_id"]))
        else:
            k = _demo_key(r["store_url"])
            if k:
                keys.add(k)
    return keys


def demo_in_library(url, owned):
    """Vrai si la démo à ce lien est déjà dans la bibliothèque (installée ou non)."""
    return _demo_key(url) in owned


def wishlist_covers_todo(con):
    """[adresse] des jaquettes à télécharger : ni en cache, ni déjà reconnues introuvables."""
    out = []
    for r in con.execute("SELECT DISTINCT image FROM wishlist WHERE image != ''"):
        f = wishlist_cover_file(r["image"])
        if not f.exists() and not f.with_suffix(".none").exists():
            out.append(r["image"])
    return out


def download_cover(image, fetch=None):
    """Octets de la première adresse qui répond (`image` peut en lister plusieurs, séparées par « | ») ;
    None si aucune ne répond."""
    for url in image.split("|"):
        try:
            data = (fetch or _fetch)(url, {})
            if data:
                return data
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
    return None


def tag_counts(groups):
    """[(tag, nombre de jeux)] sur toute la liste, du plus fréquent au moins fréquent."""
    n = {}
    for g in groups:
        for t in g["tags"]:
            n[t] = n.get(t, 0) + 1
    return sorted(n.items(), key=lambda kv: (-kv[1], kv[0].casefold()))


def filter_groups(groups, query="", tags=(), demo_only=False, store=None):
    """Garde les jeux dont le nom contient `query`, qui portent TOUS les `tags` choisis, dont une démo existe
    (si `demo_only`) et, si `store` est donné, souhaités dans ce magasin (un simple prix de comparaison
    ne compte pas)."""
    q = (query or "").strip().casefold()
    want = set(tags)
    return [g for g in groups if (not q or q in g["name"].casefold()) and want <= g["tags"]
            and (not demo_only or group_demo(g))
            and (not store or any(e["source"] == store and e["listed"] for e in g["entries"]))]


def group_release(g):
    """(date, sans_date) d'un jeu : la première date de sortie connue (0 sinon), et s'il est annoncé sans
    date précise (« À déterminer », « Coming soon »)."""
    date = min((e["release"] for e in g["entries"] if e["release"] > 0), default=0)
    return date, not date and any(e["release_text"] and e["release_text"] != "-" for e in g["entries"])


def _release_rank(g, now):
    """(rang, date) d'un jeu pour le tri par sortie : à venir (le plus proche d'abord), à venir sans date
    précise (« Q4 2026 », « Coming soon »), puis déjà sorti (le plus récent d'abord), puis inconnu."""
    d, undated = group_release(g)
    if d:
        return (0, d) if d > now else (2, -d)
    return (1, 0) if undated else (3, 0)


def sort_groups(groups, how="name", now=None):
    if how == "discount":
        return sorted(groups, key=lambda g: (-g["discount"], g["name"].casefold()))
    if how == "price":
        return sorted(groups, key=lambda g: (g["best"] is None, g["best"]["price"] if g["best"] else 0,
                                             g["name"].casefold()))
    if how == "release":
        t = now or time.time()
        return sorted(groups, key=lambda g: (*_release_rank(g, t), g["name"].casefold()))
    if how == "added":
        return sorted(groups, key=lambda g: (-g["added"], g["name"].casefold()))
    return sorted(groups, key=lambda g: g["name"].casefold())


# ---------- export ----------
def _md(text):
    """Texte sûr dans une cellule de tableau Markdown : barres verticales et sauts de ligne neutralisés."""
    return re.sub(r"\s+", " ", str(text)).replace("\\", "\\\\").replace("|", "\\|").strip()


def wishlist_markdown(groups, now=None):
    """Liste de souhaits au format Markdown : un tableau, une ligne par jeu, dans l'ordre de `groups`
    (déjà filtrés et triés comme à l'écran). Chaque magasin est un lien vers sa fiche, avec son prix ;
    un magasin où le jeu n'est pas souhaité (simple prix de comparaison) est marqué en italique."""
    t = now or time.time()
    date = time.strftime("%d/%m/%Y" if get_lang() == "fr" else "%Y-%m-%d", time.localtime(t))
    lines = [f"# {tr('Wishlist')}", "",
             tr("{n} game(s)", n=len(groups)) + f" — {date}", ""]
    if not groups:
        return "\n".join(lines)
    lines += [f"| {tr('Game')} | {tr('Stores')} | {tr('Best price')} | {tr('Demo')} |",
              "|---|---|---|---|"]
    for g in groups:
        stores = []
        for e in g["entries"]:
            label = _md(STORE_LABEL.get(e["source"], e["source"]))
            if e["url"]:
                label = f"[{label}](<{e['url']}>)"
            price = price_label(e)
            if price:
                label += " " + _md(price) + (f" (−{e['discount']} %)" if e["discount"] > 0 else "")
            stores.append(label if e["listed"] else f"*{label}*")
        best = g["best"]
        best_txt = _md(format_price(best["price"], best["currency"])) if best else ""
        if best and best["discount"] > 0:
            best_txt += f" (−{best['discount']} %)"
        demo = group_demo(g)
        notes = ([tr("Early Access")] if g["early_access"] else []) + ([tr("In the library")] if g["owned"] else [])
        name = _md(g["name"]) + (f" ({_md(' · '.join(notes))})" if notes else "")
        demo_txt = f"[{_md(tr('Demo'))}](<{demo}>)" if demo else ""
        lines.append(f"| {name} | {'<br>'.join(stores)} | {best_txt} | {demo_txt} |")
    return "\n".join(lines) + "\n"
