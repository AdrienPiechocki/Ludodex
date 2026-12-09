"""wishlist_web.py — export de la liste de souhaits en page Web autonome (un seul fichier HTML).

La page embarque les jeux et leurs prix au moment de l'export, se filtre et se trie sans réseau, et sait
actualiser les prix Steam et GOG depuis le navigateur. Ces magasins n'autorisent pas les requêtes venues
d'une autre page (CORS) : l'actualisation passe par un proxy, choisi à l'export par celui qui partage la page
(sans proxy, la page n'offre pas d'actualisation). Epic (session nécessaire) et itch.io (page entière à lire)
gardent les prix de l'export.

Facultativement « en direct » (Worker Cloudflare, cf. core/live.py) : la page relit la liste que Ludodex y publie
après chaque synchronisation, et se met à jour sans être réexportée.
"""
import html
import json
import time

from i18n import get_lang, tr
from .owner import owned
from .wishlist import STORE_LABEL, group_demo, group_image, group_release, release_label

# Libellés traduits au moment de l'export : la page n'a pas accès au module i18n.
_LABELS = ("Wishlist", "Search games…", "Sort", "Name", "Price", "Discount", "Date added", "Release date",
           "All stores",
           "Refresh prices", "Country", "Free", "Free to play", "Pay what you want",
           "In your library", "Early Access", "Demo", "not in your wishlist there", "No link",
           "Prices from {date}", "Prices refreshed on {date}", "Refreshing… {done}/{total}",
           "Refresh failed: {e}", "Next refresh available on {date}", "{n} game(s)", "{shown} of {total} game(s)")

COUNTRIES = ("FR", "BE", "DE", "ES", "IT", "NL", "CH", "GB", "US", "CA")


def _entry(e):
    """Entrée d'un magasin, réduite à ce que la page affiche ou actualise."""
    ext = str(e["ext_id"])
    refreshable = e["source"] in ("steam", "gog") and ext.isdigit()
    return {"source": e["source"], "store": STORE_LABEL.get(e["source"], e["source"]), "url": e["url"],
            "price": e["price"], "regular": e["regular"], "discount": e["discount"], "currency": e["currency"],
            "listed": bool(e["listed"]), "id": ext if refreshable else "", "release": release_label(e)}


def _game(g):
    date, undated = group_release(g)
    return {"name": g["name"], "owned": bool(g["owned"]), "added": g["added"], "date": date, "undated": undated,
            "early": g["early_access"],
            "image": group_image(g).split("|")[0], "demo": group_demo(g),
            "entries": [_entry(e) for e in g["entries"]]}


def games_data(groups):
    return [_game(g) for g in groups]


# Libellés qui désignent le propriétaire de la liste : (texte sans nom, texte avec son nom).
_OWNED = {"Wishlist": ("Wishlist", "{name}’s wishlist"),
          "In your library": ("In your library", "In {name}’s library"),
          "not in your wishlist there": ("not in your wishlist there", "not in {name}’s wishlist there")}


def page_data(groups, now=None, country="FR", currency="EUR", proxy="", owner=""):
    """Données embarquées dans la page (sérialisables en JSON)."""
    return {
        "exported": int(now or time.time()), "lang": get_lang(), "country": country, "currency": currency,
        "proxy": proxy or "", "countries": list(COUNTRIES), "live": "",
        "labels": {k: owned(owner, *_OWNED[k]) if k in _OWNED else tr(k) for k in _LABELS},
        "games": games_data(groups),
    }


def live_data(con, now=None):
    """Ce que Ludodex publie sur le Worker : toute la liste (la page filtre et trie elle-même)."""
    from .wishlist import currency, wishlist_groups
    return {"updated": int(now or time.time()), "currency": currency(con), "games": games_data(wishlist_groups(con))}


def _json_for_script(obj):
    """JSON sûr dans une balise <script> : « </script> » ou « <!-- » ne peuvent pas la refermer."""
    return (json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def wishlist_html(groups, now=None, country="FR", currency="EUR", proxy="", live_url="", owner=""):
    """Page HTML complète, autonome (aucune ressource locale), pour les jeux `groups` dans cet ordre.
    `live_url` (adresse du Worker) : la page relit toutes les 15 s la liste publiée par Ludodex."""
    data = page_data(groups, now, country, currency, proxy, owner)
    if live_url:
        data["live"] = live_url.rstrip("/") + "/wishlist"
    title = html.escape(data["labels"]["Wishlist"])
    return (_TEMPLATE.replace("__LANG__", data["lang"]).replace("__TITLE__", title)
            .replace("__DATA__", _json_for_script(data)))


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Ludodex — __TITLE__</title>
<style>
  :root { color-scheme: light dark; --bg: #fafafa; --fg: #1d1d20; --card: #fff; --dim: #6b6b72;
          --line: #e3e3e6; --accent: #3584e4; --good: #26a269; --sale: #c01c28; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #1e1e22; --fg: #ececef; --card: #2a2a30; --dim: #a0a0a8; --line: #3a3a42;
            --accent: #78aeed; --good: #57e389; --sale: #ff7b7b; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; font: 15px/1.4 system-ui, sans-serif; background: var(--bg); color: var(--fg); }
  header { position: sticky; top: 0; z-index: 1; background: var(--bg); border-bottom: 1px solid var(--line);
           padding: 12px 16px; }
  .kicker { margin: 0; color: var(--dim); font-size: .8rem; letter-spacing: .08em; text-transform: uppercase; }
  h1 { margin: 0 0 8px; font-size: 1.6em; }
  .tools { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  input, select, button { font: inherit; color: inherit; background: var(--card); border: 1px solid var(--line);
                          border-radius: 6px; padding: 5px 8px; }
  input[type=search] { flex: 1 1 220px; }
  button { cursor: pointer; }
  button:disabled { opacity: .5; cursor: default; }
  .status { color: var(--dim); font-size: .85em; margin-top: 6px; }
  main { max-width: 960px; margin: 0 auto; padding: 12px 16px 32px; }
  .game { display: flex; gap: 12px; align-items: center; background: var(--card); border: 1px solid var(--line);
          border-radius: 10px; padding: 8px; margin-bottom: 8px; }
  .game.owned { opacity: .6; }
  .cover { width: 48px; height: 67px; flex: none; border-radius: 6px; object-fit: cover; background: var(--line); }
  .info { flex: 1; min-width: 0; }
  .name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sub { color: var(--dim); font-size: .85em; }
  .stores { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
  .store { text-decoration: none; color: inherit; border: 1px solid var(--line); border-radius: 6px;
           padding: 3px 8px; font-size: .9em; white-space: nowrap; }
  a.store:hover { border-color: var(--accent); }
  .store.unlisted { opacity: .6; font-style: italic; }
  .store.best { border-color: var(--good); color: var(--good); font-weight: 600; }
  .store.demo { border-color: var(--accent); color: var(--accent); }
  .off { color: var(--sale); margin-left: 4px; }
  .fresh { outline: 2px solid color-mix(in srgb, var(--accent) 40%, transparent); }
  @media (max-width: 600px) { .game { flex-wrap: wrap; } .stores { justify-content: flex-start; width: 100%; } }
</style>
</head>
<body>
<header>
  <p class="kicker">Ludodex</p>
  <h1 id="title"></h1>
  <div class="tools">
    <input type="search" id="q">
    <select id="sort"></select>
    <select id="store"></select>
    <select id="country"></select>
    <button id="refresh"></button>
  </div>
  <div class="status" id="status"></div>
</header>
<main id="list"></main>
<script id="data" type="application/json">__DATA__</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const L = D.labels;
const t = (k, v = {}) => (L[k] || k).replace(/\{(\w+)\}/g, (_, n) => n in v ? v[n] : "{" + n + "}");
const $ = id => document.getElementById(id);
const KEY = "ludodex-wishlist:";
const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(KEY + k);
                                 localStorage.setItem(KEY + k, v); } catch (_) { return null; } };

let country = store("country") || D.country;
let cache = {};                      // « steam:620 » → prix actualisé, pour le pays courant
let refreshedAt = 0;

function loadCache() {
  try { const c = JSON.parse(store("prices:" + country) || "{}"); cache = c.prices || {}; refreshedAt = c.at || 0; }
  catch (_) { cache = {}; refreshedAt = 0; }
  if (refreshedAt < D.exported) { cache = {}; refreshedAt = 0; }   // plus ancienne que la liste : périmée
}
function saveCache() { store("prices:" + country, JSON.stringify({ at: refreshedAt, prices: cache })); }

// Une actualisation par 24 h et par pays : la dernière (dans ce navigateur, pour ce pays), sinon l'export lui-même
// s'il porte sur ce pays. Un pays jamais actualisé et différent de celui de l'export n'attend pas.
const REFRESH_EVERY = 86400;
let unlockTimer = 0;
const nextRefresh = () => refreshedAt ? refreshedAt + REFRESH_EVERY
                                      : country === D.country ? D.exported + REFRESH_EVERY : 0;
function updateRefreshButton() {
  clearTimeout(unlockTimer);
  const wait = nextRefresh() * 1000 - Date.now();
  const btn = $("refresh");
  btn.disabled = wait > 0;
  btn.title = wait > 0 ? t("Next refresh available on {date}", { date: new Date(nextRefresh() * 1000)
                              .toLocaleString(D.lang, { dateStyle: "short", timeStyle: "short" }) }) : "";
  if (wait > 0) unlockTimer = setTimeout(updateRefreshButton, Math.min(wait + 500, 2 ** 31 - 1));
}

function money(cents, cur) {
  try { return new Intl.NumberFormat(D.lang, { style: "currency", currency: cur }).format(cents / 100); }
  catch (_) { return (cents / 100).toFixed(2) + " " + cur; }
}
function priceText(e) {
  if (e.price == null || e.price < 0) return "";
  if (e.price === 0)
    return e.source === "itch" ? t("Pay what you want") : e.source === "steam" ? t("Free to play") : t("Free");
  return money(e.price, e.currency);
}
// Prix à afficher : celui actualisé dans le navigateur s'il existe, sinon celui de l'export.
function current(e) {
  const c = e.id && cache[e.source + ":" + e.id];
  return c ? Object.assign({}, e, c, { fresh: true }) : e;
}
// Devise de comparaison : celle du pays après actualisation, sinon celle de l'export.
function mainCurrency() {
  for (const k in cache) if (cache[k].currency) return cache[k].currency;
  return D.currency;
}
function bestOf(entries) {
  const cur = mainCurrency();
  const priced = entries.filter(e => e.price >= 0 && (e.currency === cur || (e.price === 0 && e.source === "itch")));
  if (priced.length < 2) return { best: priced[0] || null, strict: null };
  const low = Math.min(...priced.map(e => e.price));
  const winners = priced.filter(e => e.price === low);
  return { best: winners[0], strict: winners.length === 1 ? winners[0] : null };
}

const SORTS = [["name", "Name"], ["price", "Price"], ["discount", "Discount"], ["added", "Date added"],
               ["release", "Release date"]];
function fillStores() {
  const sel = $("store"), keep = sel.value;
  sel.replaceChildren(new Option(t("All stores"), ""));
  const stores = [...new Set(D.games.flatMap(g => g.entries.filter(e => e.listed).map(e => e.store)))].sort();
  for (const s of stores) sel.add(new Option(s, s));
  sel.value = stores.includes(keep) ? keep : "";
}
function fillControls() {
  document.title = "Ludodex — " + t("Wishlist");
  $("title").textContent = t("Wishlist");
  $("q").placeholder = t("Search games…");
  $("sort").title = t("Sort");
  for (const [k, l] of SORTS) $("sort").add(new Option(t(l), k));
  $("sort").value = store("sort") || "name";
  fillStores();
  $("country").title = t("Country");
  for (const c of D.countries.includes(country) ? D.countries : [country, ...D.countries])
    $("country").add(new Option(c, c));
  $("country").value = country;
  $("refresh").textContent = t("Refresh prices");
  // sans proxy fourni à l'export, les magasins refusent les requêtes de la page : rien à actualiser
  $("refresh").hidden = $("country").hidden = !D.proxy;
  $("q").oninput = render;
  $("sort").onchange = () => { store("sort", $("sort").value); render(); };
  $("store").onchange = render;
  $("country").onchange = () => { country = $("country").value; store("country", country); loadCache(); render(); };
  $("refresh").onclick = refresh;
}

// Tri par sortie, comme dans Ludodex : à venir (le plus proche d'abord), à venir sans date précise, déjà sorti
// (le plus récent d'abord), puis inconnu.
function releaseRank(g, now) {
  if (g.date) return g.date > now ? [0, g.date] : [2, -g.date];
  return [g.undated ? 1 : 3, 0];
}

function view() {
  return D.games.map(g => {
    const entries = g.entries.map(current).sort((a, b) => (a.price < 0) - (b.price < 0) || a.price - b.price);
    const { best, strict } = bestOf(entries);
    const discount = Math.max(0, ...entries.map(e => e.discount || 0));
    return Object.assign({}, g, { entries, best, strict, discount });
  });
}

function render() {
  const q = $("q").value.trim().toLocaleLowerCase();
  const st = $("store").value;
  const all = view();
  let games = all.filter(g => (!q || g.name.toLocaleLowerCase().includes(q)) &&
                              (!st || g.entries.some(e => e.store === st && e.listed)));
  const byName = (a, b) => a.name.localeCompare(b.name, D.lang, { sensitivity: "base" });
  const how = $("sort").value;
  const now = Date.now() / 1000;
  const byRelease = (a, b) => {
    const x = releaseRank(a, now), y = releaseRank(b, now);
    return x[0] - y[0] || x[1] - y[1] || byName(a, b);
  };
  games.sort(how === "release" ? byRelease
           : how === "price" ? (a, b) => (!a.best) - (!b.best) || (a.best && b.best ? a.best.price - b.best.price : 0) || byName(a, b)
           : how === "discount" ? (a, b) => b.discount - a.discount || byName(a, b)
           : how === "added" ? (a, b) => b.added - a.added || byName(a, b) : byName);
  const list = $("list");
  list.replaceChildren(...games.map(card));
  const count = games.length === all.length ? t("{n} game(s)", { n: all.length })
                                            : t("{shown} of {total} game(s)", { shown: games.length, total: all.length });
  const when = d => new Date(d * 1000).toLocaleString(D.lang, { dateStyle: "short", timeStyle: "short" });
  updateRefreshButton();
  status(count + " — " + (refreshedAt ? t("Prices refreshed on {date}", { date: when(refreshedAt) })
                                      : t("Prices from {date}", { date: when(D.exported) })));
}

function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids.filter(k => k != null && k !== ""));
  return n;
}

function card(g) {
  const cover = g.image ? el("img", { className: "cover", src: g.image, alt: "", loading: "lazy" })
                        : el("div", { className: "cover" });
  if (g.image) cover.onerror = () => cover.replaceWith(el("div", { className: "cover" }));
  const sub = [g.early ? t("Early Access") : "", g.owned ? t("In your library") : ""].filter(Boolean).join(" · ");
  const info = el("div", { className: "info" }, el("div", { className: "name", textContent: g.name, title: g.name }),
                  sub ? el("div", { className: "sub", textContent: sub }) : null);
  const stores = el("div", { className: "stores" });
  for (const e of g.entries) {
    const price = [priceText(e), e.release].filter(Boolean).join(" · ");
    const node = el(e.url ? "a" : "span", { className: "store", textContent: e.store + (price ? " · " + price : "") });
    if (e.discount > 0 && e.price > 0) node.append(el("span", { className: "off", textContent: "−" + e.discount + " %" }));
    if (e.url) Object.assign(node, { href: e.url, target: "_blank", rel: "noopener noreferrer" });
    node.title = e.url ? (e.listed ? "" : t("not in your wishlist there")) : t("No link");
    if (!e.listed) node.classList.add("unlisted");
    if (g.strict === e) node.classList.add("best");
    if (e.fresh) node.classList.add("fresh");
    stores.append(node);
  }
  if (g.demo) stores.append(el("a", { className: "store demo", textContent: t("Demo"), href: g.demo,
                                      target: "_blank", rel: "noopener noreferrer" }));
  return el("div", { className: "game" + (g.owned ? " owned" : "") }, cover, info, stores);
}

function status(text) { $("status").textContent = text; }

// « {url} » dans l'adresse du proxy : remplacé par l'adresse encodée ; sinon l'adresse est ajoutée telle quelle.
function viaProxy(url) {
  const p = D.proxy.trim();
  if (!p) return url;
  return p.includes("{url}") ? p.replace("{url}", encodeURIComponent(url)) : p + url;
}
async function getJSON(url) {
  const r = await fetch(viaProxy(url), { credentials: "omit", referrerPolicy: "no-referrer" });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

async function pool(items, n, fn) {
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => {
    while (i < items.length) await fn(items[i++]);
  }));
}

function steamPrice(it) {
  const p = it && it.success && it.data && it.data.price_overview;
  if (!p) return null;               // gratuit, pas encore sorti ou inconnu : on garde le prix de l'export
  return { price: p.final, regular: p.initial, discount: p.discount_percent || 0, currency: p.currency };
}
function gogPrice(data, cur) {
  const prices = ((data && data._embedded) || {}).prices || [];
  const p = prices.find(x => x.currency && x.currency.code === cur) || prices[0];
  if (!p) return null;
  const final = parseInt(p.finalPrice, 10), base = parseInt(p.basePrice, 10);
  if (isNaN(final) || isNaN(base)) return null;
  return { price: final, regular: base, discount: base > final && final > 0 ? Math.round(100 - final * 100 / base) : 0,
           currency: p.currency.code };
}

async function refresh() {
  const btn = $("refresh");
  if (Date.now() < nextRefresh() * 1000) return updateRefreshButton();
  btn.disabled = true;
  const ids = { steam: new Set(), gog: new Set() };
  for (const g of D.games) for (const e of g.entries) if (e.id) ids[e.source].add(e.id);
  const steam = [...ids.steam], gog = [...ids.gog];
  const batches = [];
  for (let i = 0; i < steam.length; i += 40) batches.push(steam.slice(i, i + 40));
  const total = batches.length + gog.length;
  let done = 0, ok = 0, lastErr = null;
  const fresh = {};
  const step = () => status(t("Refreshing… {done}/{total}", { done: ++done, total }));
  status(t("Refreshing… {done}/{total}", { done: 0, total }));
  await pool(batches, 2, async ids => {
    try {
      const data = await getJSON("https://store.steampowered.com/api/appdetails?filters=price_overview&cc=" +
                                 country + "&appids=" + ids.join(","));
      for (const id of ids) { const p = steamPrice(data[id]); if (p) fresh["steam:" + id] = p; }
      ok++;
    } catch (e) { lastErr = e; }
    step();
  });
  const cur = Object.values(fresh)[0]?.currency || D.currency;
  await pool(gog, 4, async id => {
    try {
      const p = gogPrice(await getJSON("https://api.gog.com/products/" + id + "/prices?countryCode=" + country), cur);
      if (p) fresh["gog:" + id] = p;
      ok++;
    } catch (e) { lastErr = e; }
    step();
  });
  if (!ok) {
    updateRefreshButton();
    render();
    status(t("Refresh failed: {e}", { e: lastErr ? lastErr.message : "?" }));
    return;
  }
  cache = Object.assign(cache, fresh);
  refreshedAt = Math.floor(Date.now() / 1000);
  saveCache();
  updateRefreshButton();
  render();
}

// Version « en direct » (Worker) : Ludodex y publie la liste après chaque synchronisation. Dernière version
// gardée dans ce navigateur : au rechargement la page repart d'elle, sans retour aux valeurs de l'export.
const LK = "ludodex-live:" + D.live;
const readCache = () => { try { return JSON.parse(localStorage.getItem(LK)); } catch (_) { return null; } };
const writeCache = X => { try { localStorage.setItem(LK, JSON.stringify(X)); } catch (_) { /* stockage plein ou refusé */ } };
let lastApplied = 0;
function applyLive(X) {
  if (!X || !Array.isArray(X.games) || !(X.updated >= D.exported) || X.updated === lastApplied) return false;
  lastApplied = X.updated;
  D.games = X.games;
  D.exported = X.updated;
  if (X.currency) D.currency = X.currency;
  loadCache();
  fillStores();
  render();
  return true;
}
async function pull() {
  try {
    const r = await fetch(D.live, { cache: "no-store", credentials: "omit" });
    if (r.ok) { const X = await r.json(); if (applyLive(X)) writeCache(X); }
  } catch (_) { /* hors ligne ou Worker injoignable : la page garde son contenu */ }
}

loadCache();
fillControls();
if (D.live) { const c = readCache(); if (c) applyLive(c); }    // copie locale, avant le premier affichage
render();
if (D.live) {
  pull();
  setInterval(() => { if (!document.hidden) pull(); }, 15000);   // sans rechargement de la page
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pull(); });
  addEventListener("online", pull);
}
</script>
</body>
</html>
"""
