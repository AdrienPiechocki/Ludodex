"""speedrun_web.py — statistiques de speedrun exportées en page Web autonome (un seul fichier HTML),
facultativement « en direct » : la page relit alors ce que Ludodex publie sur le Worker (core/live.py).
Une page statique n'a aucun script.

Pour chaque jeu qui a au moins un run : ses catégories, les chiffres de la page Speedrun, le tableau
des splits, la courbe des temps et les derniers runs. Rien de la machine n'est écrit dans le fichier
(ni chemin de log, ni chemin de vidéo, ni motifs de l'auto-splitter).
"""
import datetime
import html
import json
import time

from i18n import get_lang, tr

from . import speedrun as SR
from .achievements_web import _cover_path, _cover_uri
from .live import add_missing_covers, record_page_covers
from .owner import owned, owner

HISTORY_ROWS = 30


def _e(text):
    return html.escape(str(text))


def _date(ts, hour=True):
    return datetime.datetime.fromtimestamp(ts).strftime("%x %H:%M" if hour else "%x")


def _tiles(st, wr=0):
    pb, sob = st["pb"], st["sum_of_best"]
    save = None if pb is None or sob is None else max(0, pb - sob)
    rate = f"{st['finished']} ({round(100 * st['finished'] / st['attempts'])} %)" if st["attempts"] else "0"
    tiles = ((tr("Personal best"), SR.format_time(pb)), (tr("Sum of best"), SR.format_time(sob)),
             (tr("Possible time save"), SR.format_time(save)), (tr("Attempts"), str(st["attempts"])),
             (tr("Finished runs"), rate), (tr("Time in runs"), SR.format_time(st["total_ms"], 0)))
    if wr:
        tiles += ((tr("World record"), SR.format_time(wr)),)
    return '<div class="tiles">' + "".join(
        f'<div class="tile"><b>{_e(v)}</b><span>{_e(k)}</span></div>' for k, v in tiles) + "</div>"


def _splits(st):
    head = (tr("Name"), tr("PB time"), tr("PB segment"), tr("Best"), tr("Average"))
    rows, group = [], None
    for s in st["segments"]:
        if s["group"] != group:
            group = s["group"]
            if group:
                rows.append(f'<tr class="grp"><td colspan="5">{_e(group)}</td></tr>')
        cells = (st["pb_times"].get(s["id"]), s["pb_segment"], s["best"], s["average"])
        gold = s["best"] is not None and s["pb_segment"] == s["best"]   # le PB tient le record de ce segment
        rows.append(f"<tr><td>{_e(s['name'])}</td>" + "".join(
            f'<td{" class=gold" if gold and i == 1 else ""}>{_e(SR.format_time(v))}</td>'
            for i, v in enumerate(cells)) + "</tr>")
    return (f'<h3>{_e(tr("Splits"))}</h3><div class="scroll"><table><tr>'
            + "".join(f"<th>{_e(h)}</th>" for h in head) + "</tr>" + "".join(rows) + "</table></div>")


def _chart(history):
    """Courbe des runs terminés (plus bas = plus rapide) ; les records successifs en or."""
    if len(history) < 2:
        return ""
    times = [ms for _s, ms in history]
    lo, hi = min(times), max(times)
    w, h, left, pad = 800, 180, 80, 16

    def x(i):
        return left + i * (w - left - pad) / (len(times) - 1)

    def y(ms):
        return pad + (hi - ms) / (hi - lo) * (h - 2 * pad) if hi > lo else h / 2

    labels = "".join(f'<text x="4" y="{y(ms) + 4:.1f}">{_e(SR.format_time(ms, 1))}</text>' for ms in sorted({lo, hi}))
    line = " ".join(f"{x(i):.1f},{y(ms):.1f}" for i, ms in enumerate(times))
    dots, best = [], None
    for i, (started, ms) in enumerate(history):
        record = best is None or ms < best
        best = ms if record else best
        dots.append(f'<circle cx="{x(i):.1f}" cy="{y(ms):.1f}" r="{5 if record else 3}"'
                    f'{" class=rec" if record else ""}><title>{_e(_date(started))} — {_e(SR.format_time(ms))}'
                    "</title></circle>")
    return (f'<h3>{_e(tr("Progress"))}</h3><svg viewBox="0 0 {w} {h}" role="img" aria-label="{_e(tr("Progress"))}">'
            f'{labels}<polyline points="{line}"/>{"".join(dots)}</svg>')


def _pace(rows):
    """Écart au record personnel du dernier run, split par split : une barre par split, verte en avance."""
    known = [r for r in rows if r["delta"] is not None]
    if len(known) < 2:
        return ""
    w, h, left, pad = 800, 180, 60, 16
    top = max(abs(r["delta"]) for r in known) or 1
    mid, step = h / 2, (w - left - pad) / len(rows)
    bars, names = [], []
    for i, r in enumerate(rows):
        if r["delta"] is None:
            continue
        hh = abs(r["delta"]) / top * (mid - pad)
        y = mid - hh if r["delta"] < 0 else mid
        seg = "" if r["segment_delta"] is None else f" ({SR.format_delta(r['segment_delta'])})"
        bars.append(f'<rect class="{"ahead" if r["delta"] <= 0 else "behind"}" x="{left + i * step + 2:.1f}" '
                    f'y="{y:.1f}" width="{max(step - 4, 1):.1f}" height="{max(hh, 1):.1f}">'
                    f'<title>{_e(r["name"])}: {_e(SR.format_delta(r["delta"]))}{_e(seg)}</title></rect>')
    return (f'<h3>{_e(tr("Gap to your personal best"))}</h3><svg viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="{_e(tr("Gap to your personal best"))}"><line x1="{left}" x2="{w - pad}" y1="{mid}" y2="{mid}" '
            f'class="axis"/><text x="4" y="{pad + 4}">{_e(SR.format_delta(-top))}</text>'
            f'<text x="4" y="{h - pad + 4}">{_e(SR.format_delta(top))}</text>{"".join(bars)}</svg>')


def _loss(loss):
    """Les splits où l'on perd le plus de temps (moyenne − meilleur) et ceux où l'on abandonne."""
    rows = [r for r in loss if r["loss"] or r["resets"]][:5]
    if not rows:
        return ""
    head = (tr("Name"), tr("Average loss"), tr("PB loss"), tr("Resets"))
    body = "".join(f"<tr><td>{_e(r['name'])}</td><td>{_e(SR.format_time(r['loss']))}</td>"
                   f"<td>{_e(SR.format_time(r['pb_loss']))}</td><td>{r['resets']} ({r['reset_pct']} %)</td></tr>"
                   for r in rows)
    return (f'<h3>{_e(tr("Where you lose time"))}</h3><div class="scroll"><table><tr>'
            + "".join(f"<th>{_e(h)}</th>" for h in head) + f"</tr>{body}</table></div>")


def _trend(tr_data):
    periods = [p for p in tr_data["periods"] if p["best"] is not None]
    if len(periods) < 2:
        return ""
    note = ""
    if tr_data["gain"]:
        note = f'<p class="note">{_e(tr("{time} gained since the first week", time=SR.format_time(abs(tr_data["gain"]), 1)))}</p>' \
            if tr_data["gain"] > 0 else ""
    rows = "".join(f"<tr><td>{_e(p['start'].strftime('%x'))}</td><td>{p['attempts']}</td>"
                   f"<td>{_e(SR.format_time(p['best']))}</td><td>{_e(SR.format_time(p['pb']))}</td></tr>"
                   for p in reversed(periods[-12:]))
    head = (tr("Week of"), tr("Attempts"), tr("Best"), tr("Personal best"))
    return (f'<h3>{_e(tr("Weekly progress"))}</h3>{note}<div class="scroll"><table><tr>'
            + "".join(f"<th>{_e(h)}</th>" for h in head) + f"</tr>{rows}</table></div>")


def _history(con, cid, st):
    rows = []
    for r in SR.runs(con, cid, limit=HISTORY_ROWS):
        if r["total_ms"]:
            result = SR.format_time(r["total_ms"]) + ("  🏆 PB" if r["id"] == st["pb_id"] else "")
        else:
            result = tr("Abandoned ({n}/{total} splits)", n=r["reached"], total=len(st["segments"]))
        rows.append(f"<tr><td>{_e(_date(r['started']))}</td><td>{_e(result)}</td></tr>")
    return f'<h3>{_e(tr("History"))}</h3><table>{"".join(rows)}</table>' if rows else ""


def games(con):
    """[(jeu, [(catégorie, stats)])] : les jeux courus, le plus récemment couru d'abord."""
    out = []
    rows = con.execute("SELECT g.id, g.name FROM games g JOIN speedrun_runs r ON r.game_id=g.id "
                       "GROUP BY g.id ORDER BY MAX(r.started) DESC, g.name COLLATE NOCASE").fetchall()
    for g in rows:
        cats = [(c, st) for c in SR.categories(con, g["id"]) if (st := SR.stats(con, c["id"]))["attempts"]]
        if cats:
            out.append((g, cats))
    return out


def _title(con):
    return owned(owner(con), "Speedruns", "{name}’s speedruns")


EXPORTED_KEY = "speedrun_page_covers"   # jaquettes de la dernière page « en direct » exportée


def _img(uri):
    return f'<img src="{uri}" alt="">' if uri else ""


def _sections(con, covers):
    """[(id du jeu, HTML de sa section)]."""
    out = []
    for g, cats in games(con):
        cover = _cover_uri(con, g["id"]) if covers else ""
        body = [f'<section data-game="{g["id"]}"><h2>{_img(cover)}<span>{_e(g["name"])}</span></h2>']
        for c, st in cats:
            summary = f"{tr('Personal best')} {SR.format_time(st['pb'])}" if st["pb"] is not None else \
                tr("No finished run yet")
            body.append(f'<details data-category="{c["id"]}"{" open" if len(cats) == 1 else ""}>'
                        f'<summary><b>{_e(c["name"])}</b><span>{_e(summary)}</span></summary>'
                        + _tiles(st, c["wr_ms"]) + _chart(st["history"]) + _pace(SR.pace(con, c["id"], st=st))
                        + _loss(SR.time_loss(con, c["id"], st)) + _trend(SR.trend(con, c["id"], "week"))
                        + _splits(st) + _history(con, c["id"], st)
                        + "</details>")
        body.append("</section>")
        out.append((g["id"], "".join(body)))
    return out


def _empty():
    return f'<p class="empty">{_e(tr("No run recorded yet."))}</p>'


def live_data(con, now=None):
    """Ce qui est publié sur le Worker : les sections de la page, avec les seules jaquettes qu'elle n'a pas
    (jeu couru pour la première fois, jaquette trouvée ou changée depuis l'export)."""
    sections = _sections(con, covers=False)
    out = {"updated": int(now or time.time()), "title": _title(con),
           "html": "".join(h for _g, h in sections) or _empty(), "games": [{"id": g} for g, _h in sections]}
    add_missing_covers(con, out, EXPORTED_KEY, lambda gid: _cover_path(con, gid),
                       lambda gid: _cover_uri(con, gid))
    covers = {g["id"]: g["cover"] for g in out.pop("games") if "cover" in g}
    if covers:
        out["html"] = "".join(h.replace("<h2>", "<h2>" + _img(covers.get(g, "")), 1) for g, h in sections)
    return out


def speedrun_html(con, now=None, covers=True, live_url=""):
    """`live_url` (adresse du Worker) : la page relit régulièrement les stats publiées par Ludodex."""
    now = int(now or time.time())
    title = _title(con)
    sections = _sections(con, covers)
    body = "".join(h for _g, h in sections) or _empty()
    if live_url and covers:
        record_page_covers(con, EXPORTED_KEY, [{"id": g, "cover": "<img " in h.split("</h2>")[0]}
                                               for g, h in sections], lambda gid: _cover_path(con, gid))
    foot = tr("Generated by Ludodex on {date}", date=_date(now))
    script = ""
    if live_url:
        cfg = {"url": live_url.rstrip("/") + "/speedrun", "exported": now, "lang": get_lang(),
               "updated": tr("Updated by Ludodex on {date}")}
        script = _LIVE_SCRIPT.replace("__CONFIG__", json.dumps(cfg).replace("<", "\\u003c"))
    return (_TEMPLATE.replace("__LANG__", get_lang()).replace("__TITLE__", _e(title))
            .replace("__FOOT__", _e(foot)).replace("__SCRIPT__", script).replace("__BODY__", body))


# Les jaquettes de la page sont reprises (sauf si la publication en apporte une), et les catégories dépliées le restent. La dernière version
# reçue est gardée dans le navigateur : un rechargement ne revient pas aux chiffres de l'export.
_LIVE_SCRIPT = """<script>
"use strict";
(() => {
  const C = __CONFIG__;
  const KEY = "ludodex-live:" + C.url;
  const main = document.getElementById("games");
  let last = 0;
  function apply(L) {
    if (!L || typeof L.html !== "string" || !(L.updated >= C.exported) || L.updated === last) return false;
    last = L.updated;
    const next = document.createElement("template");
    next.innerHTML = L.html;
    for (const section of next.content.querySelectorAll("section[data-game]")) {
      const cover = main.querySelector('section[data-game="' + section.dataset.game + '"] h2 img');
      if (cover && !section.querySelector("h2 img")) section.querySelector("h2").prepend(cover.cloneNode());
    }
    for (const d of next.content.querySelectorAll("details[data-category]")) {
      const old = main.querySelector('details[data-category="' + d.dataset.category + '"]');
      if (old) d.open = old.open;
    }
    main.replaceChildren(next.content);
    document.getElementById("title").textContent = L.title;
    document.title = "Ludodex — " + L.title;
    document.getElementById("foot").textContent =
      C.updated.replace("{date}", new Date(L.updated * 1000).toLocaleString(C.lang));
    return true;
  }
  async function pull() {
    try {
      const r = await fetch(C.url, { cache: "no-store", credentials: "omit" });
      if (!r.ok) return;
      const L = await r.json();
      if (apply(L)) localStorage.setItem(KEY, JSON.stringify(L));
    } catch (_) { /* hors ligne, Worker injoignable ou stockage refusé : la page garde son contenu */ }
  }
  try { apply(JSON.parse(localStorage.getItem(KEY))); } catch (_) { /* pas de copie */ }
  pull();
  setInterval(() => { if (!document.hidden) pull(); }, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pull(); });
  addEventListener("online", pull);
})();
</script>"""


_TEMPLATE = """<!DOCTYPE html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ludodex — __TITLE__</title>
<style>
  :root { color-scheme: light dark; --bg: #fafafa; --fg: #1d1d20; --card: #fff; --dim: #6b6b72;
          --line: #e3e3e6; --accent: #614d8f; --gold: #a97800; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #1e1e24; --fg: #f2f2f5; --card: #2a2a33; --dim: #9a9aa8; --line: #3a3a45;
            --accent: #8e6fd1; --gold: #f5c443; }
  }
  * { box-sizing: border-box; }
  body { margin: 0 auto; max-width: 860px; padding: 16px; font: 15px/1.4 system-ui, sans-serif;
         background: var(--bg); color: var(--fg); }
  .kicker { margin: 0; color: var(--dim); font-size: .8rem; letter-spacing: .08em; text-transform: uppercase; }
  h1 { margin: 0 0 20px; font-size: 1.6em; }
  h2 { display: flex; gap: 10px; align-items: center; font-size: 1.3em; margin: 28px 0 10px; }
  h2 img { width: 36px; height: 50px; border-radius: 4px; object-fit: cover; }
  h3 { font-size: 1em; margin: 18px 0 6px; }
  details { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 10px 14px;
            margin-bottom: 8px; }
  summary { cursor: pointer; }
  summary span { color: var(--dim); margin-left: 10px; font-variant-numeric: tabular-nums; }
  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; margin-top: 12px; }
  .tile { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; }
  .tile b { display: block; font-size: 1.25em; font-variant-numeric: tabular-nums; }
  .tile span { color: var(--dim); font-size: .8em; }
  .scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
  th, td { text-align: right; padding: 4px 8px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  th { color: var(--dim); font-weight: 500; font-size: .8em; }
  th:first-child, td:first-child { text-align: left; }
  td.gold { color: var(--gold); font-weight: 600; }
  tr.grp td { text-align: left; color: var(--dim); font-size: .8em; text-transform: uppercase; letter-spacing: .06em; }
  .note { color: var(--dim); margin: 0 0 6px; }
  svg rect.ahead { fill: #2e9d62; }
  svg rect.behind { fill: #d0453b; }
  svg line.axis { stroke: var(--line); stroke-width: 1; }
  svg { width: 100%; height: auto; }
  svg text { fill: var(--dim); font-size: 12px; }
  svg polyline { fill: none; stroke: var(--accent); stroke-width: 2; }
  svg circle { fill: var(--accent); }
  svg circle.rec { fill: var(--gold); }
  .empty { color: var(--dim); text-align: center; padding: 40px 0; }
  footer { color: var(--dim); font-size: .75em; text-align: center; padding-top: 20px; }
</style>
</head>
<body>
<p class="kicker">Ludodex</p>
<h1 id="title">__TITLE__</h1>
<main id="games">__BODY__</main>
<footer id="foot">__FOOT__</footer>
__SCRIPT__
</body>
</html>
"""
