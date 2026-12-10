#!/usr/bin/env python3
"""speedrun.py — speedruns : catégories, splits, chronomètre, statistiques et auto-splitter.

Une CATÉGORIE (« Any% », « 100% »…) appartient à un jeu et porte une liste ordonnée de splits.
Chaque tentative est un RUN ; chaque split franchi garde son temps cumulé et la durée de son
segment. Les temps sont en millisecondes.

L'AUTO-SPLITTER suit le fichier de log qu'écrit un mod du jeu (le même principe que les succès) :
une expression régulière par split, plus départ, remise à zéro, pause et reprise (chargements).

Aucune dépendance à GTK : la page de l'application et le widget de l'overlay s'en servent."""
import os
import re
import time

from i18n import tr

from . import live
from .db import get_setting, set_setting

# colonnes réglables d'une catégorie : fichier suivi et motifs de l'auto-splitter
AUTO_FIELDS = ("log_path", "start_regex", "reset_regex", "pause_regex", "resume_regex")
_PRESET_KEYS = {"start_regex": "start", "reset_regex": "reset", "pause_regex": "pause", "resume_regex": "resume"}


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
                       ("speedrun_categories", "id")):
        con.execute(f"DELETE FROM {table} WHERE {col}=?", (cid,))
    con.commit()
    live.notify(con, "speedrun")


def games_with_runs(con):
    """Ids des jeux qui ont au moins une catégorie."""
    return {r[0] for r in con.execute("SELECT DISTINCT game_id FROM speedrun_categories")}


# ---------- splits ----------
def segments(con, cid):
    return con.execute("SELECT * FROM speedrun_segments WHERE category_id=? ORDER BY position, id", (cid,)).fetchall()


def add_segment(con, cid, name="", regex=""):
    cat = category(con, cid)
    pos = con.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM speedrun_segments WHERE category_id=?",
                      (cid,)).fetchone()[0]
    sid = con.execute("INSERT INTO speedrun_segments (category_id, game_id, position, name, regex) VALUES (?,?,?,?,?)",
                      (cid, cat["game_id"], pos, name or tr("Split {n}", n=pos + 1), regex)).lastrowid
    con.commit()
    live.notify(con, "speedrun")
    return sid


def update_segment(con, sid, name=None, regex=None):
    for col, value in (("name", name), ("regex", regex)):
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
    con.execute("DELETE FROM speedrun_segments WHERE id=?", (sid,))
    con.commit()
    live.notify(con, "speedrun")


# ---------- runs et statistiques ----------
def save_run(con, cid, started, times, total_ms=0, segment_ids=None):
    """Enregistre un run. `times` : temps cumulé (ms) à chaque split franchi, None pour un split passé ;
    plus court que la liste des splits si le run est abandonné. `total_ms` > 0 : run terminé.
    `segment_ids` : les splits courus (sinon ceux de la catégorie maintenant). Renvoie l'id du run, ou
    None si la catégorie n'existe plus."""
    cat = category(con, cid)
    if cat is None:
        return None
    ids = segment_ids if segment_ids is not None else [s["id"] for s in segments(con, cid)]
    rid = con.execute("INSERT INTO speedrun_runs (category_id, game_id, started, total_ms) VALUES (?,?,?,?)",
                      (cid, cat["game_id"], int(started), int(total_ms))).lastrowid
    prev_id, prev_time = 0, 0
    for sid, t in zip(ids, times):
        if t is not None:
            # durée du segment inconnue si le split précédent a été passé. `prev_segment_id` : un record de
            # segment ne vaut que tant que le split garde le même prédécesseur.
            dur = None if prev_time is None else t - prev_time
            con.execute("INSERT INTO speedrun_splits (run_id, segment_id, prev_segment_id, game_id, time_ms, "
                        "segment_ms) VALUES (?,?,?,?,?,?)", (rid, sid, prev_id, cat["game_id"], t, dur))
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
        out.append({"id": s["id"], "name": s["name"], "regex": s["regex"], "best": r["best"],
                    "average": None if r["average"] is None else int(r["average"]),
                    "pb_segment": None if pb is None or prev_pb is None else pb - prev_pb})
        prev_id, prev_pb = s["id"], pb
    bests = [s["best"] for s in out]
    return {"attempts": attempts, "finished": len(done), "total_ms": played,
            "pb": best_run["total_ms"] if best_run else None, "pb_id": best_run["id"] if best_run else None,
            "pb_times": pb_times, "segments": out,
            "sum_of_best": sum(bests) if bests and None not in bests else None,
            "history": [(r["started"], r["total_ms"]) for r in done]}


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
    temps ne reprend que lorsque les deux sont levées. L'appelant enregistre le run (voir `record`)."""

    def __init__(self, count, clock=time.monotonic, now=time.time):
        self.count, self.clock, self.now = max(1, count), clock, now
        self.clear()

    def clear(self):
        self.state = "idle"
        self.times = []               # temps cumulé de chaque split franchi (None = passé)
        self.started = 0              # epoch du départ
        self._acc, self._t0 = 0.0, 0.0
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

    def elapsed(self):
        """Temps du run en ms."""
        if self.state == "finished":
            return self.times[-1]
        live = self.clock() - self._t0 if self.state == "running" and not self._holds else 0.0
        return int(round((self._acc + live) * 1000))

    def start(self):
        if self.state != "idle":
            return False
        self.state, self.started, self._t0 = "running", int(self.now()), self.clock()
        return True

    def split(self):
        if self.state != "running" or self._holds - {"load"}:
            return False
        t = self.elapsed()
        self.times.append(t)
        if len(self.times) >= self.count:
            self.state = "finished"
        return True

    def skip(self):
        """Passe le split en cours sans temps (jamais le dernier : il termine le run)."""
        if self.state != "running" or self.index >= self.count - 1:
            return False
        self.times.append(None)
        return True

    def undo(self):
        """Annule le dernier split ; après la fin du run, le chronomètre repart comme s'il n'avait pas été pris."""
        if not self.times:
            return False
        self.times.pop()
        # après l'arrivée : `_acc` et `_t0` n'ont pas bougé, le temps écoulé depuis compte
        self.state = "running"
        return True

    def hold(self, why, on):
        """Pose (`on`) ou lève la pause `why` (« user » ou « load »)."""
        if self.state != "running" or (why in self._holds) == on:
            return False
        was = bool(self._holds)
        if on:
            self._holds.add(why)
        else:
            self._holds.discard(why)
        if bool(self._holds) != was:
            if self._holds:
                self._acc += self.clock() - self._t0
            else:
                self._t0 = self.clock()
        return True

    def toggle_pause(self):
        return self.hold("user", "user" not in self._holds)

    def record(self):
        """(début, temps cumulés, total_ms) à enregistrer, ou None si rien n'a été couru."""
        if self.state == "idle":
            return None
        return (self.started, list(self.times), self.times[-1] if self.state == "finished" else 0)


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
        self.timer = Timer(len(self.segments), self.clock, self.now)
        return True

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
            self.saved_id = save_run(self.con, self.cid, started, times, total, [s["id"] for s in self.segments])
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
            rid = save_run(self.con, self.cid, rec[0], rec[1], 0, [s["id"] for s in self.segments])
            self._emit("abandon", run_id=rid)
        elif rec is not None:
            self._emit("close")
        self.saved_id = None
        self.timer.clear()
        self.reload()
        return True

    # -- comparaison avec le PB
    def delta(self, i):
        """Écart (ms) au PB au split franchi `i`, ou None."""
        t = self.timer.times[i] if i < len(self.timer.times) else None
        pb = self.stats["pb_times"].get(self.segments[i]["id"])
        return None if t is None or pb is None else t - pb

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
    splits = []
    for s in data["splits"]:
        if not isinstance(s, dict) or not s.get("name"):
            raise ValueError(tr("every split needs a name"))
        splits.append((str(s["name"]), str(s.get("match") or "")))
    auto = {k: str(data.get(y) or "") for k, y in _PRESET_KEYS.items()}
    for pattern in [*auto.values(), *(m for _n, m in splits)]:
        if pattern and compile_pattern(pattern) is None:
            raise ValueError(tr("invalid pattern: {pattern}", pattern=pattern))
    game = data.get("game") if isinstance(data.get("game"), dict) else {}
    paths = data.get("log_paths") or game.get("log_paths")
    return {"name": str(data.get("name") or "Any%"), "splits": splits, "auto": auto,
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
    for name, regex in preset["splits"]:
        add_segment(con, cid, name, regex)
    return cid
