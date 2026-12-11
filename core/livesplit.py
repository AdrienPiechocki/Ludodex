#!/usr/bin/env python3
"""livesplit.py — import et export de fichiers LiveSplit (`.lss`, XML).

Un `.lss` décrit une catégorie : les splits, l'historique des tentatives (`AttemptHistory`) et, pour chaque
split, la durée du segment à chaque tentative (`SegmentHistory`). L'import recrée tout cela en runs Ludodex :
le record personnel, les meilleurs segments et les moyennes se recalculent donc comme si les runs avaient
été courus ici. L'export fait le chemin inverse.

Temps : LiveSplit tient deux horloges, « RealTime » et « GameTime ». Les deux présentes, le temps de Ludodex
est GameTime (chronométrage « sans chargements ») et RealTime est gardé à côté ; une seule présente, c'est
elle qui sert (et le chronométrage de la catégorie suit).

Sous-splits : un split dont le nom commence par « - » appartient au groupe que clôt le split suivant nommé
« {Groupe} nom » ; c'est le « groupe » de Ludodex (`speedrun_segments.grp`).
"""
import datetime
import re
import time
import xml.etree.ElementTree as ET

from i18n import tr

from . import speedrun as SR

MAX_BYTES = 30 * 1024 * 1024
_TIME = re.compile(r"^\s*(?:(\d+)\.)?(\d+):(\d{1,2}):(\d{1,2})(?:\.(\d+))?\s*$")
_GROUP = re.compile(r"^\{(.*?)\}\s*(.*)$")
STAMP = "%m/%d/%Y %H:%M:%S"


def parse_time(text):
    """« 00:01:02.3400000 » ou « 1.02:03:04 » → ms ; None si vide ou illisible."""
    m = _TIME.match(text or "")
    if not m:
        return None
    d, h, mi, s, frac = m.groups()
    ms = int((frac or "0").ljust(3, "0")[:3])
    return ((int(d or 0) * 24 + int(h)) * 3600 + int(mi) * 60 + int(s)) * 1000 + ms


def format_time(ms):
    """ms → « 00:01:02.3400000 » (le format de LiveSplit, sept décimales)."""
    ms = max(0, int(ms))
    sec, frac = divmod(ms, 1000)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{h:02d}:{m:02d}:{s:02d}.{frac:03d}0000"


def _stamp(text, fallback):
    try:
        return int(datetime.datetime.strptime((text or "").strip(), STAMP).timestamp())
    except ValueError:
        return fallback


def _times(node):
    """(real, game) en ms d'un nœud qui porte <RealTime> et/ou <GameTime> ; None si absents."""
    if node is None:
        return None, None
    return parse_time(node.findtext("RealTime")), parse_time(node.findtext("GameTime"))


# ---------- lecture ----------
def read(path):
    """Contenu d'un `.lss` : {game, category, attempts: [{id, started, real, game}], segments: [{name, group,
    pb: (real, game), best: (real, game), history: {id: (real, game)}}]}. ValueError si ce n'est pas un .lss."""
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise ValueError(str(e)) from e
    if len(raw) > MAX_BYTES:
        raise ValueError(tr("the file is too large"))
    if b"<!ENTITY" in raw:                                       # pas d'entités : rien à y gagner, tout à craindre
        raise ValueError(tr("this is not a LiveSplit file"))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise ValueError(tr("this is not a LiveSplit file")) from e
    segs_node = root.find("Segments")
    if root.tag != "Run" or segs_node is None:
        raise ValueError(tr("this is not a LiveSplit file"))
    attempts = []
    for a in root.findall("AttemptHistory/Attempt"):
        real, game = _times(a)
        try:
            aid = int(a.get("id"))
        except (TypeError, ValueError):
            continue
        attempts.append({"id": aid, "started": _stamp(a.get("started"), 0), "real": real, "game": game})
    segments, pending = [], []
    for sn in segs_node.findall("Segment"):
        raw = (sn.findtext("Name") or "").strip() or tr("Split {n}", n=len(segments) + 1)
        m, sub, group = _GROUP.match(raw), False, ""
        if m:                                                      # dernier split d'un groupe : « {Acte 1} Boss »
            group, name = m.group(1).strip(), m.group(2).strip() or m.group(1).strip()
            for prev in pending:
                prev["group"] = group
            pending = []
        elif raw.startswith("-"):
            name, sub = raw[1:].strip(), True
        else:
            name, pending = raw, []
        seg = {"name": name, "group": group, "pb": (None, None), "best": (None, None), "history": {}}
        if sub:
            pending.append(seg)
        pbn = next((t for t in sn.findall("SplitTimes/SplitTime") if t.get("name") == "Personal Best"), None)
        seg["pb"] = _times(pbn)
        seg["best"] = _times(sn.find("BestSegmentTime"))
        for t in sn.findall("SegmentHistory/Time"):
            try:
                seg["history"][int(t.get("id"))] = _times(t)
            except (TypeError, ValueError):
                continue
        segments.append(seg)
    if not segments:
        raise ValueError(tr("this is not a LiveSplit file"))
    # un sous-split sans clôture n'est pas un groupe
    return {"game": (root.findtext("GameName") or "").strip(),
            "category": (root.findtext("CategoryName") or "").strip() or "Any%",
            "attempts": attempts, "segments": segments}


# ---------- import ----------
def import_file(con, gid, path):
    """Crée une catégorie du jeu `gid` depuis un `.lss` et y enregistre ses tentatives. Renvoie
    {"category", "runs", "finished"}. ValueError si le fichier est inutilisable (rien n'est alors créé)."""
    data = read(path)
    segs = data["segments"]
    # GameTime présent quelque part : c'est le temps de Ludodex (sans chargements) et RealTime reste à côté
    has_game = any(a["game"] is not None for a in data["attempts"]) or any(sg["pb"][1] is not None for sg in segs)
    timing = "loadless" if has_game else "real"

    def primary(pair):
        real, game = pair
        return (game if game is not None else real) if timing == "loadless" else (real if real is not None else game)

    taken = {c["name"] for c in SR.categories(con, gid)}
    name, n = data["category"], 2
    while name in taken:
        name, n = f"{data['category']} ({n})", n + 1
    cid = SR.add_category(con, gid, name)
    if timing != "loadless":
        SR.set_category(con, cid, timing=timing)
    ids = [SR.add_segment(con, cid, s["name"], "", s["group"]) for s in segs]
    now = int(time.time())
    runs = finished = 0
    best_total, seen_totals = None, set()

    for a in sorted(data["attempts"], key=lambda a: (a["started"], a["id"])):
        times, rtimes, acc, racc = [], [], 0, 0
        for s in segs:
            pair = s["history"].get(a["id"])
            d, rd = (primary(pair), pair[0]) if pair else (None, None)
            if d is None:
                times.append(None)
                rtimes.append(None)
                continue
            acc += d
            racc += rd if rd is not None else d
            times.append(acc)
            rtimes.append(racc)
        total = primary((a["real"], a["game"])) or 0
        if total and not any(t is not None for t in times):
            times[-1] = total                                    # seul le total est connu
            rtimes[-1] = a["real"] or total
        if total and times[-1] is not None and times[-1] != total:
            times[-1] = total
        if not total and times[-1] is not None:
            times[-1] = None                                     # sans total, ce n'était pas une arrivée
            rtimes[-1] = None
        SR.save_run(con, cid, a["started"] or now, times, total, ids, rtimes, a["real"] or total if total else 0)
        runs += 1
        if total:
            finished += 1
            seen_totals.add(total)
            best_total = total if best_total is None else min(best_total, total)

    pb = [primary(s["pb"]) for s in segs]
    if pb and pb[-1] and (best_total is None or pb[-1] < best_total) and pb[-1] not in seen_totals:
        # record personnel que l'historique ne contient plus (historique tronqué) : un run à part
        rpb = [(s["pb"][0] if s["pb"][0] is not None else p) for s, p in zip(segs, pb)]
        SR.save_run(con, cid, now, pb, pb[-1], ids, rpb, rpb[-1] or pb[-1])
        runs += 1
        finished += 1
    return {"category": cid, "runs": runs, "finished": finished}


# ---------- export ----------
def export(con, cid, path):
    """Écrit la catégorie en `.lss`. Renvoie (splits, tentatives). ValueError si elle n'existe pas."""
    cat = SR.category(con, cid)
    if cat is None:
        raise ValueError(tr("no such category"))
    game = con.execute("SELECT name FROM games WHERE id=?", (cat["game_id"],)).fetchone()
    segs = SR.segments(con, cid)
    st = SR.stats(con, cid)
    loadless = cat["timing"] != "real"

    def pair(ms, real=None):
        """(RealTime, GameTime) d'un temps Ludodex : en « real », RealTime seul."""
        if loadless:
            return (real if real is not None else ms, ms)
        return (ms, None)

    root = ET.Element("Run", version="1.7.0")
    ET.SubElement(root, "GameIcon")
    ET.SubElement(root, "GameName").text = game["name"] if game else ""
    ET.SubElement(root, "CategoryName").text = cat["name"]
    meta = ET.SubElement(root, "Metadata")
    ET.SubElement(meta, "Run", id="")
    ET.SubElement(meta, "Platform", usesEmulator="False")
    ET.SubElement(meta, "Region")
    ET.SubElement(meta, "Variables")
    ET.SubElement(root, "Offset").text = "00:00:00"
    allruns = list(reversed(SR.runs(con, cid)))
    ET.SubElement(root, "AttemptCount").text = str(len(allruns))
    hist = ET.SubElement(root, "AttemptHistory")
    for n, r in enumerate(allruns, 1):
        a = ET.SubElement(hist, "Attempt", id=str(n),
                          started=datetime.datetime.fromtimestamp(r["started"]).strftime(STAMP),
                          isStartedSynced="True")
        if r["total_ms"]:
            real, g = pair(r["total_ms"], con.execute("SELECT real_ms FROM speedrun_runs WHERE id=?",
                                                      (r["id"],)).fetchone()[0] or None)
            if real is not None:
                ET.SubElement(a, "RealTime").text = format_time(real)
            if g is not None:
                ET.SubElement(a, "GameTime").text = format_time(g)
    # splits : sous-splits d'un groupe → « - nom », le dernier « {Groupe} nom »
    grp = st["groups"]
    last_of = {g["last"]: g for g in grp}
    in_group = {i for g in grp for i in range(g["first"], g["last"] + 1)}
    sn_root = ET.SubElement(root, "Segments")
    for i, (s, info) in enumerate(zip(segs, st["segments"])):
        name = s["name"]
        if i in last_of:
            name = "{" + last_of[i]["name"] + "} " + name
        elif i in in_group:
            name = "-" + name
        sn = ET.SubElement(sn_root, "Segment")
        ET.SubElement(sn, "Name").text = name
        ET.SubElement(sn, "Icon")
        stimes = ET.SubElement(sn, "SplitTimes")
        pb = st["pb_times"].get(s["id"])
        pbn = ET.SubElement(stimes, "SplitTime", name="Personal Best")
        if pb is not None:
            real_pb = con.execute("SELECT real_ms FROM speedrun_splits WHERE run_id=? AND segment_id=?",
                                  (st["pb_id"], s["id"])).fetchone()
            real, g = pair(pb, real_pb[0] if real_pb else None)
            if real is not None:
                ET.SubElement(pbn, "RealTime").text = format_time(real)
            if g is not None:
                ET.SubElement(pbn, "GameTime").text = format_time(g)
        best = ET.SubElement(sn, "BestSegmentTime")
        if info["best"] is not None:
            real, g = pair(info["best"])
            if real is not None:
                ET.SubElement(best, "RealTime").text = format_time(real)
            if g is not None:
                ET.SubElement(best, "GameTime").text = format_time(g)
        sh = ET.SubElement(sn, "SegmentHistory")
        for n, r in enumerate(allruns, 1):
            row = con.execute("SELECT segment_ms, prev_segment_id FROM speedrun_splits WHERE run_id=? AND "
                              "segment_id=?", (r["id"], s["id"])).fetchone()
            if row is not None and row["segment_ms"] is not None:
                t = ET.SubElement(sh, "Time", id=str(n))
                real, g = pair(row["segment_ms"])
                if real is not None:
                    ET.SubElement(t, "RealTime").text = format_time(real)
                if g is not None:
                    ET.SubElement(t, "GameTime").text = format_time(g)
    ET.SubElement(root, "AutoSplitterSettings")
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return len(segs), len(allruns)
