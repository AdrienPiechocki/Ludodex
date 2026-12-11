#!/usr/bin/env python3
"""speedrun.py — speedruns : catégories, splits, chronomètre, statistiques et auto-splitter.

Une CATÉGORIE (« Any% », « 100% »…) appartient à un jeu et porte une liste ordonnée de splits.
Chaque tentative est un RUN ; chaque split franchi garde son temps cumulé et la durée de son
segment. Les temps sont en millisecondes.

L'AUTO-SPLITTER suit le fichier de log qu'écrit un mod du jeu (le même principe que les succès) :
une expression régulière par split, plus départ, remise à zéro, pause et reprise (chargements).

Aucune dépendance à GTK : la page de l'application et le widget de l'overlay s'en servent."""
import datetime
import os
import re
import statistics
import time

from i18n import tr

from . import live
from .db import get_setting, set_setting

# colonnes réglables d'une catégorie : fichier suivi et motifs de l'auto-splitter
AUTO_FIELDS = ("log_path", "start_regex", "reset_regex", "pause_regex", "resume_regex", "igt_regex")
_PRESET_KEYS = {"start_regex": "start", "reset_regex": "reset", "pause_regex": "pause", "resume_regex": "resume",
                "igt_regex": "igt"}

# comparaisons possibles (record personnel, somme des meilleurs segments, moyenne, médiane, dernier run, record du monde)
COMPARISONS = ("pb", "best", "average", "median", "last", "wr")
# chronométrage : « loadless » (chargements retirés, par défaut), « real » (temps réel) ou « igt » (temps de jeu lu dans le log)
TIMINGS = ("loadless", "real", "igt")


def comparison_label(kind):
    return {"pb": tr("Personal best"), "best": tr("Best segments"), "average": tr("Average"),
            "median": tr("Median"), "last": tr("Last run"), "wr": tr("World record")}.get(kind, kind)


def timing_label(kind):
    return {"loadless": tr("Without loads"), "real": tr("Real time"), "igt": tr("In-game time")}.get(kind, kind)


# ---------- catégories ----------
def categories(con, gid):
    return con.execute("SELECT * FROM speedrun_categories WHERE game_id=? ORDER BY position, id", (gid,)).fetchall()


def category(con, cid):
    return con.execute("SELECT * FROM speedrun_categories WHERE id=?", (cid,)).fetchone()


def current_category(con, gid):
    """Catégorie choisie pour ce jeu (la première si aucune ne l'est), ou None."""
    rows = categories(con, gid)
    wanted = get_setting(con, f"speedrun_cat_{gid}")
    return next((r for r in rows if str(r["id"]) == wanted), rows[0] if rows else None)


def set_current(con, gid, cid):
    set_setting(con, f"speedrun_cat_{gid}", str(cid))


def add_category(con, gid, name):
    pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM speedrun_categories WHERE game_id=?",
                      (gid,)).fetchone()[0]
    cid = con.execute("INSERT INTO speedrun_categories (game_id, name, position) VALUES (?,?,?)",
                      (gid, name.strip() or "Any%", pos)).lastrowid
    con.commit()
    set_current(con, gid, cid)
    return cid


def rename_category(con, cid, name):
    if name.strip():
        con.execute("UPDATE speedrun_categories SET name=? WHERE id=?", (name.strip(), cid))
        con.commit()
        live.notify(con, "speedrun")


CATEGORY_FIELDS = ("comparison", "timing", "wr_ms", "src_game", "src_category")


def set_category(con, cid, **fields):
    """Réglages d'une catégorie : comparaison, chronométrage, record du monde et liens speedrun.com."""
    for key, value in fields.items():
        if key not in CATEGORY_FIELDS:
            raise KeyError(key)
        if key == "comparison" and value not in COMPARISONS:
            raise ValueError(value)
        if key == "timing" and value not in TIMINGS:
            raise ValueError(value)
        con.execute(f"UPDATE speedrun_categories SET {key}=? WHERE id=?", (value, cid))
    con.commit()
    live.notify(con, "speedrun")


def set_auto(con, cid, **fields):
    for key, value in fields.items():
        if key not in AUTO_FIELDS:
            raise KeyError(key)
        con.execute(f"UPDATE speedrun_categories SET {key}=? WHERE id=?", (value, cid))
    con.commit()


def delete_category(con, cid):
    """Supprime la catégorie, ses splits et tous ses runs."""
    con.execute("DELETE FROM speedrun_splits WHERE run_id IN (SELECT id FROM speedrun_runs WHERE category_id=?)", (cid,))
    for table, col in (("speedrun_runs", "category_id"), ("speedrun_segments", "category_id"),
                       ("speedrun_practice", "category_id"), ("speedrun_categories", "id")):
        con.execute(f"DELETE FROM {table} WHERE {col}=?", (cid,))
    con.commit()
    live.notify(con, "speedrun")


def games_with_runs(con):
    """Ids des jeux qui ont au moins une catégorie."""
    return {r[0] for r in con.execute("SELECT DISTINCT game_id FROM speedrun_categories")}


# ---------- splits ----------
def segments(con, cid):
    return con.execute("SELECT * FROM speedrun_segments WHERE category_id=? ORDER BY position, id", (cid,)).fetchall()


def add_segment(con, cid, name="", regex="", group=""):
    cat = category(con, cid)
    pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM speedrun_segments WHERE category_id=?",
                      (cid,)).fetchone()[0]
    sid = con.execute("INSERT INTO speedrun_segments (category_id, game_id, position, name, regex, grp) "
                      "VALUES (?,?,?,?,?,?)",
                      (cid, cat["game_id"], pos, name or tr("Split {n}", n=pos + 1), regex, group.strip())).lastrowid
    con.commit()
    live.notify(con, "speedrun")
    return sid


def update_segment(con, sid, name=None, regex=None, group=None):
    """`group` : nom du groupe (« Acte 1 ») ; les splits consécutifs de même groupe n'en font qu'un à l'affichage."""
    for col, value in (("name", name), ("regex", regex), ("grp", None if group is None else group.strip())):
        if value is not None:
            con.execute(f"UPDATE speedrun_segments SET {col}=? WHERE id=?", (value, sid))
    con.commit()
    live.notify(con, "speedrun")


def move_segment(con, sid, delta):
    """Monte (-1) ou descend (+1) un split."""
    r = con.execute("SELECT category_id FROM speedrun_segments WHERE id=?", (sid,)).fetchone()
    if r is None:
        return
    ids = [s["id"] for s in segments(con, r["category_id"])]
    i = ids.index(sid)
    j = min(max(i + delta, 0), len(ids) - 1)
    ids[i], ids[j] = ids[j], ids[i]
    con.executemany("UPDATE speedrun_segments SET position=? WHERE id=?", [(n, s) for n, s in enumerate(ids)])
    con.commit()
    live.notify(con, "speedrun")


def delete_segment(con, sid):
    con.execute("DELETE FROM speedrun_splits WHERE segment_id=?", (sid,))
    con.execute("DELETE FROM speedrun_practice WHERE segment_id=?", (sid,))
    con.execute("DELETE FROM speedrun_segments WHERE id=?", (sid,))
    con.commit()
    live.notify(con, "speedrun")


# ---------- runs et statistiques ----------
def save_run(con, cid, started, times, total_ms=0, segment_ids=None, real_times=None, real_total=0):
    """Enregistre un run. `times` : temps cumulé (ms) à chaque split franchi, None pour un split passé ;
    plus court que la liste des splits si le run est abandonné. `total_ms` > 0 : run terminé.
    `segment_ids` : les splits courus (sinon ceux de la catégorie maintenant). Renvoie l'id du run, ou
    None si la catégorie n'existe plus. `real_times` / `real_total` : les mêmes temps, mesurés en temps réel
    (chargements compris) quand le chronométrage de la catégorie en est un autre."""
    cat = category(con, cid)
    if cat is None:
        return None
    ids = segment_ids if segment_ids is not None else [s["id"] for s in segments(con, cid)]
    rid = con.execute("INSERT INTO speedrun_runs (category_id, game_id, started, total_ms, real_ms) "
                      "VALUES (?,?,?,?,?)", (cid, cat["game_id"], int(started), int(total_ms),
                                             int(real_total))).lastrowid
    prev_id, prev_time = 0, 0
    reals = list(real_times or [])
    for n, (sid, t) in enumerate(zip(ids, times)):
        if t is not None:
            real = reals[n] if n < len(reals) else None
            # durée du segment inconnue si le split précédent a été passé. `prev_segment_id` : un record de
            # segment ne vaut que tant que le split garde le même prédécesseur.
            dur = None if prev_time is None else t - prev_time
            con.execute("INSERT INTO speedrun_splits (run_id, segment_id, prev_segment_id, game_id, time_ms, "
                        "segment_ms, real_ms) VALUES (?,?,?,?,?,?,?)",
                        (rid, sid, prev_id, cat["game_id"], t, dur, real))
        prev_id, prev_time = sid, t
    con.commit()
    live.notify(con, "speedrun")
    return rid


def set_run_video(con, rid, path):
    con.execute("UPDATE speedrun_runs SET video=? WHERE id=?", (str(path), rid))
    con.commit()


def delete_run(con, rid):
    con.execute("DELETE FROM speedrun_splits WHERE run_id=?", (rid,))
    con.execute("DELETE FROM speedrun_runs WHERE id=?", (rid,))
    con.commit()
    live.notify(con, "speedrun")


def runs(con, cid, finished=False, limit=0):
    """Runs de la catégorie, du plus récent au plus ancien, avec le nombre de splits atteints."""
    sql = ("SELECT r.id, r.started, r.total_ms, r.video, (SELECT COUNT(*) FROM speedrun_splits s WHERE s.run_id=r.id) AS reached "
           "FROM speedrun_runs r WHERE r.category_id=?")
    if finished:
        sql += " AND r.total_ms>0"
    sql += " ORDER BY r.started DESC, r.id DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return con.execute(sql, (cid,)).fetchall()


def stats(con, cid):
    """Statistiques d'une catégorie :
      attempts, finished, total_ms (temps passé dans les runs),
      pb (ms ou None), pb_id, pb_times {segment: temps cumulé du PB},
      segments : [{id, name, regex, best, average, pb_segment}] dans l'ordre,
      sum_of_best (ms, None tant qu'un segment n'a pas de record),
      history : [(début, ms)] des runs terminés, du plus ancien au plus récent."""
    segs = segments(con, cid)
    done = list(reversed(runs(con, cid, finished=True)))
    attempts = con.execute("SELECT COUNT(*) FROM speedrun_runs WHERE category_id=?", (cid,)).fetchone()[0]
    played = con.execute(
        "SELECT COALESCE(SUM(CASE WHEN r.total_ms>0 THEN r.total_ms ELSE "
        "COALESCE((SELECT MAX(time_ms) FROM speedrun_splits s WHERE s.run_id=r.id), 0) END), 0) "
        "FROM speedrun_runs r WHERE r.category_id=?", (cid,)).fetchone()[0]
    best_run = min(done, key=lambda r: r["total_ms"], default=None)
    pb_times = {}
    if best_run is not None:
        pb_times = {r["segment_id"]: r["time_ms"] for r in con.execute(
            "SELECT segment_id, time_ms FROM speedrun_splits WHERE run_id=?", (best_run["id"],))}
    out, prev_id, prev_pb = [], 0, 0
    for s in segs:
        r = con.execute("SELECT MIN(segment_ms) AS best, AVG(segment_ms) AS average FROM speedrun_splits "
                        "WHERE segment_id=? AND prev_segment_id=? AND segment_ms IS NOT NULL",
                        (s["id"], prev_id)).fetchone()
        pb = pb_times.get(s["id"])
        out.append({"id": s["id"], "name": s["name"], "regex": s["regex"], "group": s["grp"], "best": r["best"],
                    "average": None if r["average"] is None else int(r["average"]),
                    "pb_segment": None if pb is None or prev_pb is None else pb - prev_pb})
        prev_id, prev_pb = s["id"], pb
    bests = [s["best"] for s in out]
    res = {"attempts": attempts, "finished": len(done), "total_ms": played,
           "pb": best_run["total_ms"] if best_run else None, "pb_id": best_run["id"] if best_run else None,
           "pb_times": pb_times, "segments": out,
           "sum_of_best": sum(bests) if bests and None not in bests else None,
           "history": [(r["started"], r["total_ms"]) for r in done]}
    res["comparisons"] = comparisons(con, cid, res, done[-1]["id"] if done else None)
    res["groups"] = groups(out)
    return res


def _cumulative(segs, values):
    """Temps cumulés par split à partir des durées de segment ; s'arrête au premier segment inconnu."""
    out, total = {}, 0
    for s, v in zip(segs, values):
        if v is None:
            break
        total += v
        out[s["id"]] = total
    return out


def comparisons(con, cid, st, last_id=None):
    """Temps cumulés de chaque comparaison, {nom: {split: ms}} (un dictionnaire vide : pas assez de données) :
    « pb » le record, « best » la somme des meilleurs segments, « average » et « median » des durées de
    segment, « last » le dernier run terminé, « wr » le record du monde de la catégorie (`wr_ms`), réparti
    sur les splits au prorata des meilleurs segments (à défaut du PB) : seul son total est exact."""
    segs = st["segments"]
    out = {"pb": dict(st["pb_times"]),
           "best": _cumulative(segs, [s["best"] for s in segs]),
           "average": _cumulative(segs, [s["average"] for s in segs])}
    medians, prev_id = [], 0
    for s in segs:
        vals = [r[0] for r in con.execute("SELECT segment_ms FROM speedrun_splits WHERE segment_id=? AND "
                                          "prev_segment_id=? AND segment_ms IS NOT NULL", (s["id"], prev_id))]
        medians.append(int(statistics.median(vals)) if vals else None)
        prev_id = s["id"]
    out["median"] = _cumulative(segs, medians)
    out["last"] = {r["segment_id"]: r["time_ms"] for r in con.execute(
        "SELECT segment_id, time_ms FROM speedrun_splits WHERE run_id=?", (last_id,))} if last_id else {}
    cat = category(con, cid)
    wr = cat["wr_ms"] if cat is not None else 0
    out["wr"] = {}
    if wr and segs:
        last = segs[-1]["id"]
        base = next((b for b in (out["best"], out["pb"], out["average"]) if last in b), None)
        if base:
            out["wr"] = {sid: int(round(t * wr / base[last])) for sid, t in base.items()}
            out["wr"][last] = wr
    return out


def groups(segs):
    """Groupes de splits consécutifs de même nom : [{name, first, last}] (rangs inclus) ; un split sans groupe
    n'en fait pas partie."""
    out = []
    for i, s in enumerate(segs):
        name = s.get("group") or ""
        if not name:
            continue
        if out and out[-1]["name"] == name and out[-1]["last"] == i - 1:
            out[-1]["last"] = i
        else:
            out.append({"name": name, "first": i, "last": i})
    return out


def format_time(ms, decimals=2):
    """« 1:02:05.37 », « 2:05.3 », « 5.37 » ; « — » pour un temps inconnu."""
    if ms is None:
        return "—"
    ms = max(0, int(ms))
    sec, frac = divmod(ms, 1000)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    text = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}" if m else str(s)
    return text + (f".{frac:03d}"[:decimals + 1] if decimals else "")


def format_delta(ms):
    """Écart signé : « +1.2 », « −1:03.4 »."""
    return ("−" if ms < 0 else "+") + format_time(abs(ms), 1)


# ---------- chronomètre ----------
class Timer:
    """Chronomètre d'un run. États : « idle » (prêt), « running », « finished ».

    La pause manuelle et celle de l'auto-splitter (« load » : chargements) sont indépendantes : le
    temps ne reprend que lorsque les deux sont levées. L'appelant enregistre le run (voir `record`).

    Deux horloges tournent en parallèle : le temps « sans chargements » (arrêté par les deux pauses) et le
    temps réel (arrêté par la seule pause manuelle). `mode` choisit celle qui fait foi pour les splits :
    « loadless », « real », ou « igt » (temps de jeu communiqué par le log, `set_igt` ; tant qu'il n'a
    rien dit, le temps sans chargements sert). L'autre horloge, réelle, est gardée dans `real_times`."""

    def __init__(self, count, clock=time.monotonic, now=time.time, mode="loadless"):
        self.count, self.clock, self.now = max(1, count), clock, now
        self.mode = mode if mode in TIMINGS else "loadless"
        self.clear()

    def clear(self):
        self.state = "idle"
        self.times = []               # temps cumulé de chaque split franchi (None = passé)
        self.real_times = []          # les mêmes, en temps réel
        self.started = 0              # epoch du départ
        self.igt = None               # dernier temps de jeu lu dans le log (ms)
        self._acc, self._t0 = 0.0, 0.0
        self._racc, self._rt0 = 0.0, 0.0
        self._holds = set()

    @property
    def user_paused(self):
        return "user" in self._holds

    @property
    def index(self):
        """Rang du split en cours."""
        return len(self.times)

    @property
    def paused(self):
        return bool(self._holds)

    def _real_running(self):
        return self.state == "running" and "user" not in self._holds

    def loadless_elapsed(self):
        live = self.clock() - self._t0 if self.state == "running" and not self._holds else 0.0
        return int(round((self._acc + live) * 1000))

    def real_elapsed(self):
        """Temps réel du run en ms (les chargements comptent ; la pause manuelle, non)."""
        if self.state == "finished" and self.real_times and self.real_times[-1] is not None:
            return self.real_times[-1]
        live = self.clock() - self._rt0 if self._real_running() else 0.0
        return int(round((self._racc + live) * 1000))

    def elapsed(self):
        """Temps du run en ms, selon `mode`."""
        if self.state == "finished":
            return self.times[-1]
        if self.mode == "real":
            return self.real_elapsed()
        if self.mode == "igt" and self.igt is not None:
            return self.igt
        return self.loadless_elapsed()

    def set_igt(self, ms):
        """Temps de jeu annoncé par le log (ms) ; ignoré hors d'un run."""
        if self.state != "running" or ms is None or ms < 0:
            return False
        self.igt = int(ms)
        return True

    def start(self):
        if self.state != "idle":
            return False
        self.state, self.started = "running", int(self.now())
        self._t0 = self._rt0 = self.clock()
        return True

    def split(self):
        if self.state != "running" or self._holds - {"load"}:
            return False
        self.times.append(self.elapsed())
        self.real_times.append(self.real_elapsed())
        if len(self.times) >= self.count:
            self.state = "finished"
        return True

    def skip(self):
        """Passe le split en cours sans temps (jamais le dernier : il termine le run)."""
        if self.state != "running" or self.index >= self.count - 1:
            return False
        self.times.append(None)
        self.real_times.append(None)
        return True

    def undo(self):
        """Annule le dernier split ; après la fin du run, le chronomètre repart comme s'il n'avait pas été pris."""
        if not self.times:
            return False
        self.times.pop()
        self.real_times.pop()
        # après l'arrivée : `_acc` et `_t0` n'ont pas bougé, le temps écoulé depuis compte
        self.state = "running"
        return True

    def hold(self, why, on):
        """Pose (`on`) ou lève la pause `why` (« user » ou « load »)."""
        if self.state != "running" or (why in self._holds) == on:
            return False
        was, was_real = bool(self._holds), self._real_running()
        if on:
            self._holds.add(why)
        else:
            self._holds.discard(why)
        if bool(self._holds) != was:
            if self._holds:
                self._acc += self.clock() - self._t0
            else:
                self._t0 = self.clock()
        now_real = self._real_running()
        if was_real and not now_real:
            self._racc += self.clock() - self._rt0
        elif now_real and not was_real:
            self._rt0 = self.clock()
        return True

    def toggle_pause(self):
        return self.hold("user", "user" not in self._holds)

    def record(self):
        """(début, temps cumulés, total_ms) à enregistrer, ou None si rien n'a été couru."""
        if self.state == "idle":
            return None
        return (self.started, list(self.times), self.times[-1] if self.state == "finished" else 0)

    def record_real(self):
        """(temps réels cumulés, total réel) du même run."""
        return (list(self.real_times), self.real_times[-1] if self.state == "finished" else 0)


class Run:
    """Le run en cours d'une catégorie : chronomètre + enregistrement en base.

    Un run terminé est enregistré tout de suite (annuler le dernier split le retire) ; un run
    abandonné l'est à la remise à zéro.

    `listener(événement, **infos)` suit sa vie (la vidéo du run) : « start » ; « finish » (run_id,
    total, pb : bat-il le record ?) ; « unfinish » (arrivée annulée) ; « abandon » (run_id) ;
    « close » (remise à zéro après l'arrivée)."""

    def __init__(self, con, cid, clock=time.monotonic, now=time.time, listener=None):
        self.con, self.cid = con, cid
        self.listener = listener
        self.clock, self.now = clock, now
        self.saved_id = None
        self.segments = []
        self.timer = None
        self.reload()

    def reload(self):
        """Relit splits et records. Pendant un run, rien ne change sous les pieds du chronomètre."""
        if self.timer is not None and self.timer.state != "idle":
            return False
        self.category = category(self.con, self.cid)
        self.stats = stats(self.con, self.cid)
        self.segments = self.stats["segments"]
        self.timer = Timer(len(self.segments), self.clock, self.now, self.category["timing"])
        return True

    # -- comparaison choisie
    @property
    def comparison(self):
        kind = self.category["comparison"]
        return kind if kind in COMPARISONS else "pb"

    @property
    def compare(self):
        """Temps cumulés de la comparaison choisie, {split: ms}."""
        return self.stats["comparisons"].get(self.comparison, {})

    def available_comparisons(self):
        """Comparaisons qui ont des temps (le PB d'abord), dans l'ordre de `COMPARISONS`."""
        return [k for k in COMPARISONS if self.stats["comparisons"].get(k)]

    def cycle_comparison(self, step=1):
        """Passe à la comparaison suivante (ou précédente) qui a des temps ; l'enregistre dans la catégorie."""
        kinds = self.available_comparisons()
        if len(kinds) < 2:
            return self.comparison
        cur = kinds.index(self.comparison) if self.comparison in kinds else -1
        kind = kinds[(cur + step) % len(kinds)]
        set_category(self.con, self.cid, comparison=kind)
        self.category = category(self.con, self.cid)
        return kind

    def split(self):
        """Démarre si prêt, sinon franchit le split en cours."""
        if not self.segments:
            return False
        if self.timer.state == "idle":
            self.timer.start()
            self._emit("start")
            return True
        if not self.timer.split():
            return False
        if self.timer.state == "finished":
            started, times, total = self.timer.record()
            real, real_total = self.timer.record_real()
            self.saved_id = save_run(self.con, self.cid, started, times, total, [s["id"] for s in self.segments],
                                     real, real_total)
            pb = self.stats["pb"]
            self._emit("finish", run_id=self.saved_id, total=total, pb=pb is None or total < pb)
        return True

    def _emit(self, event, **info):
        if self.listener is not None:
            self.listener(event, **info)

    def undo(self):
        was_finished = self.timer.state == "finished"
        if not self.timer.undo():
            return False
        if was_finished:
            if self.saved_id is not None:
                delete_run(self.con, self.saved_id)
                self.saved_id = None
            self._emit("unfinish")
        return True

    def skip(self):
        return self.timer.skip()

    def pause(self):
        return self.timer.toggle_pause()

    def reset(self):
        """Remet à zéro ; un run en cours est enregistré comme tentative abandonnée."""
        rec = self.timer.record()
        if rec is not None and self.timer.state == "running":
            rid = save_run(self.con, self.cid, rec[0], rec[1], 0, [s["id"] for s in self.segments],
                           self.timer.record_real()[0])
            self._emit("abandon", run_id=rid)
        elif rec is not None:
            self._emit("close")
        self.saved_id = None
        self.timer.clear()
        self.reload()
        return True

    # -- comparaison avec le PB
    def delta(self, i):
        """Écart (ms) à la comparaison choisie (le PB par défaut) au split franchi `i`, ou None."""
        t = self.timer.times[i] if i < len(self.timer.times) else None
        ref = self.compare.get(self.segments[i]["id"])
        return None if t is None or ref is None else t - ref

    def group_delta(self, g):
        """Écart au bout du groupe `g` (voir `groups`), ou None tant que son dernier split n'est pas franchi."""
        return self.delta(g["last"])

    def predicted(self):
        """Temps final prévu : le temps du dernier split pris plus, pour le reste, ce que la comparaison
        met entre ce split et l'arrivée. None sans comparaison ou sans split pris."""
        times, segs = self.timer.times, self.segments
        if not times or self.timer.state == "idle" or not segs:
            return None
        if self.timer.state == "finished":
            return times[-1]
        ref, last = self.compare, segs[-1]["id"]
        i = max((k for k, t in enumerate(times) if t is not None and segs[k]["id"] in ref), default=None)
        if i is None or last not in ref:
            return None
        return times[i] + ref[last] - ref[segs[i]["id"]]

    def is_gold(self, i):
        """Le segment `i` qui vient d'être couru bat-il le record de ce segment (au début du run) ?"""
        times = self.timer.times
        if i >= len(times) or times[i] is None or (i and times[i - 1] is None):
            return False
        best = self.segments[i]["best"]
        return best is not None and times[i] - (times[i - 1] if i else 0) < best

    def best_possible(self):
        """Meilleur temps encore atteignable : dernier split pris + records des segments restants."""
        times = self.timer.times
        if self.timer.state == "idle" or not times:
            return self.stats["sum_of_best"]
        if times[-1] is None:
            return None
        rest = [s["best"] for s in self.segments[len(times):]]
        return None if None in rest else times[-1] + sum(rest)


# ---------- auto-splitter ----------
class LogTail:
    """Lignes ajoutées à un fichier depuis la dernière lecture. On part de sa fin : les événements
    d'une partie précédente ne comptent pas. Un fichier recréé ou tronqué est relu depuis le début."""
    MAX_READ = 1 << 20

    def __init__(self, path):
        self.path = os.path.expanduser(path)
        self._rest = b""
        try:
            st = os.stat(self.path)
            self._pos, self._inode = st.st_size, st.st_ino
        except OSError:
            self._pos, self._inode = 0, None        # pas encore écrit : tout ce qui viendra est nouveau

    def read(self):
        try:
            st = os.stat(self.path)
            if st.st_ino != self._inode or st.st_size < self._pos:
                self._pos, self._inode, self._rest = 0, st.st_ino, b""
            if st.st_size == self._pos:
                return []
            with open(self.path, "rb") as f:
                f.seek(self._pos)
                chunk = f.read(self.MAX_READ)
        except OSError:
            return []
        self._pos += len(chunk)
        *lines, self._rest = (self._rest + chunk).split(b"\n")
        self._rest = self._rest[-self.MAX_READ:]
        return [ln.decode("utf-8", "replace").rstrip("\r") for ln in lines]


def compile_pattern(text):
    """Motif compilé ; None s'il est vide ou invalide."""
    if not text:
        return None
    try:
        return re.compile(text)
    except re.error:
        return None


def parse_clock(text):
    """Durée en ms d'un texte de log : « 83.5 » (secondes), « 1:23.5 », « 1:02:03 ». None si illisible."""
    t = str(text).strip().replace(",", ".")
    try:
        if ":" in t:
            sec = 0.0
            for part in t.split(":"):
                sec = sec * 60 + float(part)
        else:
            sec = float(t)
    except ValueError:
        return None
    return int(round(sec * 1000)) if sec >= 0 else None


def igt_from_match(m):
    """Temps de jeu (ms) lu par le motif `igt_regex` : groupe nommé `ms` (millisecondes), `s` (secondes), sinon
    le premier groupe, en secondes (« 83.5 » ou « 1:23.5 »)."""
    gd = m.groupdict()
    if gd.get("ms") is not None:
        try:
            return int(round(float(gd["ms"])))
        except ValueError:
            return None
    raw = gd.get("s") if gd.get("s") is not None else (m.group(1) if m.re.groups else None)
    return None if raw is None else parse_clock(raw)


class AutoSplitter:
    """Applique les lignes du log du mod à un `Run`."""

    def __init__(self, run):
        self.run = run
        cat = run.category
        self.tail = LogTail(cat["log_path"]) if cat["log_path"] else None
        self.patterns = {k: compile_pattern(cat[k]) for k in AUTO_FIELDS if k != "log_path"}
        self._segment_res = {}

    def _match(self, key, line):
        p = self.patterns[key]
        return p is not None and p.search(line) is not None

    def feed(self, line):
        """Au plus une action par ligne ; renvoie True si le run a changé."""
        run, timer = self.run, self.run.timer
        if timer.state != "idle" and self._match("reset_regex", line):
            run.reset()
            if self._match("start_regex", line):    # même ligne pour recommencer (« NEW GAME »)
                run.split()
            return True
        if run.timer.state == "idle":
            return self._match("start_regex", line) and run.split()
        if timer.state != "running":
            return False
        igt = self.patterns.get("igt_regex")
        if igt is not None:
            m = igt.search(line)
            if m:
                timer.set_igt(igt_from_match(m))
        if self._match("pause_regex", line):
            return timer.hold("load", True)
        if self._match("resume_regex", line):
            return timer.hold("load", False)
        if timer.index < len(run.segments):
            text = run.segments[timer.index]["regex"]
            if text not in self._segment_res:
                self._segment_res[text] = compile_pattern(text)
            p = self._segment_res[text]
            if p is not None and p.search(line):
                return run.split()
        return False

    def poll(self):
        """Lit les nouvelles lignes ; True si le run a changé."""
        if self.tail is None:
            return False
        changed = False
        for line in self.tail.read():
            changed = self.feed(line) or changed
        return changed


# ---------- mode entraînement ----------
def save_practice(con, sid, ms, started=None):
    seg = con.execute("SELECT category_id, game_id FROM speedrun_segments WHERE id=?", (sid,)).fetchone()
    if seg is None:
        return None
    rid = con.execute("INSERT INTO speedrun_practice (segment_id, category_id, game_id, started, ms) VALUES (?,?,?,?,?)",
                      (sid, seg["category_id"], seg["game_id"], int(started or time.time()), int(ms))).lastrowid
    con.commit()
    live.notify(con, "speedrun")
    return rid


def practice_stats(con, cid):
    """{split: {attempts, best, average, last}} des essais d'entraînement de la catégorie."""
    out = {}
    for r in con.execute("SELECT segment_id, COUNT(*) AS n, MIN(ms) AS best, AVG(ms) AS avg FROM speedrun_practice "
                         "WHERE category_id=? GROUP BY segment_id", (cid,)):
        last = con.execute("SELECT ms FROM speedrun_practice WHERE segment_id=? ORDER BY started DESC, id DESC "
                           "LIMIT 1", (r["segment_id"],)).fetchone()[0]
        out[r["segment_id"]] = {"attempts": r["n"], "best": r["best"], "average": int(r["avg"]), "last": last}
    return out


def clear_practice(con, sid):
    con.execute("DELETE FROM speedrun_practice WHERE segment_id=?", (sid,))
    con.commit()
    live.notify(con, "speedrun")


class Practice:
    """Entraînement sur UN split : le chronomètre part quand le split précédent est franchi (ou au départ du
    run pour le premier), s'arrête à ce split, enregistre le temps et se remet en attente, en boucle.
    Il n'écrit aucun run : seulement `speedrun_practice`."""

    def __init__(self, con, cid, index=0, clock=time.monotonic, now=time.time):
        self.con, self.cid, self.clock, self.now = con, cid, clock, now
        self.category = category(con, cid)
        self.segments = segments(con, cid)
        self.index = 0
        self.last = None            # dernier temps enregistré (ms)
        self.timer = None
        self.select(index)

    @property
    def segment(self):
        return self.segments[self.index] if self.segments else None

    def select(self, index):
        """Choisit le split à travailler ; l'essai en cours est abandonné."""
        self.index = min(max(0, index), max(0, len(self.segments) - 1))
        mode = "real" if self.category["timing"] == "real" else "loadless"
        self.timer = Timer(1, self.clock, self.now, mode)
        self.last = None

    def start(self):
        return self.segment is not None and self.timer.start()

    def finish(self):
        """Termine l'essai : renvoie son temps (ms), enregistré, et se remet en attente."""
        if self.segment is None or not self.timer.split():
            return None
        ms = self.timer.times[0]
        save_practice(self.con, self.segment["id"], ms, self.timer.started)
        self.last = ms
        self.timer.clear()
        return ms

    def abort(self):
        self.timer.clear()

    def stats(self):
        return practice_stats(self.con, self.cid).get(self.segment["id"]) if self.segment else None


class PracticeSplitter:
    """Conduit un `Practice` avec les lignes du log, comme `AutoSplitter` le fait d'un `Run`. L'essai part sur la
    ligne qui franchit le split précédent (« start » pour le premier) et finit sur celle du split travaillé."""

    def __init__(self, practice):
        self.p = practice
        cat = practice.category
        self.tail = LogTail(cat["log_path"]) if cat["log_path"] else None
        self.patterns = {k: compile_pattern(cat[k]) for k in AUTO_FIELDS if k != "log_path"}

    def _match(self, text, line):
        p = compile_pattern(text) if isinstance(text, str) else text
        return p is not None and p.search(line) is not None

    def feed(self, line):
        """Renvoie « start », « finish » (temps dans `practice.last`), « abort », ou None."""
        p, t = self.p, self.p.timer
        seg = p.segment
        if seg is None:
            return None
        if t.state == "running" and self._match(self.patterns["reset_regex"], line):
            p.abort()
            if self._match(self.patterns["start_regex"], line) and p.index == 0:
                p.start()
                return "start"
            return "abort"
        if t.state == "idle":
            trigger = self.patterns["start_regex"] if p.index == 0 else p.segments[p.index - 1]["regex"]
            if self._match(trigger, line):
                return "start" if p.start() else None
            return None
        if self._match(self.patterns["pause_regex"], line):
            t.hold("load", True)
            return None
        if self._match(self.patterns["resume_regex"], line):
            t.hold("load", False)
            return None
        if self._match(seg["regex"], line):
            return "finish" if p.finish() is not None else None
        return None

    def poll(self):
        out = []
        if self.tail is not None:
            for line in self.tail.read():
                ev = self.feed(line)
                if ev:
                    out.append(ev)
        return out


# ---------- analyse ----------
def time_loss(con, cid, st=None):
    """Où le temps se perd : pour chaque split, l'écart moyenne − meilleur segment (`loss`), l'écart du PB au
    meilleur segment (`pb_loss`) et les abandons (`resets` : tentatives arrêtées DANS ce segment ; `reset_pct`
    : part des tentatives). Trié par perte moyenne décroissante, les splits sans donnée à la fin."""
    st = st or stats(con, cid)
    segs = st["segments"]
    rank = {s["id"]: i for i, s in enumerate(segs)}
    reached = {}
    for r in con.execute("SELECT r.id AS rid, s.segment_id AS sid FROM speedrun_runs r "
                         "LEFT JOIN speedrun_splits s ON s.run_id=r.id WHERE r.category_id=? AND r.total_ms=0",
                         (cid,)):
        reached[r["rid"]] = max(reached.get(r["rid"], -1), rank.get(r["sid"], -1))
    died = {}
    for last in reached.values():
        if last + 1 < len(segs):
            died[last + 1] = died.get(last + 1, 0) + 1
    attempts = max(1, st["attempts"])
    out = []
    for i, s in enumerate(segs):
        loss = None if s["best"] is None or s["average"] is None else s["average"] - s["best"]
        pb_loss = None if s["best"] is None or s["pb_segment"] is None else s["pb_segment"] - s["best"]
        out.append({"id": s["id"], "name": s["name"], "best": s["best"], "average": s["average"],
                    "loss": loss, "pb_loss": pb_loss, "resets": died.get(i, 0),
                    "reset_pct": round(100 * died.get(i, 0) / attempts)})
    out.sort(key=lambda r: (r["loss"] is None, -(r["loss"] or 0)))
    return out


def pace(con, cid, run_id=None, against="pb", st=None):
    """Écart d'un run à une comparaison, split par split : [{id, name, time, ref, delta, segment_delta}].
    `delta` : écart cumulé (ms, négatif = en avance) ; `segment_delta` : ce qui a été gagné ou perdu DANS ce
    segment. Sans `run_id`, le dernier run terminé (sinon le dernier run)."""
    st = st or stats(con, cid)
    if run_id is None:
        found = runs(con, cid, finished=True, limit=1) or runs(con, cid, limit=1)
        if not found:
            return []
        run_id = found[0]["id"]
    got = {r["segment_id"]: r["time_ms"] for r in con.execute(
        "SELECT segment_id, time_ms FROM speedrun_splits WHERE run_id=?", (run_id,))}
    ref = st["comparisons"].get(against, {})
    out, prev_t, prev_r = [], 0, 0
    for s in st["segments"]:
        t, r = got.get(s["id"]), ref.get(s["id"])
        delta = None if t is None or r is None else t - r
        seg = None if None in (t, r, prev_t, prev_r) else (t - prev_t) - (r - prev_r)
        out.append({"id": s["id"], "name": s["name"], "time": t, "ref": r, "delta": delta, "segment_delta": seg})
        prev_t, prev_r = t, r
    return out


def _bucket(ts, period):
    d = datetime.date.fromtimestamp(ts)
    if period == "month":
        d = d.replace(day=1)
    elif period == "week":
        d = d - datetime.timedelta(days=d.weekday())
    return d


def trend(con, cid, period="week"):
    """Progression par jour, semaine (par défaut) ou mois : [{start (date), attempts, finished, best, average,
    pb (record cumulé à la fin de la période)}], plus la pente. Renvoie {"periods", "slope", "gain"} :
    `slope` en ms par période (négatif = on s'améliore, None si moins de deux périodes avec un run
    terminé), `gain` : premier meilleur temps − dernier (ms, positif = on a progressé)."""
    if period not in ("day", "week", "month"):
        raise ValueError(period)
    buckets = {}
    for r in con.execute("SELECT started, total_ms FROM speedrun_runs WHERE category_id=? ORDER BY started, id", (cid,)):
        b = buckets.setdefault(_bucket(r["started"], period), {"attempts": 0, "times": []})
        b["attempts"] += 1
        if r["total_ms"] > 0:
            b["times"].append(r["total_ms"])
    periods, pb = [], None
    for start in sorted(buckets):
        b = buckets[start]
        best = min(b["times"]) if b["times"] else None
        if best is not None:
            pb = best if pb is None else min(pb, best)
        periods.append({"start": start, "attempts": b["attempts"], "finished": len(b["times"]), "best": best,
                        "average": int(sum(b["times"]) / len(b["times"])) if b["times"] else None, "pb": pb})
    pts = [(i, p["best"]) for i, p in enumerate(periods) if p["best"] is not None]
    slope = gain = None
    if len(pts) >= 2:
        mx, my = sum(i for i, _ in pts) / len(pts), sum(v for _, v in pts) / len(pts)
        den = sum((i - mx) ** 2 for i, _ in pts)
        slope = int(sum((i - mx) * (v - my) for i, v in pts) / den) if den else None
        gain = pts[0][1] - pts[-1][1]
    return {"periods": periods, "slope": slope, "gain": gain}


# ---------- fichiers d'auto-splitter (partageables) ----------
def read_yaml(path):
    """Contenu d'un fichier YAML ; ValueError s'il n'est pas lisible comme tel."""
    import yaml
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ValueError(f"YAML: {e}") from e
    except UnicodeDecodeError as e:
        raise ValueError(str(e)) from e


def read_preset(path):
    """Fichier YAML d'un auto-splitter : {name, log_paths, start, reset, pause, resume, splits: [{name, match}]}.
    Les `log_paths` peuvent aussi être dans le bloc `game:` (fichiers du dépôt communautaire).
    Lève ValueError s'il est inutilisable."""
    data = read_yaml(path)
    if not isinstance(data, dict) or not isinstance(data.get("splits"), list) or not data["splits"]:
        raise ValueError(tr("the file must contain a “splits” list"))
    splits, grp = [], []
    for s in data["splits"]:
        if not isinstance(s, dict) or not s.get("name"):
            raise ValueError(tr("every split needs a name"))
        splits.append((str(s["name"]), str(s.get("match") or "")))
        grp.append(str(s.get("group") or "").strip())
    auto = {k: str(data.get(y) or "") for k, y in _PRESET_KEYS.items()}
    for pattern in [*auto.values(), *(m for _n, m in splits)]:
        if pattern and compile_pattern(pattern) is None:
            raise ValueError(tr("invalid pattern: {pattern}", pattern=pattern))
    game = data.get("game") if isinstance(data.get("game"), dict) else {}
    paths = data.get("log_paths") or game.get("log_paths")
    timing = str(data.get("timing") or "loadless")
    if timing not in TIMINGS:
        raise ValueError(tr("“timing” must be one of: {list}", list=", ".join(TIMINGS)))
    return {"name": str(data.get("name") or "Any%"), "splits": splits, "groups": grp, "auto": auto, "timing": timing,
            "log_paths": [str(p) for p in paths] if isinstance(paths, list) else []}


def import_preset(con, gid, path):
    """Crée une catégorie à partir d'un fichier d'auto-splitter ; le log est cherché comme pour les
    succès ({game}, {prefix}, ~, *). Renvoie l'id de la catégorie."""
    from . import community
    preset = read_preset(path)
    g = con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
    log = ""
    for cand in preset["log_paths"]:
        hits = [p for _kind, paths in community._expand(cand, g) for p in paths]
        found = next((p for p in hits if p.is_file()), None)
        if found:
            log = str(found)
            break
        if not log and hits:
            log = str(hits[0])                      # pas encore écrit : chemin attendu
    taken = {c["name"] for c in categories(con, gid)}
    name, n = preset["name"], 2
    while name in taken:                            # importé deux fois : on ne confond pas les deux
        name, n = f"{preset['name']} ({n})", n + 1
    cid = add_category(con, gid, name)
    set_auto(con, cid, log_path=log, **preset["auto"])
    if preset["timing"] != "loadless":
        set_category(con, cid, timing=preset["timing"])
    for (name, regex), group in zip(preset["splits"], preset["groups"]):
        add_segment(con, cid, name, regex, group)
    return cid


def preset_yaml(con, cid):
    """Texte YAML (auto-splitter partageable) d'une catégorie : ce que `read_preset` relit."""
    import yaml
    cat = category(con, cid)
    data = {"name": cat["name"]}
    for key, yname in _PRESET_KEYS.items():
        if cat[key]:
            data[yname] = cat[key]
    if cat["timing"] != "loadless":
        data["timing"] = cat["timing"]
    data["splits"] = []
    for s in segments(con, cid):
        item = {"name": s["name"]}
        if s["regex"]:
            item["match"] = s["regex"]
        if s["grp"]:
            item["group"] = s["grp"]
        data["splits"].append(item)
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _match_segments(existing, preset):
    """Associe chaque split du preset à un split existant de même nom (dans l'ordre) : [(split ou None, nom, motif, groupe)]."""
    free = list(existing)
    out = []
    for (name, regex), group in zip(preset["splits"], preset["groups"]):
        hit = next((s for s in free if s["name"] == name), None)
        if hit is not None:
            free.remove(hit)
        out.append((hit, name, regex, group))
    return out, free


def preset_changes(con, cid, preset):
    """Ce qu'`apply_preset` ferait : {"added": [noms], "removed": [noms], "lost_times": [noms]} — `lost_times` :
    splits supprimés qui ont des temps enregistrés (à confirmer avant d'appliquer)."""
    pairs, gone = _match_segments(segments(con, cid), preset)
    lost = [s["name"] for s in gone if con.execute("SELECT 1 FROM speedrun_splits WHERE segment_id=?",
                                                   (s["id"],)).fetchone()]
    return {"added": [n for hit, n, _r, _g in pairs if hit is None], "removed": [s["name"] for s in gone],
            "lost_times": lost}


def apply_preset(con, cid, preset):
    """Remplace nom, motifs, chronométrage et splits d'une catégorie par ceux d'un preset (`read_preset`) ; le
    fichier de log suivi est conservé. Un split de même nom garde ses temps ; les splits absents du preset sont
    supprimés avec les leurs. Renvoie `preset_changes` (avant application)."""
    changes = preset_changes(con, cid, preset)
    if preset["name"] and preset["name"] != category(con, cid)["name"]:
        rename_category(con, cid, preset["name"])
    set_auto(con, cid, **preset["auto"])
    set_category(con, cid, timing=preset["timing"])
    pairs, gone = _match_segments(segments(con, cid), preset)
    for s in gone:
        delete_segment(con, s["id"])
    order = []
    for hit, name, regex, group in pairs:
        if hit is None:
            order.append(add_segment(con, cid, name, regex, group))
        else:
            update_segment(con, hit["id"], name=name, regex=regex, group=group)
            order.append(hit["id"])
    con.executemany("UPDATE speedrun_segments SET position=? WHERE id=?", [(n, sid) for n, sid in enumerate(order)])
    con.commit()
    live.notify(con, "speedrun")
    return changes


# ---------- test à sec sur un log enregistré ----------
def simulate(preset, lines):
    """Rejoue `lines` (un log déjà écrit) sur un auto-splitter lu par `read_preset`, sans rien enregistrer ni
    chronométrer. Renvoie [{line (rang, dès 1), kind, name, text}] : `kind` vaut « start », « split »,
    « reset », « pause », « resume » ; `name` : le split franchi. Suit la logique d'`AutoSplitter.feed`.
    Les lignes qui n'ont rien déclenché ne sont pas listées."""
    pats = {k: compile_pattern(v) for k, v in preset["auto"].items()}
    splits = [(n, compile_pattern(m)) for n, m in preset["splits"]]

    def hit(key, line):
        p = pats.get(key)
        return p is not None and p.search(line) is not None

    events, state, index = [], "idle", 0

    def add(n, kind, name, line):
        events.append({"line": n, "kind": kind, "name": name, "text": line.strip()[:200]})

    for n, line in enumerate(lines, 1):
        if state != "idle" and hit("reset_regex", line):
            add(n, "reset", "", line)
            state, index = "idle", 0
            if hit("start_regex", line):
                state = "running"
                add(n, "start", "", line)
            continue
        if state == "idle":
            if hit("start_regex", line):
                state = "running"
                add(n, "start", "", line)
            continue
        if state != "running":
            continue
        if hit("pause_regex", line):
            add(n, "pause", "", line)
        elif hit("resume_regex", line):
            add(n, "resume", "", line)
        elif index < len(splits) and splits[index][1] is not None and splits[index][1].search(line):
            add(n, "split", splits[index][0], line)
            index += 1
            if index >= len(splits):
                state = "finished"
    return {"events": events, "state": state, "reached": index, "total": len(splits),
            "never": [n for n, m in splits[index:] if m is not None]}
