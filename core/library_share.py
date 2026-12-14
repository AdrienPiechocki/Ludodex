"""library_share.py — partager sa bibliothèque : page Web autonome et « code Ludodex ».

Le code Ludodex sert à trouver les jeux qu'on a en commun avec quelqu'un d'autre. Il ne contient
pas les noms, seulement une empreinte courte (4 octets de SHA-256) du nom normalisé de chaque jeu :
celui qui le reçoit retrouve, parmi SES jeux, ceux dont l'empreinte y figure. Il ne voit donc que
les jeux en commun. Une empreinte n'est pas un secret pour autant : avec une liste de noms de jeux,
on peut tester un par un ceux que le code contient.

Le code est autonome (aucun serveur) : « LDX1. » suivi des empreintes triées, en base64 URL.
"""
import base64
import hashlib
import html
import json
import time

from i18n import get_lang, tr
from .covers import cover_file
from .db import AUTO_SOURCES
from .export import _thumb_jpeg
from .live import add_missing_covers, record_page_covers
from .owner import owned, owner
from .stats import fmt_minutes, playtimes, status_label
from .wishlist import norm_name

PREFIX = "LDX1."
HASH_BYTES = 4
MAX_GAMES = 100_000
THUMB = (120, 168)                 # vignette de la page Web (affichée en 120×168 au plus)
SOURCE_LABELS = dict(AUTO_SOURCES)
EXPORTED_KEY = "library_page_covers"   # jaquettes de la dernière page « en direct » exportée


class CodeError(ValueError):
    pass


def library_games(con):
    """Jeux de la bibliothèque à partager : ni masqués, ni retirés."""
    return con.execute("SELECT * FROM games WHERE hidden=0 AND removed=0 ORDER BY name COLLATE NOCASE").fetchall()


def game_key(name):
    """Identité d'un jeu entre deux bibliothèques : le nom sans ™, ponctuation, accents ni casse. « Demo »
    est gardé : avoir la démo d'un jeu, ce n'est pas avoir le jeu."""
    return norm_name(name or "")


def _digest(key):
    return hashlib.sha256(("ludodex:" + key).encode("utf-8")).digest()[:HASH_BYTES]


def make_code(con):
    """Code Ludodex de la bibliothèque (une ligne)."""
    hashes = sorted({_digest(k) for g in library_games(con) if (k := game_key(g["name"]))})
    return PREFIX + base64.urlsafe_b64encode(b"".join(hashes)).decode("ascii").rstrip("=")


def parse_code(text):
    """Empreintes d'un code Ludodex (espaces et retours à la ligne ignorés) ; CodeError s'il est invalide."""
    s = "".join((text or "").split())
    if not s.startswith(PREFIX):
        raise CodeError(tr("not a Ludodex code (it starts with {prefix})", prefix=PREFIX))
    body = s[len(PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (ValueError, TypeError) as e:
        raise CodeError(tr("damaged Ludodex code")) from e
    if not raw or len(raw) % HASH_BYTES or len(raw) // HASH_BYTES > MAX_GAMES:
        raise CodeError(tr("damaged Ludodex code"))
    return {raw[i:i + HASH_BYTES] for i in range(0, len(raw), HASH_BYTES)}


def compare(con, text):
    """(jeux en commun, nombre de jeux du code) : les jeux de CETTE bibliothèque présents dans le code,
    un par identité (le premier par ordre alphabétique), triés par nom."""
    theirs = parse_code(text)
    seen, common = set(), []
    for g in library_games(con):
        k = game_key(g["name"])
        if k and k not in seen and _digest(k) in theirs:
            seen.add(k)
            common.append(g)
    return common, len(theirs)


# ---------- page Web ----------

def _cover_uri(g):
    f = cover_file(g)
    data = _thumb_jpeg(f, THUMB, 72) if f else None
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii") if data else ""


def shared_collections(con, games):
    """[{id, name, n, group, platform}] des collections à proposer dans la page, et {id de jeu: [id de collection]}.

    Même ordre que la barre latérale de Ludodex : « Favoris » en tête, puis les manuelles, puis les
    automatiques (plateformes, démos, accès anticipé) ; `sep` marque le début d'un groupe (un séparateur
    le précède). Une collection sans aucun jeu partagé (tous masqués, par ex.) n'est pas proposée."""
    from .game_collections import collection_game_ids, list_collections
    shared = {g["id"] for g in games}
    cols, of_game = [], {}
    for c in sorted(list_collections(con), key=lambda c: c["auto_source"] != "favorite"):   # « Favoris » en tête
        ids = collection_game_ids(con, c["id"]) & shared
        if not ids:
            continue
        group = "fav" if c["auto_source"] == "favorite" else c["kind"]
        cols.append({"id": c["id"], "name": tr(c["name"]) if c["kind"] == "auto" else c["name"], "n": len(ids),
                     "group": group, "platform": c["auto_source"] in SOURCE_LABELS})
        for gid in ids:
            of_game.setdefault(gid, []).append(c["id"])
    return cols, of_game


def _rows_by_id(con):
    return {g["id"]: g for g in library_games(con)}


def live_data(con, now=None):
    """Contenu publié sur le Worker : les données de la page, plus les jaquettes qu'elle n'a pas."""
    d = page_data(con, now, covers=False)
    out = {"updated": d["exported"], "collections": d["collections"], "games": d["games"]}
    rows = _rows_by_id(con)
    return add_missing_covers(con, out, EXPORTED_KEY, lambda gid: cover_file(rows[gid]),
                              lambda gid: _cover_uri(rows[gid]))


def page_data(con, now=None, covers=True):
    rows = library_games(con)
    cols, of_game = shared_collections(con, rows)
    pts = playtimes(con, now)        # même règle que Ludodex : temps du magasin, sinon celui des sessions
    games = []
    for g in rows:
        pt = pts.get(g["id"], g["playtime_min"])
        games.append({
            "id": g["id"], "installed": bool(g["installed"]),
            "name": g["name"], "source": SOURCE_LABELS.get(g["source"], g["source"]),
            "status": g["status"], "statusLabel": status_label(g["status"]),
            "playtime": pt, "playtimeLabel": fmt_minutes(pt) if pt else "",
            "last": g["last_played"], "cover": _cover_uri(g) if covers else "", "cols": of_game.get(g["id"], []),
        })
    labels = ("Library", "Search games…", "Sort", "Name", "Play time", "Last played", "All statuses",
              "All games", "Collections", "{n} game(s)", "{shown} of {total} game(s)", "Ludodex code",
              "Paste this code in Ludodex (Library → Share → Compare) to see the games you have in common.",
              "Copy", "Copied", "Last played: {date}", "Installed", "Not installed", "All",
              "Updated {date}",
              "Click: only this collection · Shift+click: exclude it · Right click: add / remove it")
    texts = {k: tr(k) for k in labels}
    texts["Library"] = owned(owner(con), "Library", "{name}’s library")
    return {"exported": int(now or time.time()), "lang": get_lang(), "code": make_code(con), "live": "",
            "labels": texts, "collections": cols, "games": games}


def _json_for_script(obj):
    return (json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def library_html(con, now=None, covers=True, live_url=""):
    """Page HTML autonome de la bibliothèque (jaquettes embarquées), avec son code Ludodex.

    `live_url` (adresse du Worker, cf. core/live.py) : la page relit régulièrement la bibliothèque que Ludodex
    y publie — jeux installés ou non, jeux ajoutés ou retirés — et se met à jour sans être réexportée."""
    data = page_data(con, now, covers)
    if live_url:
        data["live"] = live_url.rstrip("/") + "/library"
        rows = _rows_by_id(con)
        record_page_covers(con, EXPORTED_KEY, data["games"], lambda gid: cover_file(rows[gid]))
    return (_TEMPLATE.replace("__LANG__", data["lang"]).replace("__TITLE__", html.escape(data["labels"]["Library"]))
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
          --line: #e3e3e6; --accent: #614d8f; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #1e1e24; --fg: #f2f2f5; --card: #2a2a33; --dim: #9a9aa8; --line: #3a3a45; --accent: #8e6fd1; }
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
  .status { color: var(--dim); font-size: .85em; margin-top: 6px; }
  details { margin-top: 6px; font-size: .85em; color: var(--dim); }
  details textarea { width: 100%; height: 4.5em; font: 12px monospace; color: var(--fg); background: var(--card);
                     border: 1px solid var(--line); border-radius: 6px; padding: 6px; resize: vertical; }
  .layout { display: flex; align-items: flex-start; }
  nav { flex: 0 0 210px; position: sticky; top: var(--hh, 120px); max-height: calc(100vh - var(--hh, 120px));
        overflow-y: auto; padding: 10px 8px; border-right: 1px solid var(--line); }
  nav h2 { margin: 2px 8px 6px; font-size: .95em; }
  .col { display: flex; gap: 8px; align-items: center; justify-content: space-between; padding: 7px 10px;
         border-radius: 8px; cursor: pointer; user-select: none; -webkit-user-select: none; }
  .col:hover { background: color-mix(in srgb, currentColor 8%, transparent); }
  .col .n { color: var(--dim); font-size: .85em; }
  .col .l { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .col.empty .l, .col.empty .n { opacity: .45; }
  .col.on { background: var(--accent); color: #fff; }
  .col.on .n { color: inherit; opacity: .8; }
  .col.off { background: color-mix(in srgb, #d33 25%, transparent); }
  .col.off .l { text-decoration: line-through; }
  hr.sep { border: 0; border-top: 1px solid var(--line); margin: 6px 8px; }
  main { flex: 1; min-width: 0; padding: 16px; display: grid; gap: 14px;
         grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); }
  @media (max-width: 640px) {
    .layout { display: block; }
    nav { position: static; max-height: 40vh; border-right: 0; border-bottom: 1px solid var(--line); }
  }
  .game { min-width: 0; }
  .cover { display: block; width: 100%; aspect-ratio: 120 / 168; object-fit: cover; border-radius: 8px;
           background: var(--line); }
  .name { font-weight: 600; font-size: .9em; margin-top: 6px; overflow: hidden; text-overflow: ellipsis;
          white-space: nowrap; }
  body.loading main, body.loading nav, body.loading .wrap { visibility: hidden; }
  .game.off .cover { filter: grayscale(1); opacity: .55; }
  .meta { color: var(--dim); font-size: .78em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
</head>
<body>
<header>
  <p class="kicker">Ludodex</p>
  <h1 id="title"></h1>
  <div class="tools">
    <input type="search" id="q">
    <select id="sort"></select>
    <select id="statusf"></select>
    <select id="instf"></select>
  </div>
  <details><summary id="codeh"></summary><p id="codehelp"></p>
    <textarea id="code" readonly></textarea> <button id="copy"></button></details>
  <div class="status" id="count"></div>
</header>
<div class="layout">
<nav id="cols"></nav>
<main id="list"></main>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const t = (k, v = {}) => (D.labels[k] || k).replace(/\{(\w+)\}/g, (_, n) => n in v ? v[n] : "{" + n + "}");
const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props);
                                           n.append(...kids.filter(k => k != null && k !== "")); return n; };
function fill(sel, first, values) {
  sel.add(new Option(first, ""));
  for (const [v, l] of values) sel.add(new Option(l, v));
}
document.title = "Ludodex — " + t("Library");
$("title").textContent = t("Library");
$("q").placeholder = t("Search games…");
$("sort").title = t("Sort");
for (const [k, l] of [["name", "Name"], ["playtime", "Play time"], ["last", "Last played"]]) $("sort").add(new Option(t(l), k));
const statuses = new Map(D.games.map(g => [g.status, g.statusLabel]));
fill($("statusf"), t("All statuses"), [...statuses].sort((a, b) => a[1].localeCompare(b[1], D.lang)));
const instOpts = [["", "All"], ["1", "Installed"], ["0", "Not installed"]];
for (const [v, l] of instOpts) $("instf").add(new Option(t(l), v));
// Noms listés dans l'infobulle d'un jeu : sans les collections de plateforme, sa source y est déjà.
const tipNames = list => new Map(list.filter(c => !c.platform).map(c => [c.id, c.name]));
let colName = tipNames(D.collections);
// Même comportement que la barre latérale de Ludodex : clic = isoler, Maj+clic = exclure,
// clic droit = ajouter / retirer de la sélection ; « Tous les jeux » réinitialise.
let selected = new Set(), excluded = new Set();
const rows = new Map();
function buildNav() {
  const nav = $("cols");
  nav.title = t("Click: only this collection · Shift+click: exclude it · Right click: add / remove it");
  const row = (cid, name, n) => {
    const num = el("span", { className: "n", textContent: String(n) });
    const r = el("div", { className: "col", tabIndex: 0 }, el("span", { className: "l", textContent: name }), num);
    r._n = num;
    r.onclick = e => click(cid, e.shiftKey ? "exclude" : "isolate");
    r.oncontextmenu = e => { e.preventDefault(); click(cid, "toggle"); };
    r.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); click(cid, "isolate"); } };
    rows.set(cid, r);
    return r;
  };
  rows.clear();
  const kids = [el("h2", { textContent: t("Collections") }), row(null, t("All games"), D.games.length)];
  let prev = "fav";
  for (const c of D.collections) {
    if (c.group !== prev) kids.push(el("hr", { className: "sep" }));
    prev = c.group;
    kids.push(row(c.id, c.name, c.n));
  }
  nav.replaceChildren(...kids);
  nav.hidden = !D.collections.length;
  highlight();
}
function click(cid, how) {
  if (cid === null) { selected = new Set(); excluded = new Set(); }
  else if (how === "isolate") { selected = new Set([cid]); excluded = new Set(); }
  else if (how === "toggle") {
    if (selected.has(cid)) selected.delete(cid); else { selected.add(cid); excluded.delete(cid); }
  } else if (excluded.has(cid)) excluded.delete(cid);
  else { excluded.add(cid); selected.delete(cid); }
  render();
}
function highlight() {
  for (const [cid, r] of rows) {
    r.classList.toggle("on", cid === null ? !selected.size && !excluded.size : selected.has(cid));
    r.classList.toggle("off", cid !== null && excluded.has(cid));
  }
}
buildNav();
$("codeh").textContent = t("Ludodex code");
$("codehelp").textContent = t("Paste this code in Ludodex (Library → Share → Compare) to see the games you have in common.");
$("code").value = D.code;
$("copy").textContent = t("Copy");
$("copy").onclick = async () => {
  try { await navigator.clipboard.writeText(D.code); } catch (_) { $("code").select(); document.execCommand("copy"); }
  $("copy").textContent = t("Copied");
  setTimeout(() => $("copy").textContent = t("Copy"), 1500);
};
const when = s => s ? new Date(s * 1000).toLocaleDateString(D.lang) : "";
function render() {
  const q = $("q").value.trim().toLocaleLowerCase(), st = $("statusf").value, inst = $("instf").value;
  highlight();
  // Les compteurs de la barre suivent les filtres (recherche, statut, installé), pas le choix des collections.
  const base = D.games.filter(g => (!q || g.name.toLocaleLowerCase().includes(q)) && (!st || g.status === st)
                                   && (!inst || g.installed === (inst === "1")));
  const counts = new Map([[null, base.length]]);
  for (const g of base) for (const id of g.cols) counts.set(id, (counts.get(id) || 0) + 1);
  for (const [cid, r] of rows) { r._n.textContent = String(counts.get(cid) || 0); r.classList.toggle("empty", !counts.get(cid)); }
  const games = base.filter(g => (!selected.size || g.cols.some(id => selected.has(id)))
                                    && !g.cols.some(id => excluded.has(id)));
  const byName = (a, b) => a.name.localeCompare(b.name, D.lang, { sensitivity: "base" });
  const how = $("sort").value;
  games.sort(how === "playtime" ? (a, b) => b.playtime - a.playtime || byName(a, b)
           : how === "last" ? (a, b) => b.last - a.last || byName(a, b) : byName);
  // jeux installés regroupés devant les non installés (le tri choisi joue à l'intérieur de chaque groupe)
  games.sort((a, b) => b.installed - a.installed);
  $("list").replaceChildren(...games.map(g => {
    const cover = g.cover ? el("img", { className: "cover", src: g.cover, alt: "", loading: "lazy" })
                          : el("div", { className: "cover" });
    const meta = [g.source, g.installed ? "" : t("Not installed"), g.statusLabel, g.playtimeLabel].filter(Boolean).join(" · ");
    const cols = g.cols.map(id => colName.get(id)).filter(Boolean).join(", ");
    const tip = [g.name, meta, cols, g.last ? t("Last played: {date}", { date: when(g.last) }) : ""].filter(Boolean).join("\n");
    return el("div", { className: "game" + (g.installed ? "" : " off"), title: tip }, cover, el("div", { className: "name", textContent: g.name }),
              el("div", { className: "meta", textContent: meta }));
  }));
  $("count").textContent = (D.live ? t("Updated {date}", { date: new Date(D.exported * 1000).toLocaleString(D.lang) }) + " — " : "")
    + (games.length === D.games.length ? t("{n} game(s)", { n: D.games.length })
    : t("{shown} of {total} game(s)", { shown: games.length, total: D.games.length }));
}
for (const id of ["q", "sort", "statusf", "instf"]) $(id).addEventListener("input", render);

// Version « en direct » (Worker) : Ludodex y publie la bibliothèque à chaque import ou changement. Les jaquettes
// de la page sont gardées ; la publication n'apporte que celles qui lui manquent.
function applyLive(L) {
  if (!L || !Array.isArray(L.games) || !(L.updated >= D.exported) || L.updated === lastApplied) return false;
  lastApplied = L.updated;
  const covers = new Map(D.games.map(g => [g.id, g.cover]));
  D.games = L.games.map(g => Object.assign(g, { cover: g.cover || covers.get(g.id) || "" }));
  D.collections = L.collections || [];
  D.exported = L.updated;
  colName = tipNames(D.collections);
  const ids = new Set(D.collections.map(c => c.id));
  selected = new Set([...selected].filter(i => ids.has(i)));
  excluded = new Set([...excluded].filter(i => ids.has(i)));
  buildNav();
  render();
  return true;
}
// Dernière version publiée gardée dans ce navigateur : au rechargement la page repart d'elle (pas de retour,
// un instant, aux valeurs de l'export). Sans copie (première visite), la page attend le Worker, 2,5 s au plus.
const LK = "ludodex-live:" + D.live;
const readCache = () => { try { return JSON.parse(localStorage.getItem(LK)); } catch (_) { return null; } };
const writeCache = L => { try { localStorage.setItem(LK, JSON.stringify(L)); } catch (_) { /* stockage plein ou refusé */ } };
let lastApplied = 0;
function settle() { document.body.classList.remove("loading"); }
async function pull() {
  try {
    const r = await fetch(D.live, { cache: "no-store", credentials: "omit" });
    if (r.ok) { const L = await r.json(); if (applyLive(L)) writeCache(L); }
  } catch (_) { /* hors ligne ou Worker injoignable : la page garde son contenu */ }
  settle();
}
function startLive() {
  const c = readCache();
  if (!c || !applyLive(c)) { document.body.classList.add("loading"); setTimeout(settle, 2500); }
}
if (D.live) {
  startLive();
  pull();
  setInterval(() => { if (!document.hidden) pull(); }, 15000);   // sans rechargement de la page
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pull(); });
  addEventListener("online", pull);
}
const hh = () => document.documentElement.style.setProperty("--hh", document.querySelector("header").offsetHeight + "px");
addEventListener("resize", hh);
hh();
render();
</script>
</body>
</html>
"""
