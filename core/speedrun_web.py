"""speedrun_web.py — statistiques de speedrun exportées en page Web autonome (un seul fichier HTML,
sans script).

Pour chaque jeu qui a au moins un run : ses catégories, les chiffres de la page Speedrun, le tableau
des splits, la courbe des temps et les derniers runs. Rien de la machine n'est écrit dans le fichier
(ni chemin de log, ni chemin de vidéo, ni motifs de l'auto-splitter).
"""
import datetime
import html
import time

from i18n import get_lang, tr

from . import speedrun as SR
from .achievements_web import _cover_uri
from .owner import owned, owner

HISTORY_ROWS = 30


def _e(text):
    return html.escape(str(text))


def _date(ts, hour=True):
    return datetime.datetime.fromtimestamp(ts).strftime("%x %H:%M" if hour else "%x")


def _tiles(st):
    pb, sob = st["pb"], st["sum_of_best"]
    save = None if pb is None or sob is None else max(0, pb - sob)
    rate = f"{st['finished']} ({round(100 * st['finished'] / st['attempts'])} %)" if st["attempts"] else "0"
    tiles = ((tr("Personal best"), SR.format_time(pb)), (tr("Sum of best"), SR.format_time(sob)),
             (tr("Possible time save"), SR.format_time(save)), (tr("Attempts"), str(st["attempts"])),
             (tr("Finished runs"), rate), (tr("Time in runs"), SR.format_time(st["total_ms"], 0)))
    return '<div class="tiles">' + "".join(
        f'<div class="tile"><b>{_e(v)}</b><span>{_e(k)}</span></div>' for k, v in tiles) + "</div>"


def _splits(st):
    head = (tr("Name"), tr("PB time"), tr("PB segment"), tr("Best"), tr("Average"))
    rows = []
    for s in st["segments"]:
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


def speedrun_html(con, now=None, covers=True):
    title = owned(owner(con), "Speedruns", "{name}’s speedruns")
    body = []
    for g, cats in games(con):
        cover = _cover_uri(con, g["id"]) if covers else ""
        img = f'<img src="{cover}" alt="">' if cover else ""
        body.append(f'<section><h2>{img}<span>{_e(g["name"])}</span></h2>')
        for c, st in cats:
            summary = f"{tr('Personal best')} {SR.format_time(st['pb'])}" if st["pb"] is not None else \
                tr("No finished run yet")
            body.append(f'<details{" open" if len(cats) == 1 else ""}><summary><b>{_e(c["name"])}</b>'
                        f"<span>{_e(summary)}</span></summary>"
                        + _tiles(st) + _chart(st["history"]) + _splits(st) + _history(con, c["id"], st)
                        + "</details>")
        body.append("</section>")
    if not body:
        body.append(f'<p class="empty">{_e(tr("No run recorded yet."))}</p>')
    foot = tr("Generated by Ludodex on {date}", date=_date(now or time.time()))
    return (_TEMPLATE.replace("__LANG__", get_lang()).replace("__TITLE__", _e(title))
            .replace("__FOOT__", _e(foot)).replace("__BODY__", "".join(body)))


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
<h1>__TITLE__</h1>
__BODY__
<footer>__FOOT__</footer>
</body>
</html>
"""
