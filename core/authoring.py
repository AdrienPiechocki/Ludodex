#!/usr/bin/env python3
"""authoring.py — outils pour écrire des fichiers de succès et d'auto-splitter : validation d'un texte YAML,
test à sec sur un log déjà enregistré, et assistant qui lit un log pour proposer des règles.

Aucune dépendance à GTK : l'éditeur de l'interface et la commande `repo` s'en servent.
"""
import re
from collections import Counter, OrderedDict

import yaml

from i18n import tr

from . import rules, tracker
from . import speedrun as SR

MAX_LINES = 2_000_000


# ---------- validation d'un texte ----------
def parse_text(text):
    """Contenu d'un texte YAML (dict) ; ValueError s'il n'est pas du YAML ou n'est pas un dictionnaire."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = tr(" (line {n})", n=mark.line + 1) if mark is not None else ""
        raise ValueError(tr("Invalid YAML{where}: {problem}", where=where, problem=getattr(e, "problem", e))) from e
    if not isinstance(data, dict):
        raise ValueError(tr("the file must be a YAML dictionary"))
    return data


def check_achievements(text):
    """Contrôle un texte de succès : {"ok", "error", "warnings", "defs"}. `defs` : les définitions valides."""
    try:
        data = parse_text(text)
        if not isinstance(data.get("achievements"), list):
            raise ValueError(tr("the file must contain an “achievements” list"))
        defs = tracker.load_defs(data)
    except ValueError as e:
        return {"ok": False, "error": str(e), "warnings": [], "defs": []}
    return {"ok": True, "error": "", "warnings": rules.lint(data), "defs": defs}


def check_preset(text):
    """Contrôle un texte d'auto-splitter : {"ok", "error", "warnings", "preset"}."""
    import os
    import tempfile
    try:
        parse_text(text)
        fd, path = tempfile.mkstemp(suffix=".yaml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            preset = SR.read_preset(path)
        finally:
            os.unlink(path)
    except ValueError as e:
        return {"ok": False, "error": str(e), "warnings": [], "preset": None}
    warnings = []
    if not preset["auto"]["start_regex"]:
        warnings.append(tr("no “start”: the timer is started by hand"))
    unmatched = [n for n, m in preset["splits"] if not m]
    if unmatched:
        warnings.append(tr("splits taken by hand (no “match”): {names}", names=", ".join(unmatched)))
    for key, pattern in preset["auto"].items():
        if pattern and re.search(pattern, ""):
            warnings.append(tr("“{key}” matches an empty line", key=key))
    return {"ok": True, "error": "", "warnings": warnings, "preset": preset}


# ---------- test à sec ----------
def read_lines(path, limit=MAX_LINES):
    """Lignes d'un fichier de log (UTF-8 tolérant ; gzip accepté)."""
    with open(path, "rb") as f:
        data = f.read(256 * 1024 * 1024)
    if data[:2] == b"\x1f\x8b":
        data = tracker._gunzip(data)
    return data.decode("utf-8", "replace").splitlines()[:limit]


def dry_run_achievements(text, lines, header=None):
    """Rejoue `lines` sur les succès du texte, sans rien enregistrer. Renvoie {"ok", "error", "warnings",
    "results": [{id, name, op, progress, target, unlocked, line, text}]} : `line` est le rang (dès 1) de la
    ligne qui a débloqué le succès, `text` cette ligne. Un succès qui ne se débloque jamais est signalé par
    `unlocked` faux et sa progression finale."""
    chk = check_achievements(text)
    if not chk["ok"]:
        return {**chk, "results": []}
    defs = chk["defs"]
    head = header if header is not None else rules.parse_header(parse_text(text))
    clock = rules.LineClock.from_header(head)
    states = {d["id"]: rules.new_state() for d in defs}
    for n, line in enumerate(lines, 1):
        rules.run(defs, states, [line], n, clock)          # `now` = rang de la ligne : il date le déblocage
        if all(st["unlocked_at"] for st in states.values()):
            break
    results = []
    for d in defs:
        st = states[d["id"]]
        at = int(st["unlocked_at"]) if st["unlocked_at"] else 0
        results.append({"id": d["id"], "name": d["name"], "op": d["op"], "target": d["target"],
                        "progress": st["count"] if d["op"] not in ("sum", "max") else st["value"],
                        "unlocked": bool(at), "line": at,
                        "text": lines[at - 1].strip()[:200] if 0 < at <= len(lines) else ""})
    return {**{k: chk[k] for k in ("ok", "error", "warnings")}, "results": results}


def dry_run_splits(text, lines):
    """Rejoue `lines` sur un auto-splitter (voir `speedrun.simulate`). Renvoie {"ok", "error", "warnings",
    "events", "state", "reached", "total", "never"}."""
    chk = check_preset(text)
    if not chk["ok"]:
        return {**{k: chk[k] for k in ("ok", "error", "warnings")}, "events": [], "state": "idle",
                "reached": 0, "total": 0, "never": []}
    sim = SR.simulate(chk["preset"], lines)
    return {**{k: chk[k] for k in ("ok", "error", "warnings")}, **sim}


def summary(report):
    """Résumé d'une exécution à sec en quelques lignes de texte (CLI)."""
    out = []
    if not report["ok"]:
        return [f"✗ {report['error']}"]
    if "results" in report:
        done = sum(1 for r in report["results"] if r["unlocked"])
        out.append(tr("{done}/{total} achievements unlocked", done=done, total=len(report["results"])))
        for r in report["results"]:
            if r["unlocked"]:
                out.append("  ✓ " + tr("{name} — line {n}: {text}", name=r["name"], n=r["line"], text=r["text"]))
            else:
                out.append(f"  · {r['name']} — {r['progress']:g}/{r['target']:g}")
    else:
        out.append(tr("{reached}/{total} splits reached ({state})", reached=report["reached"],
                      total=report["total"], state=report["state"]))
        for e in report["events"]:
            out.append(f"  {e['line']:>7}  {e['kind']:<7} {e['name']:<24} {e['text']}".rstrip())
        for n in report["never"]:
            out.append("  · " + tr("never reached: {name}", name=n))
    out += [f"  ⚠ {w}" for w in report["warnings"]]
    return out


# ---------- assistant : lire un log et proposer des règles ----------
_NUM = re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)?(?![\w.])")
_HEX = re.compile(r"\b(?:0x)?[0-9a-fA-F]{8,}\b")
_STAMP = re.compile(r"^\W{0,2}(?:\d{4}-\d\d-\d\d[T ])?\d{1,2}:\d\d:\d\d(?:[.,]\d+)?\W{0,2}\s*|^\W{0,2}\d{10,13}(?:\.\d+)?\W{0,2}\s*")
_LEVEL = re.compile(r"^(?:\[?(?:INFO|DEBUG|WARN(?:ING)?|ERROR|TRACE)\]?:?\s*)", re.I)


def strip_prefix(line):
    """La ligne sans l'heure ni le niveau (« [21:05:09] [INFO] » en tête)."""
    t = _STAMP.sub("", line.strip(), count=1)
    t = _LEVEL.sub("", t, count=1)
    return _STAMP.sub("", t, count=1).strip()


def templatize(line):
    """(modèle, nombres) d'une ligne : les nombres deviennent « # », les longs identifiants hexadécimaux « <id> »."""
    body = _HEX.sub("<id>", strip_prefix(line))
    nums = [float(n.replace(",", ".")) for n in _NUM.findall(body)]
    return re.sub(r"\s+", " ", _NUM.sub("#", body)), nums


def _regex_of(template, keep_last_number=False):
    """Expression régulière qui reconnaît un modèle : texte échappé, « # » → nombre, « <id> » → identifiant."""
    parts = re.split(r"(#|<id>)", template)
    out, nth = [], 0
    total = parts.count("#")
    for p in parts:
        if p == "#":
            nth += 1
            out.append(r"(-?\d+(?:[.,]\d+)?)" if keep_last_number and nth == total else r"-?\d+(?:[.,]\d+)?")
        elif p == "<id>":
            out.append(r"[0-9A-Fa-f]{8,}")
        else:
            out.append(re.escape(p))
    return "".join(out)


def scan_log(lines, limit=40, min_count=1):
    """Lit un log et résume ses événements : une entrée par modèle de ligne, du plus fréquent au plus rare.

    [{template, count, example, first (rang), numbers: (min, max) | None, regex}] — `numbers` : étendue du
    dernier nombre de la ligne quand il varie (compteurs, scores, niveaux) ; `regex` : expression qui capture
    ce nombre. Les lignes vides sont ignorées."""
    groups = OrderedDict()
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        tpl, nums = templatize(line)
        if not tpl:
            continue
        g = groups.setdefault(tpl, {"template": tpl, "count": 0, "example": line.strip()[:200], "first": n,
                                    "nums": []})
        g["count"] += 1
        if nums:
            g["nums"].append(nums[-1])
    out = []
    for g in groups.values():
        if g["count"] < min_count:
            continue
        nums = g.pop("nums")
        varies = len(set(nums)) > 1
        g["numbers"] = (min(nums), max(nums)) if varies else None
        g["regex"] = _regex_of(g["template"], keep_last_number=varies)
        out.append(g)
    out.sort(key=lambda g: (-g["count"], g["first"]))
    return out[:limit]


def _stems(lines, min_values=3):
    """Lignes de même début mais dont la fin change (« Enemy killed: Goblin / Orc… ») : candidats « distinct »."""
    by = {}
    for line in lines:
        body = strip_prefix(line)
        m = re.match(r"^(.{4,}?[:=]\s*)([^\s#][^\n]{0,60})$", body)
        if not m:
            continue
        stem, val = _NUM.sub("#", m.group(1)), m.group(2).strip()
        if _NUM.fullmatch(val):
            continue
        by.setdefault(stem, Counter())[val] += 1
    out = [{"stem": k, "values": len(v), "total": sum(v.values()), "sample": list(v)[:4]}
           for k, v in by.items() if len(v) >= min_values]
    out.sort(key=lambda s: -s["values"])
    return out


def _title(text, limit=48):
    t = re.sub(r"\s+", " ", re.sub(r"[#<>:=]+", " ", text)).strip(" -.")
    return (t[:1].upper() + t[1:])[:limit] or tr("Event")


def _name_of(line):
    """Nom lisible d'un jalon : la ligne sans heure ni ponctuation de tête, chiffres compris."""
    t = re.sub(r"[<>:=_]+", " ", strip_prefix(line))
    t = re.sub(r"\s+", " ", t).strip(" -.")
    return (t[:1].upper() + t[1:])[:48] or tr("Event")


def _round_down(n):
    """Seuil « rond » inférieur ou égal à n (1, 2, 5, 10, 25, 50, 100, 250…)."""
    if n < 2:
        return 1
    best = 1
    for base in (1, 10, 100, 1000, 10000, 100000):
        for k in (1, 2.5, 5):
            v = int(base * k)
            if v <= n:
                best = max(best, v)
    return best


def suggest_achievements(lines, limit=25):
    """Brouillon de succès pour un log : [{id, name, description, <règle>, count}] prêts à passer à `to_yaml`.

    - un événement rare (≤ 3 fois) → `match` simple (« une fois ») ;
    - un événement répété → `match` avec `count` rond (≤ ce qu'on a vu) ;
    - un compteur qui monte (le dernier nombre de la ligne) → `max` ;
    - une liste de valeurs (« Killed: Goblin », « Killed: Orc »…) → `distinct`.
    Les lignes de bruit (une seule occurrence d'un modèle trop générique) ne sont pas proposées : à relire."""
    scan = scan_log(lines, limit=limit * 3)
    out, used = [], set()

    def add(item):
        base, n = item["id"], 2
        while item["id"] in used:
            item["id"], n = f"{base}-{n}", n + 1
        used.add(item["id"])
        out.append(item)

    for s in _stems(lines)[:6]:
        base = rules.slug(_title(s["stem"]))
        add({"id": f"{base}-distinct", "name": tr("{what}: variety", what=_title(s["stem"])),
             "description": tr("{n} different values ({sample}…)", n=s["values"], sample=", ".join(s["sample"][:3])),
             "distinct": _regex_of(s["stem"].rstrip()) + r"\s*(?P<v>\S.*?)\s*$",
             "count": s["values"]})
    stems = [s["stem"] for s in _stems(lines)[:6]]
    for s in scan:
        if len(out) >= limit:
            break
        if any(s["template"].startswith(st) for st in stems):
            continue                                        # déjà couvert par le succès « distinct »
        text = _title(s["template"].replace("#", ""))
        if s["numbers"] and s["numbers"][1] > s["numbers"][0] and s["numbers"][1] >= 2:
            top = int(s["numbers"][1])
            add({"id": f"{rules.slug(text)}-max", "name": f"{text}: {_round_down(top)}",
                 "description": tr("Reach {n} (“{line}”)", n=_round_down(top), line=s["example"][:60]),
                 "max": s["regex"], "count": _round_down(top)})
        elif s["count"] <= 3:
            add({"id": rules.slug(text), "name": text, "description": f"“{s['example'][:70]}”",
                 "match": s["regex"]})
        else:
            add({"id": f"{rules.slug(text)}-x{_round_down(s['count'])}", "name": f"{text} ×{_round_down(s['count'])}",
                 "description": tr("{n} times (“{line}”)", n=_round_down(s["count"]), line=s["example"][:60]),
                 "match": s["regex"], "count": _round_down(s["count"])})
    return out


def to_yaml(items, game_name="My game"):
    """Texte YAML d'un fichier de succès à partir de `suggest_achievements`."""
    data = {"game": {"name": game_name, "version": "0.1"}, "achievements": items}
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100)


_START = re.compile(r"new ?game|game ?start|start(ed|ing)?\b|begin|new run|run start|load(ed)? save", re.I)
_PAUSE = re.compile(r"load(ing)?\W*(start|begin|screen|on)|enter(ing)? load|begin load", re.I)
_RESUME = re.compile(r"load(ing)?\W*(end|done|finish|complete|off)|(exit|leave|end)(ing)? load|loaded\b", re.I)


def suggest_splits(lines, limit=20):
    """Brouillon d'auto-splitter : les lignes qui n'arrivent qu'une fois (ou presque) sont des jalons.

    Renvoie {"start", "pause", "resume", "splits": [{name, match, line}]} : `start` : première ligne qui
    ressemble à un départ ; `pause` / `resume` : modèles de début et fin de chargement s'il y en a ; les
    jalons sont pris dans l'ordre du log, une fois chacun."""
    counts = Counter(templatize(l)[0] for l in lines if l.strip())
    seen, milestones, start = set(), [], None
    pause = resume = ""
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        tpl, _ = templatize(line)
        if _PAUSE.search(line) and not pause:
            pause = _regex_of(tpl)
            continue
        if _RESUME.search(line) and not resume and pause:
            resume = _regex_of(tpl)
            continue
        if start is None and _START.search(line):
            start = _regex_of(tpl)
            continue
        if tpl in seen or counts[tpl] > 2 or (pause and re.search(pause, line)) or (resume and re.search(resume, line)):
            continue
        seen.add(tpl)
        milestones.append({"name": _name_of(line), "match": _regex_of(tpl) + "$", "line": n})
    return {"start": start or "", "pause": pause, "resume": resume, "splits": milestones[:limit]}


def splits_to_yaml(sug, name="Any%", game_name="My game"):
    data = {"game": {"name": game_name, "version": "0.1"}, "name": name}
    for key in ("start", "pause", "resume"):
        if sug[key]:
            data[key] = sug[key]
    data["splits"] = [{"name": s["name"], "match": s["match"]} for s in sug["splits"]]
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100)
