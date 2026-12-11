#!/usr/bin/env python3
"""rules.py — moteur de règles des succès YAML.

Un succès porte UNE règle principale parmi :

  match: <regex>            une ligne correspond (compteur avec `count`)
  any:   [<regex>, …]       au moins un pattern sur la ligne
  all:   [<regex>, …]       chaque pattern apparaît quelque part dans le log
  sequence: [<regex>, …]    les patterns apparaissent DANS L'ORDRE (étapes successives)
  distinct: <regex>         `count` valeurs différentes capturées (groupe nommé `v`, sinon 1er groupe)
  sum:  <regex>             somme des nombres capturés ≥ `count`
  max:  <regex>             plus grand nombre capturé ≥ `count`
  all_of: [<id>, …]         méta-succès : tous les succès listés sont débloqués
  any_of: [<id>, …]         méta-succès : au moins `count` (1 par défaut) des succès listés

et des modificateurs facultatifs, valables pour toutes les règles sur lignes :

  exclude:  <regex>|[…]     une ligne qui correspond est ignorée
  reset_on: <regex>|[…]     remet la progression à zéro (« sans mourir », « d'affilée »)
  requires: [<id>, …]       ne compte qu'une fois ces succès débloqués
  count: N                  seuil (défaut : 1 ; `all` : nombre de patterns ; `sequence` : nombre d'étapes)
  case_insensitive: true
  within: 90 | "5m"         fenêtre de temps (secondes, ou « 90s », « 5m », « 1h30m », « 1:30 ») : `match`,
                            `any` et `distinct` comptent `count` événements DANS cette fenêtre glissante ;
                            `sequence` doit aller de sa première à sa dernière étape dans la fenêtre
  replaces: [<id>, …]       anciens ids de ce succès (renommé dans une nouvelle version du pack) : leurs
                            déblocages lui sont conservés

Les règles `within` lisent l'HEURE de chaque ligne (bloc `game:` : `timestamp` = regex dont le 1er groupe est
l'heure, `timestamp_format` = format strptime ; sans eux : ISO « 2026-03-04 21:05:09 », « 21:05:09 » ou une
date Unix en tête de ligne). Une ligne sans heure ne compte jamais pour une règle `within`.

Les règles historiques (match / any / all + count) gardent exactement leur comportement.
La progression de chaque succès est un petit état (`State`) rejoué ligne à ligne : le
moteur ne lit jamais le log lui-même, tracker.scan() lui donne les nouvelles lignes.
"""
import datetime
import json
import re
import unicodedata

LEGACY_OPS = ("match", "any", "all")
LINE_OPS = LEGACY_OPS + ("sequence", "distinct", "sum", "max")
META_OPS = ("all_of", "any_of")
PRIMARY = LINE_OPS + META_OPS
MODIFIERS = ("exclude", "reset_on", "requires", "count", "case_insensitive", "within")
COMMON = ("id", "name", "description", "icon", "hidden", "replaces")
WINDOW_OPS = ("match", "any", "distinct", "sequence")
KNOWN_KEYS = frozenset(PRIMARY + MODIFIERS + COMMON)
HEADER_KEYS = ("name", "steam_appid", "aliases", "author", "version", "language", "log", "mod", "description", "url",
               "snapshot", "log_paths", "timestamp", "timestamp_format")


def slug(name):
    """« Première quête » → « premiere-quete » (id par défaut d'un succès)."""
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s or "achievement"


def duration(v):
    """Durée en secondes (float) d'un `within` : nombre, « 90s », « 5m », « 1h30m », « 1:30 » ; None si invalide."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else None
    t = str(v).strip().lower()
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s?)?", t)
    if m and any(m.groups()) and (any(c in t for c in "hms") or t.replace(".", "", 1).isdigit()):
        h, mi, sec = (float(x or 0) for x in m.groups())
        total = h * 3600 + mi * 60 + sec
        return total if total > 0 else None
    m = re.fullmatch(r"(\d+):(\d{1,2})", t)
    if m:
        total = int(m.group(1)) * 60 + int(m.group(2))
        return float(total) if total > 0 else None
    return None


class LineClock:
    """Heure d'une ligne de log, en secondes. Voir l'en-tête du module pour les formats reconnus.
    L'heure seule (« 21:05:09 ») passe minuit : un retour en arrière compte comme un nouveau jour."""
    ISO = re.compile(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(?:[.,](\d+))?")
    TOD = re.compile(r"(?<![\d:])(\d{1,2}):(\d\d):(\d\d)(?:[.,](\d+))?(?![\d:])")
    EPOCH = re.compile(r"^\W{0,2}(\d{10,13})(?:\.(\d+))?(?!\d)")

    def __init__(self, regex=None, fmt=None):
        self.rx, self.fmt = None, fmt or None
        if regex:
            try:
                self.rx = re.compile(regex)
            except re.error:
                self.rx = None
        self._day, self._last = 0, None

    @classmethod
    def from_header(cls, head):
        return cls((head or {}).get("timestamp"), (head or {}).get("timestamp_format"))

    def _auto(self, text, anchored):
        if not anchored:                           # texte déjà isolé par `timestamp` : un nombre = des secondes
            try:
                v = float(text.strip().replace(",", "."))
                return v / 1000 if v > 1e11 else v
            except ValueError:
                pass
        m = self.ISO.search(text[:80] if anchored else text)
        if m:
            y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
            frac = float("0." + m.group(7)) if m.group(7) else 0.0
            try:
                return datetime.datetime(y, mo, d, h, mi, s).timestamp() + frac
            except ValueError:
                return None
        m = self.EPOCH.search(text)
        if m:
            v = float(m.group(1) + ("." + m.group(2) if m.group(2) else ""))
            return v / 1000 if v > 1e11 else v
        m = self.TOD.search(text[:40] if anchored else text)
        if m:
            h, mi, s = (int(x) for x in m.groups()[:3])
            frac = float("0." + m.group(4)) if m.group(4) else 0.0
            sec = h * 3600 + mi * 60 + s + frac
            if self._last is not None and sec + self._day * 86400 < self._last - 43200:
                self._day += 1                     # minuit passé
            self._last = sec + self._day * 86400
            return self._last
        return None

    def parse(self, line):
        if self.rx is None and not self.fmt:
            return self._auto(line, True)
        text = line
        if self.rx is not None:
            m = self.rx.search(line)
            if not m:
                return None
            text = m.group(1) if self.rx.groups else m.group(0)
        if self.fmt:
            try:
                return datetime.datetime.strptime(text.strip(), self.fmt).timestamp()
            except ValueError:
                return None
        return self._auto(text, False)


# ---------- lecture / validation ----------

def _strings(v, name, field, strip=False):
    """Chaîne ou liste de chaînes non vides → liste ; None → [].

    Les expressions ne sont PAS rognées : une espace finale fait partie d'un pattern
    (« item=189 » ne doit pas reconnaître « item=1890 »). Seuls les ids le sont."""
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise ValueError(f"« {name} » : « {field} » doit être une expression ou une liste d'expressions")
    return [x.strip() if strip else x for x in v]


def _ids(v, name, field):
    out = _strings(v, name, field, strip=True)
    if not out:
        raise ValueError(f"« {name} » : « {field} » ne peut pas être vide")
    return out


def _compile(p, flags, name, field):
    try:
        return re.compile(p, flags)
    except re.error as e:
        raise ValueError(f"« {name} » : expression invalide dans « {field} » : {e}") from e


def _group(rx, name, field):
    """Groupe capturé par une règle distinct / sum / max : `v` s'il existe, sinon le 1er."""
    if rx.groups < 1:
        raise ValueError(f"« {name} » : « {field} » doit capturer une valeur avec un groupe ( … )")
    return "v" if "v" in rx.groupindex else 1


def _primary_ops(a):
    """Règles principales présentes, dans l'ordre de PRIMARY."""
    out = []
    for op in PRIMARY:
        v = a.get(op)
        if op == "match":
            if isinstance(v, str) and v.strip():
                out.append(op)
        elif op in ("distinct", "sum", "max"):
            if v is not None:
                out.append(op)
        elif isinstance(v, list) and any(isinstance(p, str) and p.strip() for p in v):
            out.append(op)
    return out


def compile_def(a, index):
    """Valide un succès du YAML et renvoie sa définition (voir tracker.load_tracker)."""
    if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not a["name"].strip():
        raise ValueError(f"succès n°{index + 1} : nom manquant")
    name = a["name"].strip()
    ach_id = str(a.get("id") or slug(name))
    if not ach_id or re.search(r"\s", ach_id):
        raise ValueError(f"« {name} » : id invalide : {ach_id!r}")
    ops = _primary_ops(a)
    if not ops:
        raise ValueError(f"« {name} » : il faut une règle (« match », « any », « all », « sequence », "
                         f"« distinct », « sum », « max », « all_of » ou « any_of »)")
    if len(ops) > 1 and any(o not in LEGACY_OPS for o in ops):
        raise ValueError(f"« {name} » : une seule règle principale, trouvé : {', '.join(ops)}")
    op = ops[0]           # anciens fichiers : match > any > all, comme avant
    flags = re.IGNORECASE if a.get("case_insensitive") else 0

    patterns, members, group = [], [], None
    if op == "match":
        patterns = [a["match"].strip()]
    elif op in ("any", "all", "sequence"):
        patterns = _strings([p for p in a[op] if isinstance(p, str) and p.strip()], name, op)
    elif op in ("distinct", "sum", "max"):
        patterns = _strings(a[op], name, op)
        if len(patterns) != 1:
            raise ValueError(f"« {name} » : « {op} » prend une seule expression")
    else:
        members = _ids(a[op], name, op)
    regexes = [_compile(p, flags, name, op) for p in patterns]
    if op in ("distinct", "sum", "max"):
        group = _group(regexes[0], name, op)

    # seuil
    numeric = op in ("sum", "max")
    if "count" in a:
        count = a["count"]
        if numeric:
            if isinstance(count, bool) or not isinstance(count, (int, float)) or count <= 0:
                raise ValueError(f"« {name} » : « count » doit être un nombre > 0")
        elif not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise ValueError(f"« {name} » : « count » doit être un entier ≥ 1")
    elif numeric:
        raise ValueError(f"« {name} » : « {op} » demande un seuil « count »")
    elif op in ("all", "sequence"):
        count = len(patterns)
    elif op == "all_of":
        count = len(members)
    else:
        count = 1
    if op in ("all_of",) and count > len(members):
        raise ValueError(f"« {name} » : « count » dépasse le nombre de succès listés")
    if op == "any_of" and count > len(members):
        raise ValueError(f"« {name} » : « count » dépasse le nombre de succès listés")
    if op in ("all", "sequence") and count > len(patterns):
        raise ValueError(f"« {name} » : « count » dépasse le nombre de patterns")
    if isinstance(count, float) and count.is_integer():
        count = int(count)

    within = 0.0
    if a.get("within") is not None:
        within = duration(a["within"])
        if within is None:
            raise ValueError(f"« {name} » : « within » doit être une durée > 0 (90, « 90s », « 5m », « 1h30m »)")
        if op not in WINDOW_OPS:
            raise ValueError(f"« {name} » : « within » ne s'applique pas à « {op} » "
                             f"(seulement {', '.join(WINDOW_OPS)})")
    replaces = _strings(a.get("replaces"), name, "replaces", strip=True)
    exclude = [_compile(p, flags, name, "exclude") for p in _strings(a.get("exclude"), name, "exclude")]
    reset = [_compile(p, flags, name, "reset_on") for p in _strings(a.get("reset_on"), name, "reset_on")]
    requires = _strings(a.get("requires"), name, "requires", strip=True)
    if op in META_OPS and (exclude or reset or requires):
        raise ValueError(f"« {name} » : « exclude », « reset_on » et « requires » ne s'appliquent pas à un méta-succès")
    return {"id": ach_id, "name": name, "description": str(a.get("description") or ""),
            "icon": str(a.get("icon") or ""), "hidden": bool(a.get("hidden")),
            "op": op, "patterns": patterns, "regexes": regexes, "target": count,
            "members": members, "group": group, "exclude": exclude, "reset": reset,
            "requires": requires, "within": within, "replaces": replaces}


def check_graph(defs):
    """Références (requires / all_of / any_of) : ids connus, pas de cycle."""
    ids = {d["id"]: d for d in defs}
    for d in defs:
        for ref in d["requires"] + d["members"]:
            if ref not in ids:
                raise ValueError(f"« {d['name']} » : succès inconnu « {ref} »")
            if ref == d["id"]:
                raise ValueError(f"« {d['name']} » : se référence lui-même")
    state = {}

    def visit(i, path):
        if state.get(i) == 2:
            return
        if state.get(i) == 1:
            raise ValueError("dépendance circulaire : " + " → ".join(path + [i]))
        state[i] = 1
        d = ids[i]
        for ref in d["requires"] + d["members"]:
            visit(ref, path + [i])
        state[i] = 2

    for i in ids:
        visit(i, [])


def lint(data):
    """Avertissements non bloquants sur un YAML déjà valide (coquilles, oublis).

    Utilisé par `ludodex repo validate` ; l'application, elle, ignore les clés inconnues."""
    out = []
    names = {}
    for i, a in enumerate(data.get("achievements") or []):
        if not isinstance(a, dict):
            continue
        label = a.get("name") or f"n°{i + 1}"
        for k in a:
            if k not in KNOWN_KEYS:
                out.append(f"« {label} » : clé inconnue « {k} » (coquille ?)")
        if not a.get("description"):
            out.append(f"« {label} » : pas de description")
        if a.get("name") in names:
            out.append(f"« {label} » : nom en double (n°{names[a['name']] + 1})")
        names.setdefault(a.get("name"), i)
        if a.get("within") is not None and a.get("sequence") is None and not (isinstance(a.get("count"), int)
                                                                              and a["count"] >= 2):
            out.append(f"« {label} » : « within » ne sert qu'avec « count » ≥ 2 (ou « sequence »)")
        for op in LINE_OPS:
            pats = a.get(op)
            for p in ([pats] if isinstance(pats, str) else pats if isinstance(pats, list) else []):
                try:
                    if isinstance(p, str) and re.search(p, ""):
                        out.append(f"« {label} » : « {op} » correspond à une ligne vide (tout débloquerait)")
                except re.error:
                    pass
    return out


def parse_header(data):
    """Bloc facultatif `game:` d'un YAML (nom, appid, auteur, mod…) ; {} s'il manque."""
    h = data.get("game") if isinstance(data, dict) else None
    if not isinstance(h, dict):
        return {}
    out = {}
    for k in HEADER_KEYS:
        v = h.get(k)
        if v is None or v == "":
            continue
        if k in ("aliases", "log_paths"):
            v = [str(x) for x in v] if isinstance(v, list) else [str(v)]
        elif k == "steam_appid":
            try:
                v = int(v)
            except (TypeError, ValueError):
                continue
        elif k == "snapshot":
            # Le « log » est un fichier d'état que le jeu RÉÉCRIT en entier
            # (préférences, sauvegarde texte…) : relu depuis le début à chaque scan.
            v = v is True or str(v).strip().lower() in ("1", "true", "yes")
        else:
            v = str(v)
        out[k] = v
    return out


# ---------- état et évaluation ----------

def new_state():
    return {"count": 0, "unlocked_at": 0, "seen": set(), "step": 0, "value": 0.0,
            "times": [], "stamps": {}, "t0": 0.0}


def load_state(d, row):
    """État d'un succès depuis sa ligne `achievements` (ou neuf si absente)."""
    st = new_state()
    if row is None:
        return st
    st["count"], st["unlocked_at"] = row["count"], row["unlocked_at"]
    if d["op"] == "all":
        st["seen"] = {s for s in (row["seen_patterns"] or "").split(",") if s}
    extra = {}
    try:
        extra = json.loads(row["state"]) if row["state"] else {}
    except (ValueError, KeyError, IndexError):
        extra = {}
    if d["op"] == "distinct":
        st["seen"] = set(extra.get("seen", []))
        st["stamps"] = {str(k): float(v) for k, v in (extra.get("stamps") or {}).items()}
    elif d["op"] == "sequence":
        st["step"] = int(extra.get("step", st["count"]))
        st["t0"] = float(extra.get("t0", 0.0))
    elif d["op"] in ("sum", "max"):
        st["value"] = float(extra.get("value", st["count"]))
    if d["op"] in ("match", "any"):
        st["times"] = [float(t) for t in extra.get("times", [])]
    return st


def dump_state(d, st):
    """(seen_patterns, state_json) à écrire en base."""
    if d["op"] == "all":
        return ",".join(sorted(st["seen"])), ""
    if d["op"] == "distinct":
        extra = {"seen": sorted(st["seen"])}
        if d["within"]:
            extra["stamps"] = st["stamps"]
        return "", json.dumps(extra, ensure_ascii=False)
    if d["op"] == "sequence":
        return "", json.dumps({"step": st["step"], "t0": st["t0"]} if d["within"] else {"step": st["step"]})
    if d["op"] in ("match", "any") and d["within"] and st["times"]:
        return "", json.dumps({"times": st["times"]})
    if d["op"] in ("sum", "max"):
        return "", json.dumps({"value": st["value"]})
    return "", ""


def number(text):
    """Nombre d'un texte de log : « 1 234 », « 1,234 », « 1.234,5 », « 3,5 ». None si illisible."""
    t = str(text).strip().replace(" ", "").replace(" ", "").replace(" ", "")
    if "," in t and "." in t:
        t = t.replace(",", "") if t.rfind(".") > t.rfind(",") else t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(,\d{3})+", t):
        t = t.replace(",", "")
    else:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _reset(st):
    st.update(count=0, seen=set(), step=0, value=0.0, times=[], stamps={}, t0=0.0)


def feed(d, st, line, unlocked, now, ts=None):
    """Rejoue une ligne de log sur la définition `d`. `unlocked(id)` dit si un autre succès est acquis.

    `ts` : heure de la ligne (secondes), None si elle n'en a pas — une règle `within` ne compte alors pas la ligne.

    Renvoie True si la progression a bougé ; pose `unlocked_at` dès que le seuil est atteint
    (un `requires` doit voir, dans le même scan, ce qui vient d'être débloqué)."""
    if st["unlocked_at"] or d["op"] in META_OPS:
        return False
    if d["reset"] and any(r.search(line) for r in d["reset"]):
        moved = bool(st["count"] or st["seen"] or st["step"] or st["value"] or st["times"])
        _reset(st)
        return moved
    if d["requires"] and not all(unlocked(i) for i in d["requires"]):
        return False
    if d["exclude"] and any(r.search(line) for r in d["exclude"]):
        return False
    op, rx = d["op"], d["regexes"]
    window = d["within"]
    if op in ("match", "any"):
        if not (rx[0].search(line) if op == "match" else any(r.search(line) for r in rx)):
            return False
        if window:
            if ts is None:
                return False
            st["times"] = [t for t in st["times"] if t >= ts - window] + [ts]
            st["count"] = len(st["times"])
        else:
            st["count"] += 1
    elif op == "all":
        new = {str(i) for i, r in enumerate(rx) if r.search(line)} - st["seen"]
        if not new:
            return False
        st["seen"] |= new
        st["count"] = len(st["seen"])
    elif op == "sequence":
        expired = False
        if window and st["step"] > 0:
            if ts is None:
                return False
            if ts - st["t0"] > window:                 # trop lent : on repart de la première étape
                st["step"], st["count"], expired = 0, 0, True
        if st["step"] >= len(rx) or not rx[st["step"]].search(line):
            return expired
        if window:
            if ts is None:
                return False
            if st["step"] == 0:
                st["t0"] = ts
        st["step"] += 1
        st["count"] = st["step"]
    else:                                    # distinct / sum / max
        m = rx[0].search(line)
        if not m:
            return False
        raw = m.group(d["group"])
        if raw is None:
            return False
        if op == "distinct" and window:
            if ts is None:
                return False
            val = raw.strip()
            st["stamps"] = {v: t for v, t in st["stamps"].items() if t >= ts - window}
            st["stamps"][val] = ts
            st["seen"] = set(st["stamps"])
            st["count"] = len(st["seen"])
        elif op == "distinct":
            val = raw.strip()
            if val in st["seen"]:
                return False
            st["seen"].add(val)
            st["count"] = len(st["seen"])
        else:
            x = number(raw)
            if x is None:
                return False
            if op == "sum":
                st["value"] += x
            elif x > st["value"]:
                st["value"] = x
            else:
                return False
            st["count"] = int(min(st["value"], d["target"]))
    if op not in ("sum", "max"):
        st["count"] = min(st["count"], int(d["target"]))
    if reached(d, st):
        st["unlocked_at"] = now
    return True


def reached(d, st):
    if d["op"] in ("sum", "max"):
        return st["value"] >= d["target"]
    return st["count"] >= d["target"]


def resolve_metas(defs, states, now):
    """Méta-succès (all_of / any_of) : débloqués dès que leurs membres le sont, jusqu'à stabilité."""
    metas = [d for d in defs if d["op"] in META_OPS]
    changed = True
    while changed:
        changed = False
        for d in metas:
            st = states[d["id"]]
            if st["unlocked_at"]:
                continue
            n = sum(1 for m in d["members"] if states[m]["unlocked_at"])
            st["count"] = min(n, d["target"])
            if n >= d["target"]:
                st["unlocked_at"] = now
                changed = True


def run(defs, states, lines, now, clock=None):
    """Rejoue `lines` sur tous les succès (`states` : {id: état}, modifié en place).
    `clock` : `LineClock` qui lit l'heure des lignes (nécessaire aux seules règles `within`)."""
    def unlocked(i):
        return bool(states[i]["unlocked_at"])

    active = [d for d in defs if d["op"] not in META_OPS and not states[d["id"]]["unlocked_at"]]
    needs_clock = any(d["within"] for d in active)
    for line in lines:
        if not active:
            break
        fresh = False
        ts = clock.parse(line) if clock is not None and needs_clock else None
        for d in active:
            st = states[d["id"]]
            feed(d, st, line, unlocked, now, ts)
            fresh = fresh or bool(st["unlocked_at"])
        if fresh:
            active = [d for d in active if not states[d["id"]]["unlocked_at"]]
            resolve_metas(defs, states, now)
    resolve_metas(defs, states, now)
