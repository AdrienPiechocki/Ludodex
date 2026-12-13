#!/usr/bin/env python3
"""export.py — rétrospective exportable : Web (HTML + CSS), PNG et PDF.

Une seule collecte (`collect`) alimente les trois formats, à partir des mêmes fonctions de
`stats` que la page Rétrospective : mêmes fusions de sessions, même seuil de masquage, mêmes
chiffres. Rien n'est recalculé ici, donc rien ne peut diverger de l'écran.

  - HTML : une page autonome, claire ou sombre selon le système, imprimable ; sans script, sauf
    la version « en direct » (`live_url`) qui affiche le jeu en cours et la dernière rétrospective
    publiée par Ludodex (`core.live`) ;
    le CSS est un fichier voisin (`<nom>.css`) ou intégré (`inline=True`) ;
  - PNG / PDF : dessinés avec Cairo (déjà requis par l'application), via `export_draw` ;
    le PDF est paginé en A4 sans couper un bloc en deux.

`export(con, kind, fmt, path, now=…)` : `now` permet d'exporter une période passée.
"""
import base64
import math
import datetime
import html
import json
import mimetypes
import pathlib
import time

from i18n import get_lang, tr
from . import stats as S
from .covers import cover_file
from .owner import owned, owner

KINDS = ("week", "month", "year")
FORMATS = ("html", "png", "pdf")
PIE_COLORS = ("#614d8f", "#4f9e6e", "#c9a227", "#c96a3d", "#4f7fc9", "#c264a1", "#8a7a5c", "#5c8a8a")
OTHER_COLOR = "#55555f"
MAX_EMBED_COVER = 3_000_000       # octets : repli sans outil de réduction ; au-delà, jaquette non embarquée
COVER_THUMB = (132, 186)          # vignette HTML (3× l'affichage 44×62 : nette sur écran HiDPI)
OTHER_COLOR = "#55555f"
_TIMELINES = {"week": S.week_timeline, "month": S.month_timeline, "year": S.year_timeline}
_TITLES = {"week": "This week", "month": "This month", "year": "This year"}


# ---------- collecte ----------

def vs_label(kind, now=None):
    """Référence des deltas : « 2025 », « Octobre », « Semaine dernière »."""
    if kind == "year":
        return str(S.previous_bounds(kind, now)[1].year)
    if kind == "month":
        return S.month_name(S.previous_bounds(kind, now)[0])
    return tr("Last week")


def delta(cur, prev, minutes=False, vs=None, invert=False):
    """(texte, sens) : sens = 'up' | 'down' | 'flat' (couleur : vert / rouge / neutre ; `invert` : plus = rouge)."""
    d = cur - prev
    if d == 0:
        return "—", "flat"
    up = d > 0
    val = S.fmt_minutes(abs(d)) if minutes else str(abs(d))
    text = f"{'▲' if up else '▼'} {'+' if up else '−'}{val}"
    if vs:
        text += f" {tr('vs {x}', x=vs)}"
    return text, ("down" if up else "up") if invert else ("up" if up else "down")


def rank_delta(g):
    if g["prev_rank"] is None:
        return f"★ {tr('New')}", "up"
    d = g["prev_rank"] - g["rank"]
    if d == 0:
        return "=", "flat"
    return f"{'▲' if d > 0 else '▼'} {abs(d)}", "up" if d > 0 else "down"


def _columns(kind, tl):
    """Colonnes de la frise, une ligne par jeu et par colonne (sessions cumulées)."""
    cols = tl["months"] if kind == "year" else tl["days"]
    out = []
    for c in cols:
        per = {}
        for e in c["entries"]:
            a = per.setdefault(e["name"], {"name": e["name"], "minutes": 0, "sessions": 0, "start": e["start"]})
            a["minutes"] += e["minutes"]
            a["sessions"] += 1
            a["start"] = min(a["start"], e["start"])
        games = sorted(per.values(), key=lambda a: (-a["minutes"], a["name"]))
        out.append({"date": c["date"], "label": S._col_label(kind, c["date"]),
                    "today": c["date"] == tl["today"] or (kind == "year" and c["date"].year == tl["today"].year
                                                          and c["date"].month == tl["today"].month),
                    "future": c["date"] > tl["today"], "games": games,
                    "total": sum(a["minutes"] for a in games)})
    return out


def collect(con, kind, now=None, game=None, top=None):
    """Toutes les données d'une rétrospective (week | month | year) en un dictionnaire."""
    if kind not in KINDS:
        raise ValueError(f"kind: {KINDS}")
    real = time.time()
    now = S.anchor_now(kind, now)        # n'importe quel jour de la période : on affiche toute la période
    past = datetime.date.fromtimestamp(now) < datetime.date.fromtimestamp(real)
    game = game or None
    tl = _TIMELINES[kind](con, now=now, game=game)
    start, end = S.period_bounds(kind, now)
    head, _unit = S._timeline_text[kind]
    top_data = S.top_games(con, kind, now, limit=top or S.retro_top(con), game=game)
    covers = {}
    for t in top_data["top"]:
        row = con.execute("SELECT * FROM games WHERE name=? ORDER BY id LIMIT 1", (t["name"],)).fetchone()
        f = cover_file(row) if row else None
        if f:
            covers[t["name"]] = str(f)
    return {
        "owner": owner(con),
        "kind": kind, "now": now, "start": start, "end": end, "game": game or "",
        "title": S.period_label(kind, start, end) if past else tr(_TITLES[kind]),
        "past": past,
        "head": tr(head, date=S._head_date(kind, tl["start"]), n=tl["game_count"],
                   time=S.fmt_minutes(tl["total_minutes"])),
        "vs": vs_label(kind, now) if not past or kind != "week" else S.previous_bounds(kind, now)[0].strftime("%d/%m"),
        "summary": S.period_summary(con, kind, now, game),
        "top": top_data, "covers": covers,
        "hours": S.hours_histogram(con, kind, now, game)["current"],
        "weekdays": S.weekdays_histogram(con, kind, now, game)["current"],
        "regularity": S.regularity(con, kind, now, game),
        "heatmap": S.heatmap(con, kind, now, game),
        "columns": _columns(kind, tl),
        "generated": datetime.datetime.fromtimestamp(real),
    }


def weekday_labels():
    """Lun…Dim dans la langue de l'application."""
    monday = datetime.date(2024, 1, 1)
    return [S.weekday_short(monday + datetime.timedelta(days=i)) for i in range(7)]


def heat_level(minutes, maxm):
    """0 (rien) … 4 (le plus joué) ; None pour un jour futur."""
    if minutes is None:
        return None
    if minutes <= 0:
        return 0
    return 1 + min(3, int(4 * minutes / max(maxm, 1) - 1e-9))


def heat_tooltip(c):
    """Infobulle d'une case (comme dans Ludodex) : date, total, sessions et jeux joués."""
    d = c["date"]
    date_s = f"{d.day} {S.month_name(d)} {d.year}"
    if c["minutes"] is None:
        return date_s
    if not c["minutes"]:
        return f"{date_s}\n{tr('Nothing played')}"
    lines = [f"{date_s} · {S.fmt_minutes(c['minutes'])}", f"{c['sessions']} {tr('sessions')}"]
    lines += [f"{g['name']} — {S.fmt_minutes(g['minutes'])}" for g in c["games"]]
    return "\n".join(lines)


def filename(kind, now=None, fmt=None):
    """Nom de fichier par défaut : ludodex-retro-week-2026-11-18 ; « retrospective » pour le HTML,
    qui réunit semaine, mois et année."""
    d = datetime.date.fromtimestamp(time.time() if now is None else now)
    return "retrospective" if fmt == "html" else f"ludodex-retro-{kind}-{d.isoformat()}"


# ---------- HTML + CSS ----------

CSS = """\
:root{--bg:#1e1e24;--card:#2a2a33;--line:#3a3a45;--text:#f2f2f5;--dim:#9a9aa8;--up:#57c785;--down:#e5645f;
--accent:#8e6fd1;--h0:#2a2a33;--h1:#3d3558;--h2:#55447f;--h3:#7358a8;--h4:#9a78d8}
@media (prefers-color-scheme:light){:root{--bg:#ffffff;--card:#f1f1f5;--line:#dcdce4;--text:#1c1c22;--dim:#6a6a78;
--up:#1f8f4d;--down:#c0392b;--accent:#614d8f;--h0:#ececf2;--h1:#d9d0ee;--h2:#bba9e0;--h3:#8e73c4;--h4:#614d8f}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.retro{max-width:1080px;margin:0 auto;padding:32px 20px 48px}
.kicker{margin:0;color:var(--dim);font-size:.85rem;letter-spacing:.08em;text-transform:uppercase}
h1{margin:.1em 0 .1em;font-size:2rem}
.sub{margin:0 0 1.2rem;color:var(--dim)}
h2{margin:2rem 0 .8rem;font-size:1.15rem}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.card{background:var(--card);border-radius:12px;padding:12px 14px;text-align:center}
.card .label{display:block;color:var(--dim);font-size:.8rem}
.card .value{display:block;font-size:1.6rem;font-weight:700;margin:2px 0}
.card .value small{font-size:.8rem;font-weight:400;color:var(--dim)}
.card .delta{display:block;font-size:.8rem;color:var(--dim)}
.up{color:var(--up)!important}.down{color:var(--down)!important}.flat{color:var(--dim)!important}
.pie{display:flex;gap:24px;align-items:center;flex-wrap:wrap;margin-bottom:14px;background:var(--card);
border-radius:12px;padding:14px 18px}
.pie .ring{position:relative;width:200px;height:200px;flex:none}.pie svg{width:100%;height:100%}
.pie .total{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:1.15rem}
.legend{list-style:none;margin:0;padding:0;display:grid;gap:6px;flex:1;min-width:220px}
.legend li{display:grid;grid-template-columns:12px 1fr auto;gap:10px;align-items:center;font-size:.9rem}
.legend i{width:12px;height:12px;border-radius:50%}.legend span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.legend em{color:var(--dim);font-style:normal}
.top{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:minmax(0,1fr);gap:8px}
.top li{display:grid;grid-template-columns:2rem 44px minmax(0,1fr) auto;gap:12px;align-items:center;background:var(--card);
border-radius:12px;padding:8px 12px}
.top .rank{color:var(--dim);font-weight:700;text-align:center}
.top img,.top .nocover{width:44px;height:62px;border-radius:6px;object-fit:cover;background:var(--line)}
.top .name{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.top .meta{color:var(--dim);font-size:.85rem}
.top .bar{height:6px;border-radius:3px;margin-top:6px;background:var(--line);overflow:hidden}
.top .bar i{display:block;height:100%}
.top .rd{font-size:.85rem;white-space:nowrap}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:14px}
.chart,.col{min-width:0}
.chart{background:var(--card);border-radius:12px;padding:12px 14px}
.chart h3{margin:0 0 .6rem;font-size:.95rem}
.bars{display:flex;align-items:flex-end;gap:3px;height:120px}
.bars div{flex:1;display:flex;flex-direction:column;justify-content:flex-end;height:100%}
.bars i{display:block;background:var(--accent);border-radius:3px 3px 0 0;min-height:1px}
.axis{display:flex;gap:3px;margin-top:4px;color:var(--dim);font-size:.7rem}
.axis span{flex:1;min-width:0;display:flex;justify-content:center;white-space:nowrap}
.hm-head{display:flex;justify-content:space-between;align-items:center;gap:8px;color:var(--dim);font-size:.8rem;margin-bottom:6px}
.hm-leg{display:flex;align-items:center;gap:4px}
.hm-leg i{display:block;width:10px;height:10px;border-radius:2px}
.heat-wrap{overflow-x:auto;padding:4px 0 8px}
.heat{display:grid;grid-auto-columns:32px;grid-auto-rows:32px;gap:2px;width:max-content;margin:0 auto}
.heat b{display:block;border-radius:4px;background:var(--h0)}
.heat .l1,.hm-leg .l1{background:var(--h1)}.heat .l2,.hm-leg .l2{background:var(--h2)}
.heat .l3,.hm-leg .l3{background:var(--h3)}.heat .l4,.hm-leg .l4{background:var(--h4)}
.hm-leg .l0{background:var(--h0)}
.heat .fut{background:transparent;outline:1px dashed var(--line);outline-offset:-1px}
.heat span{color:var(--dim);font-size:.75rem;line-height:1.2;white-space:nowrap;align-self:start}
.heat span.wd{text-align:center}
.timeline{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(210px,100%),1fr));gap:10px}
.col{background:var(--card);border-radius:12px;padding:10px 12px}
.col.today{outline:2px solid var(--accent)}
.col h4{margin:0 0 .4rem;display:flex;justify-content:space-between;font-size:.9rem}
.col h4 span{color:var(--dim);font-weight:400}
.col ul{list-style:none;margin:0;padding:0;font-size:.85rem}
.col li{display:flex;justify-content:space-between;gap:8px;padding:2px 0}
.col li em{font-style:normal;color:var(--dim);white-space:nowrap}
.col li span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.col .none{color:var(--dim);font-size:.85rem}
footer{margin-top:2.5rem;color:var(--dim);font-size:.8rem;text-align:center}
.tab{position:absolute;opacity:0;pointer-events:none}
.tabs{display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin:0 0 18px}
.tabs label{cursor:pointer;padding:6px 14px;border-radius:999px;background:var(--card);color:var(--text);font-size:.9rem}
.tabs label:hover{outline:1px solid var(--accent)}
.pnav{display:flex;gap:6px;align-items:center;justify-content:center;flex-wrap:wrap;margin:0 0 18px}
.pnav button,.pnav input{font:inherit;font-size:.9rem;color:var(--text);background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:5px 12px;color-scheme:light dark}
.pnav button{cursor:pointer}.pnav button:hover:not(:disabled){outline:1px solid var(--accent)}
.pnav button:disabled{opacity:.4;cursor:default}
.tab:focus-visible~.tabs label{outline:1px dashed var(--line)}
.now{display:flex;gap:14px;align-items:center;max-width:1040px;margin:16px auto 0;padding:10px 14px;
background:var(--card);border-radius:12px;border:1px solid var(--line)}
.now[hidden]{display:none}
.now img{width:44px;height:62px;border-radius:6px;object-fit:cover}
.now i{width:10px;height:10px;border-radius:50%;background:var(--up);flex:none;animation:pulse 2s infinite}
.now div{display:flex;flex-direction:column}
.now .kick{color:var(--dim);font-size:.75rem;letter-spacing:.08em;text-transform:uppercase}
.now .since{color:var(--dim);font-size:.85rem}
@keyframes pulse{50%{opacity:.35}}
@media screen and (max-width:600px){.retro{padding:20px 12px 32px}.now{margin:12px 12px 0}h1{font-size:1.6rem}
.tabs label{padding:6px 11px}.pnav button,.pnav input{font-size:16px;padding:5px 10px}.pie{padding:14px 12px}
.pie .ring{margin:0 auto}.legend{min-width:0;flex-basis:100%}.legend span,.top .name{white-space:normal;overflow-wrap:anywhere}
.top li{grid-template-columns:1.4rem 36px minmax(0,1fr) auto;gap:8px;padding:8px}
.top img,.top .nocover{width:36px;height:50px}}
@media print{:root{--bg:#fff;--card:#f1f1f5;--line:#dcdce4;--text:#1c1c22;--dim:#6a6a78;--up:#1f8f4d;--down:#c0392b;
--accent:#614d8f;--h0:#ececf2;--h1:#d9d0ee;--h2:#bba9e0;--h3:#8e73c4;--h4:#614d8f}
.retro{padding:0}.card,.top li,.chart,.col,.pie{break-inside:avoid}
.tabs,.pnav{display:none}.retro .period{display:block!important}.period+.period{break-before:page}}
"""


def _e(s):
    return html.escape(str(s), quote=True)


def _thumb_jpeg(p, size=COVER_THUMB, quality=85):
    """Vignette JPEG de la jaquette (GdkPixbuf, sinon Pillow), ou None si aucun des deux."""
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(p), *size, True)
        if pb.get_has_alpha():
            # transparence posée sur un fond plein (le JPEG n'en a pas). Pas `composite_color_simple` :
            # sur certaines jaquettes (PNG Steam 600×900), elle rendait l'image en niveaux de gris.
            bg = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, pb.get_width(), pb.get_height())
            bg.fill(0x2a2a33ff)
            pb.composite(bg, 0, 0, pb.get_width(), pb.get_height(), 0, 0, 1, 1,
                         GdkPixbuf.InterpType.NEAREST, 255)
            pb = bg
        return pb.save_to_bufferv("jpeg", ["quality"], [str(quality)])[1]
    except Exception:
        pass
    try:
        import io
        from PIL import Image
        im = Image.open(p)
        im.thumbnail(size)
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=quality)
        return out.getvalue()
    except Exception:
        return None


_URI_CACHE = {}


def _cover_ref(path, reg):
    """Jaquette d'une période archivée : un renvoi `data-c` vers une table unique de data-URI (`reg`,
    liste), au lieu de répéter l'image dans chaque période."""
    uri = _URI_CACHE.get(path)
    if uri is None:
        uri = _URI_CACHE[path] = _cover_uri(path)
    if not uri:
        return ""
    if uri not in reg:
        reg.append(uri)
    return reg.index(uri)


def _cover_uri(path):
    """Jaquette en data-URI. Réduite en vignette : un PNG de plusieurs Mo ne gonfle plus la page
    et ne disparaît plus ; sans outil de réduction, le fichier d'origine est embarqué tel quel."""
    p = pathlib.Path(path)
    try:
        data = _thumb_jpeg(p)
        if data:
            return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        if p.stat().st_size > MAX_EMBED_COVER:
            return ""
        mime = mimetypes.guess_type(p.name)[0] or "image/jpeg"
        return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii")
    except OSError:
        return ""


def pie_slices(d):
    """Parts du camembert : top + « Autres » (gris), comme dans l'application."""
    top, total = d["top"], d["top"]["total_minutes"]
    out = [{"name": g["name"], "minutes": g["minutes"], "share": g["share"],
            "color": PIE_COLORS[i % len(PIE_COLORS)]} for i, g in enumerate(top["top"])]
    o = top["others"]
    if o["minutes"]:
        out.append({"name": tr("Other ({n} games)", n=o["games"]), "minutes": o["minutes"],
                    "share": round(o["minutes"] * 100 / total) if total else 0, "color": OTHER_COLOR})
    return out


def _pie(d):
    """Anneau SVG (sans JS) + total au centre + légende."""
    slices, total = pie_slices(d), d["top"]["total_minutes"]
    if not slices or not total:
        return ""
    r, circ, off, arcs = 37.5, 2 * math.pi * 37.5, 0.0, []
    for s in slices:
        ln = circ * s["minutes"] / total
        arcs.append(f'<circle r="{r}" cx="50" cy="50" fill="none" stroke="{s["color"]}" stroke-width="25" '
                    f'stroke-dasharray="{ln:.3f} {circ - ln:.3f}" stroke-dashoffset="{-off:.3f}">'
                    f'<title>{_e(s["name"])} · {_e(S.fmt_minutes(s["minutes"]))} · {s["share"]} %</title></circle>')
        off += ln
    legend = "".join(f'<li><i style="background:{s["color"]}"></i><span>{_e(s["name"])}</span>'
                     f'<em>{_e(S.fmt_minutes(s["minutes"]))} · {s["share"]} %</em></li>' for s in slices)
    return (f'<div class="pie"><div class="ring"><svg viewBox="0 0 100 100" role="img" '
            f'aria-label="{_e(tr("Time per game"))}"><g transform="rotate(-90 50 50)">{"".join(arcs)}</g></svg>'
            f'<div class="total"><b>{_e(S.fmt_minutes(total))}</b></div></div><ul class="legend">{legend}</ul></div>')


def _cards(d):
    s, prev, vs = d["summary"], d["summary"]["prev"], d["vs"]
    r = d["regularity"]
    pct = round(s["days_played"] * 100 / s["period_days"]) if s["period_days"] else 0
    items = [
        (tr("Total time"), _e(S.fmt_minutes(s["total_minutes"])), "",
         delta(s["total_minutes"], prev["total_minutes"], minutes=True, vs=vs)),
        (tr("Sessions"), str(s["sessions"]), "", delta(s["sessions"], prev["sessions"], vs=vs)),
        (tr("Games played"), str(s["games"]), "", delta(s["games"], prev["games"], vs=vs)),
        (tr("Days played"), str(s["days_played"]), f" /{s['period_days']}",
         delta(s["days_played"], prev["days_played"], vs=vs) if s["days_played"] != prev["days_played"]
         else (tr("{pct} % of the period", pct=pct), "flat")),
        (tr("Avg. per session"), _e(S.fmt_minutes(s["avg_minutes"])), "",
         delta(s["avg_minutes"], prev["avg_minutes"], minutes=True)),
        (tr("Current streak"), f"{r['streak']} {tr('d')}", "", (f"{vs} : {r['prev']['streak']} {tr('d')}", "flat")),
        (tr("Longest streak"), f"{r['longest_streak']} {tr('d')}", "",
         delta(r["longest_streak"], r["prev"]["longest_streak"])),
        (tr("Longest break"), f"{r['longest_gap']} {tr('d')}", "",
         delta(r["longest_gap"], r["prev"]["longest_gap"], invert=True)),
    ]
    return "".join(
        f'<div class="card"><span class="label">{_e(label)}</span>'
        f'<span class="value">{value}<small>{_e(small)}</small></span>'
        f'<span class="delta {cls}">{_e(text)}</span></div>' for label, value, small, (text, cls) in items)


def _top(d, reg=None):
    top = d["top"]["top"]
    if not top:
        return f'<p class="sub">{_e(tr("Nothing played"))}</p>'
    out = ['<ol class="top">']
    for i, g in enumerate(top):
        color = PIE_COLORS[i % len(PIE_COLORS)]
        path = d["covers"].get(g["name"])
        if reg is not None:
            ref = _cover_ref(path, reg) if path else ""
            img = f'<img data-c="{ref}" alt="">' if ref != "" else '<div class="nocover"></div>'
        else:
            uri = _cover_uri(path) if path else ""
            img = f'<img src="{uri}" alt="">' if uri else '<div class="nocover"></div>'
        rd, cls = rank_delta(g)
        out.append(
            f'<li><span class="rank">{g["rank"]}</span>{img}'
            f'<div><div class="name" title="{_e(g["name"])}">{_e(g["name"])}</div>'
            f'<div class="meta">{_e(S.fmt_minutes(g["minutes"]))} · {g["sessions"]} {_e(tr("sessions"))}'
            f' · {g["share"]} %</div>'
            f'<div class="bar"><i style="width:{max(2, g["share"])}%;background:{color}"></i></div></div>'
            f'<span class="rd {cls}">{_e(rd)}</span></li>')
    o = d["top"]["others"]
    if o["games"]:
        out.append(f'<li><span class="rank">…</span><div class="nocover"></div><div><div class="name">'
                   f'{_e(tr("Other ({n} games)", n=o["games"]))}</div><div class="meta">'
                   f'{_e(S.fmt_minutes(o["minutes"]))} · {o["sessions"]} {_e(tr("sessions"))}</div></div><span></span></li>')
    out.append("</ol>")
    return "".join(out)


def _bars(data, labels, title, every=1):
    peak = max([b["minutes"] for b in data] + [1])
    bars = "".join(f'<div title="{_e(lab)} · {_e(S.fmt_minutes(b["minutes"]))} · {b["sessions"]} {_e(tr("sessions"))}">'
                   f'<i style="height:{round(100 * b["minutes"] / peak)}%"></i></div>'
                   for b, lab in zip(data, labels))
    axis = "".join(f"<span>{_e(lab) if i % every == 0 else ''}</span>" for i, lab in enumerate(labels))
    return f'<div class="chart"><h3>{_e(title)}</h3><div class="bars">{bars}</div><div class="axis">{axis}</div></div>'


def _heat(d):
    """Calendrier de régularité, disposé comme dans Ludodex : semaine = une rangée ; mois = une ligne
    par semaine, colonnes lundi→dimanche ; année = une colonne par semaine, mois sous la grille."""
    cells = d["heatmap"]
    maxm = max([(c["minutes"] or 0) for c in cells] + [1])
    kind = d["kind"]
    first, last = cells[0]["date"], cells[-1]["date"]
    if kind == "year":
        x = str(first.year)
    elif kind == "month":
        x = S.month_name(first)
    else:
        x = f"{first.day}–{last.day} {S.month_short(last)}"

    def pos(c):
        dt = c["date"]
        if kind == "week":
            return dt.weekday(), 0
        if kind == "month":
            return dt.weekday(), (first.weekday() + dt.day - 1) // 7
        return (dt.timetuple().tm_yday - 1 + first.weekday()) // 7, dt.weekday()

    out = []
    for c in cells:
        col, row = pos(c)
        lvl = heat_level(c["minutes"], maxm)
        cls = "fut" if lvl is None else f"l{lvl}"
        out.append(f'<b class="{cls}" style="grid-column:{col + 1};grid-row:{row + 1}" '
                   f'title="{_e(heat_tooltip(c))}"></b>')
    if kind == "year":
        def col_of(dt):
            return (dt.timetuple().tm_yday - 1 + first.weekday()) // 7
        for m in range(1, 13):
            dt = datetime.date(first.year, m, 1)
            nxt = col_of(datetime.date(first.year, m + 1, 1)) if m < 12 else col_of(last) + 1
            out.append(f'<span style="grid-column:{col_of(dt) + 1}/{nxt + 1};grid-row:8">'
                       f'{_e(S.month_short(dt))}</span>')
    else:
        bottom = 2 if kind == "week" else max(pos(c)[1] for c in cells) + 2
        for j in range(7):
            ex = next(c["date"] for c in cells if c["date"].weekday() == j)
            out.append(f'<span class="wd" style="grid-column:{j + 1};grid-row:{bottom}">'
                       f'{_e(S.weekday_short(ex))}</span>')
    legend = "".join(f'<i class="l{k}"></i>' for k in range(5))
    return (f'<div class="hm-head"><span>{_e(tr("Calendar {x}", x=x))}</span>'
            f'<span class="hm-leg">{_e(tr("Less"))}{legend}{_e(tr("More"))}</span></div>'
            f'<div class="heat-wrap"><div class="heat">{"".join(out)}</div></div>')


def _timeline(d):
    out = ['<div class="timeline">']
    for c in d["columns"]:
        if c["future"]:
            body = f'<p class="none">{_e(tr("Upcoming"))}</p>'
        elif not c["games"]:
            body = f'<p class="none">{_e(tr("Nothing played"))}</p>'
        else:
            body = "<ul>" + "".join(
                f'<li><span title="{_e(g["name"])}">{_e(g["name"])}</span>'
                f'<em>{_e(S.fmt_minutes(g["minutes"]))}</em></li>' for g in c["games"]) + "</ul>"
        total = f"<span>{_e(S.fmt_minutes(c['total']))}</span>" if c["total"] else ""
        out.append(f'<div class="col{" today" if c["today"] else ""}"><h4>{_e(c["label"])}{total}</h4>{body}</div>')
    out.append("</div>")
    return "".join(out)


def _retro_title(d):
    return owned(d.get("owner"), "Retrospective", "{name}’s retrospective")


def render_body(d, reg=None):
    """Contenu de la page (tout ce qui est dans <main>) : c'est aussi ce que Ludodex publie pour la
    version « en direct » de la page (`core.live`), qui le remplace sans recharger."""
    hours = [f"{h:02d}h" for h in range(24)]
    sub = d["head"] + (f" · {tr('Game')}: {d['game']}" if d["game"] else "")
    return f"""<header>
<p class="kicker">Ludodex · {_e(_retro_title(d))}</p>
<h1>{_e(d['title'])}</h1>
<p class="sub">{_e(sub)}</p>
</header>
<section><h2>{_e(tr('Summary'))}</h2><div class="cards">{_cards(d)}</div></section>
<section><h2>{_e(tr('What — time breakdown'))}</h2>{_pie(d)}{_top(d, reg)}</section>
<section><h2>{_e(tr('When — hours & days'))}</h2><div class="charts">
{_bars(d['hours'], hours, tr('Hours'), 3)}
{_bars(d['weekdays'], weekday_labels(), tr('Weekdays'))}
</div></section>
<section><h2>{_e(tr('Regularity — streaks & calendar'))}</h2>{_heat(d)}</section>
<section><h2>{_e(tr('Timeline'))}</h2>{_timeline(d)}</section>
<footer>{_e(tr('Generated by Ludodex on {date}', date=d['generated'].strftime('%d/%m/%Y %H:%M')))}</footer>
"""


def _panel(p):
    return f'<div class="period" id="p-{p["kind"]}">\n<div class="pnav"></div>\n<div class="pbody">\n{render_body(p)}</div>\n</div>\n'


def _periods_html(d, periods):
    """Une période par panneau ; à plusieurs, des onglets en CSS seul (boutons radio) : la page statique
    reste sans script. Le panneau de `d` est ouvert au départ."""
    if len(periods) == 1:
        return _panel(d)
    radios = "".join(f'<input type="radio" name="period" class="tab" id="t-{p["kind"]}"'
                     f'{" checked" if p["kind"] == d["kind"] else ""}>' for p in periods)
    tabs = "".join(f'<label for="t-{p["kind"]}">{_e(p["title"])}</label>' for p in periods)
    panels = "".join(_panel(p) for p in periods)
    rules = "".join(f'#t-{k}:checked~#p-{k}{{display:block}}'
                    f'#t-{k}:checked~.tabs label[for=t-{k}]{{background:var(--accent);color:#fff}}'
                    for k in (p["kind"] for p in periods))
    return f'<style>.retro .period{{display:none}}{rules}</style>\n{radios}<nav class="tabs">{tabs}</nav>\n{panels}'


def render_html(d, css_href=None, live_url="", periods=None, archive=None):
    """Page HTML complète ; `css_href` = lien vers la feuille de style, sinon le CSS est intégré.

    `periods` : rétrospectives (`collect`) de chaque période à proposer en onglets, `d` compris ; seule `d`
    par défaut. `live_url` (adresse du Worker, cf. share/workers/ludodex-worker.js) : la page affiche le jeu
    en cours et, sans filtre de jeu, remplace chaque période par la dernière publiée par Ludodex."""
    periods = periods or [d]
    style = (f'<link rel="stylesheet" href="{_e(css_href)}">' if css_href else f"<style>\n{CSS}</style>")
    live = (_nav_script(periods, archive) if archive else "") + (_live_script(d, live_url) if live_url else "")
    return f"""<!doctype html>
<html lang="{_e(get_lang())}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Ludodex — {_e(_retro_title(d))}</title>
{style}
</head>
<body>
<div class="now" id="now" hidden></div>
<main class="retro" id="retro">
{_periods_html(d, periods)}</main>
{live}</body>
</html>
"""


def archive(con, periods, now=None, game=None):
    """Toutes les périodes passées de chaque onglet, pour que la page puisse en changer sans serveur :
    {"periods": {kind: {début ISO: contenu}}, "covers": [data-URI], "min", "max", …}. Les périodes sans
    session sont omises (la page affiche « Rien joué »). None si l'historique est vide."""
    first = con.execute("SELECT MIN(started) FROM sessions").fetchone()[0]
    if not first:
        return None
    real = time.time()
    reg, out, mins, maxs = [], {}, {}, {}
    for p in periods:
        k = p["kind"]
        lo = S.period_bounds(k, first)[0]
        hi = S.period_bounds(k, real)[0]
        mins[k], maxs[k] = lo.isoformat(), hi.isoformat()
        out[k], day = {}, lo
        while day <= hi:
            if day != p["start"]:                       # la période ouverte est déjà dans la page
                d = collect(con, k, now=datetime.datetime.combine(day, datetime.time(12)).timestamp(), game=game)
                if d["summary"]["sessions"]:
                    out[k][day.isoformat()] = render_body(d, reg)
            if k == "week":
                day += datetime.timedelta(days=7)
            elif k == "month":
                day = (day + datetime.timedelta(days=32)).replace(day=1)
            else:
                day = day.replace(year=day.year + 1)
    return {"periods": out, "covers": reg, "min": mins, "max": maxs,
            "home": {p["kind"]: p["start"].isoformat() for p in periods}}


def _nav_script(periods, arch):
    """Navigation dans la page : précédent / suivant, date libre, retour à la période d'origine. Les
    contenus viennent de `archive` (déjà échappés par `render_body`) ; les textes propres au script
    sont posés en texte, jamais en HTML."""
    cfg = {**arch, "lang": get_lang(), "empty": tr("Nothing played"), "today": tr("Today"),
           "prev": tr("Previous period"), "next": tr("Next period"), "pick": tr("Pick a date"),
           "now": datetime.date.today().isoformat(),
           "current": {p["kind"]: not p.get("past") for p in periods}}
    data = (json.dumps(cfg, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))
    return f"""<script type="application/json" id="archive">{data}</script>
<script>
"use strict";
(() => {{
  const A = JSON.parse(document.getElementById("archive").textContent);
  const R = window.__retro = {{ cur: {{}}, off: {{}}, setCur(k, html) {{
    R.cur[k] = html;
    if (!R.off[k]) show(k, A.home[k], true);
  }} }};
  const pad = n => String(n).padStart(2, "0");
  const iso = d => d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  const parse = s => {{ const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); }};
  const start = (k, d) => {{
    d = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    if (k === "week") d.setDate(d.getDate() - (d.getDay() + 6) % 7);
    else if (k === "month") d.setDate(1);
    else d.setMonth(0, 1);
    return d;
  }};
  const shift = (k, d, n) => {{
    const e = new Date(d);
    if (k === "week") e.setDate(e.getDate() + 7 * n);
    else if (k === "month") e.setMonth(e.getMonth() + n, 1);
    else e.setFullYear(e.getFullYear() + n);
    return e;
  }};
  const label = (k, d) => {{
    if (k === "year") return String(d.getFullYear());
    if (k === "month") return d.toLocaleDateString(A.lang, {{ month: "long", year: "numeric" }});
    const e = shift("week", d, 0); e.setDate(e.getDate() + 6);
    return pad(d.getDate()) + "/" + pad(d.getMonth() + 1) + " – " + pad(e.getDate()) + "/" + pad(e.getMonth() + 1) + "/" + e.getFullYear();
  }};
  const ctl = {{}};
  function show(k, key, keepHome) {{
    const panel = document.getElementById("p-" + k), body = panel.querySelector(".pbody"), home = A.home[k];
    R.off[k] = key !== home;
    if (!R.off[k]) body.innerHTML = R.cur[k];
    else if (A.periods[k][key]) body.innerHTML = A.periods[k][key];
    else {{
      const h = document.createElement("header"), t = document.createElement("h1"), p = document.createElement("p");
      t.textContent = label(k, parse(key)); p.className = "sub"; p.textContent = A.empty;
      h.append(t, p); body.replaceChildren(h);
    }}
    body.querySelectorAll("img[data-c]").forEach(i => {{ i.src = A.covers[+i.dataset.c]; }});
    const c = ctl[k];
    c.key = key; c.input.value = key;
    c.prev.disabled = key <= A.min[k];
    c.next.disabled = key >= A.max[k];
    c.home.hidden = !R.off[k];
  }}
  for (const k in A.home) {{
    const panel = document.getElementById("p-" + k);
    if (!panel) continue;
    R.cur[k] = panel.querySelector(".pbody").innerHTML;
    const nav = panel.querySelector(".pnav"), mk = (tag, txt, title) => {{
      const e = document.createElement(tag); if (txt) e.textContent = txt; if (title) e.title = title; return e;
    }};
    const prev = mk("button", "◀", A.prev), next = mk("button", "▶", A.next), input = mk("input", "", A.pick);
    const home = mk("button", A.current[k] ? A.today : label(k, parse(A.home[k])));
    input.type = "date"; input.min = A.min[k]; input.max = A.now;
    ctl[k] = {{ prev, next, input, home, key: A.home[k] }};
    prev.onclick = () => show(k, iso(shift(k, parse(ctl[k].key), -1)));
    next.onclick = () => show(k, iso(shift(k, parse(ctl[k].key), 1)));
    home.onclick = () => show(k, A.home[k]);
    input.onchange = () => {{
      if (!input.value) return;
      let key = iso(start(k, parse(input.value)));
      if (key < A.min[k]) key = A.min[k];
      if (key > A.max[k]) key = A.max[k];
      show(k, key);
    }};
    nav.append(prev, input, home, next);
    show(k, A.home[k]);
  }}
}})();
</script>
"""


LIVE_REFRESH_SEC = 15


def _live_script(d, live_url):
    """Script de la version « en direct » : relit le Worker toutes les minutes. Le contenu publié vient de
    Ludodex lui-même (`render_body`, déjà échappé) ; le jeu en cours est inséré en texte, jamais en HTML."""
    cfg = {"url": live_url.rstrip("/") + "/live", "game": bool(d["game"]),
           "every": LIVE_REFRESH_SEC * 1000, "lang": get_lang(), "built": int(time.time()),
           "playing": tr("Playing now"), "since": tr("for {time}")}
    data = (json.dumps(cfg, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))
    return f"""<script>
"use strict";
(() => {{
  const C = {data};
  const box = document.getElementById("now");
  const dur = m => m < 60 ? m + " min" : Math.floor(m / 60) + " h " + String(m % 60).padStart(2, "0");
  let started = 0;
  function tick() {{
    const p = box.querySelector(".since");
    if (p && started) p.textContent = C.since.replace("{{time}}", dur(Math.max(0, Math.floor((Date.now() / 1000 - started) / 60))));
  }}
  function showNow(n) {{
    box.replaceChildren();
    started = n && n.started || 0;
    if (!n || !n.name) {{ box.hidden = true; return; }}
    if (n.cover) {{ const img = document.createElement("img"); img.src = n.cover; img.alt = ""; box.append(img); }}
    const txt = document.createElement("div");
    const k = document.createElement("span"); k.className = "kick"; k.textContent = C.playing;
    const name = document.createElement("strong"); name.textContent = n.name;
    const since = document.createElement("span"); since.className = "since";
    txt.append(k, name, since);
    box.append(document.createElement("i"), txt);
    box.hidden = false;
    tick();
  }}
  // Dernière version publiée gardée dans ce navigateur : au rechargement la page repart d'elle (pas de retour,
  // un instant, au contenu de l'export). Une copie plus ancienne que le fichier est ignorée.
  const LK = "ludodex-live:" + C.url;
  let lastApplied = 0;
  function apply(live) {{
    if (!live || !(live.updated >= C.built) || live.updated === lastApplied) return false;
    lastApplied = live.updated;
    showNow(live.now);
    if (!C.game && live.retro) for (const k in live.retro) {{
      const panel = document.getElementById("p-" + k);
      if (!panel || typeof live.retro[k] !== "string" || !live.retro[k]) continue;
      if (window.__retro) window.__retro.setCur(k, live.retro[k]);   // la période affichée n'est pas écrasée
      else panel.querySelector(".pbody").innerHTML = live.retro[k];
    }}
    return true;
  }}
  async function load() {{
    try {{
      const r = await fetch(C.url, {{ cache: "no-store", credentials: "omit" }});
      if (!r.ok) return;
      const live = await r.json();
      if (apply(live)) try {{ localStorage.setItem(LK, JSON.stringify(live)); }} catch (_) {{ /* stockage plein */ }}
    }} catch (_) {{ /* hors ligne ou Worker injoignable : la page garde son contenu */ }}
  }}
  try {{ apply(JSON.parse(localStorage.getItem(LK))); }} catch (_) {{ /* pas de copie */ }}
  load();
  setInterval(() => {{ if (!document.hidden) load(); }}, C.every);   // sans rechargement de la page
  document.addEventListener("visibilitychange", () => {{ if (!document.hidden) load(); }});
  addEventListener("online", load);
  setInterval(tick, 30000);
}})();
</script>
"""


# ---------- écriture ----------

def export(con, kind, fmt, path, now=None, game=None, inline=False, theme=None, live_url=""):
    """Écrit la rétrospective dans `path` ; renvoie la liste des fichiers créés.

    fmt : 'html' (+ `<nom>.css` voisin, sauf `inline=True`), 'png' ou 'pdf'.
    `theme` ('dark' | 'light') ne concerne que PNG et PDF (sombre / clair par défaut)."""
    if fmt not in FORMATS:
        raise ValueError(f"fmt: {FORMATS}")
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    d = collect(con, kind, now=now, game=game)
    if fmt == "html":
        # Web : les trois périodes en onglets (celles activées dans les réglages, `kind` toujours), `kind` ouverte
        periods = [d if k == kind else collect(con, k, now=now, game=game) for k in KINDS
                   if k == kind or S.retro_enabled(con, k)]
        arch = archive(con, periods, game=game)
        if inline:
            path.write_text(render_html(d, live_url=live_url, periods=periods, archive=arch), encoding="utf-8")
            return [path]
        css = path.with_suffix(".css")
        path.write_text(render_html(d, css_href=css.name, live_url=live_url, periods=periods, archive=arch),
                        encoding="utf-8")
        css.write_text(CSS, encoding="utf-8")
        return [path, css]
    from . import export_draw            # Cairo : chargé seulement pour PNG / PDF
    if fmt == "png":
        export_draw.write_png(d, path, theme=theme or "dark")
    else:
        export_draw.write_pdf(d, path, theme=theme or "light")
    return [path]
