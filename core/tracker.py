"""tracker.py — succès définis par l'utilisateur, détectés dans les logs d'un jeu moddé.

Un fichier YAML attaché à un jeu (dans l'application) décrit des succès ; chacun
teste les lignes du fichier de log du jeu : un `match` (regex), un ensemble `any`
(au moins une correspondance) ou `all` (chaque pattern doit apparaître), avec un
compteur `count` (ex. « tue 50 ennemis »). La lecture du log est incrémentale :
la position lue est mémorisée en base (une seule ligne n'est comptée qu'une fois),
et un log tronqué/reparti de zéro est re-scanné depuis le début.
"""
import gzip
import os
import pathlib
import re
import time
import unicodedata
import zlib

import yaml

from i18n import tr

from . import rules
from .db import get_setting, set_setting


_slug = rules.slug  # compat : l'id par défaut d'un succès


def _yaml_fingerprint(path):
    """Identité du fichier de succès : chemin, date et taille.

    La position de lecture en base n'est valable que pour le YAML qui l'a produite.
    Dès qu'il change — un autre fichier, ou le même réécrit — les lignes déjà
    consommées doivent être relues, sinon les nouveaux succès ne les verraient jamais.
    """
    try:
        st = os.stat(path)
    except OSError:
        return f"{path}|absent"   # fichier encore absent : toute apparition compte
    return f"{path}|{st.st_mtime_ns}|{st.st_size}"


def read_tracker_file(path):
    """Contenu brut d'un fichier de succès (dict), après contrôle de sa forme générale."""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except OSError:
        raise
    except yaml.YAMLError as e:
        raise ValueError(f"YAML invalide : {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("achievements"), list):
        raise ValueError("le fichier doit contenir une liste « achievements »")
    return data


def load_tracker(path):
    """Lit et valide un fichier de succès ; renvoie la liste des définitions.

    Chaque définition : id, name, description, icon, hidden, op, patterns, regexes
    (compilées), target (= `count`), plus les champs des règles évoluées (members,
    exclude, reset, requires… voir core/rules.py)."""
    return load_defs(read_tracker_file(path))


def load_defs(data):
    """Définitions validées d'un contenu YAML déjà lu."""
    defs, ids = [], set()
    for i, a in enumerate(data["achievements"]):
        d = rules.compile_def(a, i)
        if d["id"] in ids:
            raise ValueError(f"id dupliqué : {d['id']}")
        ids.add(d["id"])
        defs.append(d)
    rules.check_graph(defs)
    return defs


def load_header(path):
    """Bloc `game:` facultatif d'un fichier de succès ({} s'il manque ou si le fichier est illisible)."""
    try:
        return rules.parse_header(read_tracker_file(path))
    except (OSError, ValueError):
        return {}


def tracker_paths(con, gid):
    """(yaml, log) configurés pour ce jeu, ou None si aucun suivi."""
    yaml_path, log_path = get_setting(con, f"tracker_yaml_{gid}"), get_setting(con, f"tracker_log_{gid}")
    if not yaml_path or not log_path:
        return None
    return (yaml_path, log_path)


def set_tracker(con, gid, yaml_path, log_path):
    """Attache un fichier de succès et un fichier de log à un jeu."""
    set_setting(con, f"tracker_yaml_{gid}", str(yaml_path))
    set_setting(con, f"tracker_log_{gid}", str(log_path))


def clear_tracker(con, gid):
    """Retire la config (l'état des succès déjà acquis est conservé)."""
    set_setting(con, f"tracker_yaml_{gid}", "")
    set_setting(con, f"tracker_log_{gid}", "")


def reset(con, gid):
    """Efface la progression des succès d'un jeu.

    Le log est marqué comme lu jusqu'à sa fin courante : les lignes déjà
    présentes ne sont pas recomptées (on repart « à partir de maintenant »,
    sinon le scan suivant re-débloquerait tout). Renvoie le nombre d'états
    de succès effacés.
    """
    n = con.execute("SELECT COUNT(*) AS n FROM achievements WHERE game_id=?",
                    (gid,)).fetchone()["n"]
    con.execute("DELETE FROM achievements WHERE game_id=?", (gid,))
    cfg = tracker_paths(con, gid)
    if cfg is not None:
        yaml_path, log_path = cfg
        fp = _yaml_fingerprint(yaml_path)
        try:
            with open(log_path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                f.seek(0)
                prefix = f.read(min(4096, size)).decode("latin-1")
        except OSError:
            pass  # log absent : on n'avance pas la position
        else:
            con.execute(
                "INSERT INTO tracker_logs (game_id, log_path, offset, size, prefix, yaml) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(game_id, log_path) DO UPDATE SET offset=excluded.offset, size=excluded.size, "
                "prefix=excluded.prefix, yaml=excluded.yaml",
                (gid, str(log_path), size, size, prefix, fp))
        # la remise à zéro vaut pour le YAML courant, sinon le scan suivant
        # la prendrait pour un changement de définitions et relirait tout
        con.execute("UPDATE tracker_logs SET yaml=? WHERE game_id=? AND log_path=?",
                    (fp, gid, str(log_path)))
    con.commit()
    _notify_live(con)
    return n


def _notify_live(con):
    from . import live          # import tardif : live dépend de db
    live.notify(con, "achievements")


def tracked_games(con):
    """[(id, nom, yaml, log)] des jeux avec un suivi configuré."""
    out = []
    for r in con.execute("SELECT id, name FROM games"):
        p = tracker_paths(con, r["id"])
        if p:
            out.append((r["id"], r["name"], *p))
    return out


def achievement_games(con):
    """[(id, nom, has_tracker, has_ra, has_steam, has_gog)] des jeux ayant un suivi
    YAML, un lien RA ou des succès Steam/GOG en cache.

    Sert à la liste de gauche de la page « Achievements » : un jeu apparaît s'il a un
    fichier de log suivi, et/ou un lien vers un jeu RetroAchievements, et/ou des
    succès Steam déjà téléchargés. Les trois drapeaux servent au filtre de source
    (`filter_sort_game_rows`) — un jeu multi-sources vaut pour CHACUNE des siennes.

    Chaque source peut être coupée dans les réglages ; un jeu qui n'a QUE cette
    source disparaît alors — il n'aurait plus rien à montrer. Ceux suivis par un
    YAML, eux, restent : leurs succès locaux ne dépendent d'aucune synchro."""
    from .ra import ra_linked_games, ra_enabled  # import local : évite un cycle de chargement
    from .steam import steam_enabled
    from .gog import gog_enabled
    info = {}
    for gid, name, _yaml, _log in tracked_games(con):
        info[gid] = [name, True, False, False, False]
    if ra_enabled(con):
        for gid, _ra in ra_linked_games(con):
            row = con.execute("SELECT name FROM games WHERE id=?", (gid,)).fetchone()
            if row is None:
                continue
            entry = info.setdefault(gid, [row["name"], False, False, False, False])
            entry[2] = True
    if steam_enabled(con):
        # Seuls les jeux dont le cache n'est pas vide comptent : un jeu Steam
        # sans succès téléchargés ne se distingue pas d'un jeu sans succès.
        for r in con.execute("SELECT g.id, g.name FROM games g WHERE g.source='steam' "
                             "AND EXISTS (SELECT 1 FROM steam_achievements s "
                             "WHERE s.game_id=g.id)"):
            entry = info.setdefault(r["id"], [r["name"], False, False, False, False])
            entry[3] = True
    if gog_enabled(con):
        for r in con.execute("SELECT g.id, g.name FROM games g WHERE g.source='heroic' "
                             "AND EXISTS (SELECT 1 FROM gog_achievements s "
                             "WHERE s.game_id=g.id)"):
            entry = info.setdefault(r["id"], [r["name"], False, False, False, False])
            entry[4] = True
    return sorted(((gid, v[0], v[1], v[2], v[3], v[4]) for gid, v in info.items()),
                  key=lambda t: t[1].lower())


def remote_achievement_source(con, g):
    """'steam' ou 'gog' si les succès de ce jeu peuvent être téléchargés à la demande, sinon None.

    La synchro globale ignore les jeux ni installés ni joués (Steam) ou ni entamés
    (GOG) pour ne pas remplir la page Succès ; la fiche du jeu permet quand même
    d'aller les chercher pour UN jeu précis. Il faut la source activée et ses
    identifiants renseignés : sinon le bouton mènerait à une erreur certaine."""
    from .steam import steam_enabled, steam_api_key, steam_id64, steam_appid_of
    from .gog import gog_enabled, gog_logged_in, gog_product_id
    if g["source"] == "steam" and steam_appid_of(g) is not None:
        if steam_enabled(con) and steam_api_key(con) and steam_id64(con):
            return "steam"
    elif gog_product_id(g) is not None:
        if gog_enabled(con) and gog_logged_in(con):
            return "gog"
    return None


def fetch_remote_achievements(con, gid):
    """Télécharge et enregistre les succès Steam/GOG d'un jeu ; renvoie leur nombre (0 : aucun)."""
    from .steam import sync_steam_game
    from .gog import sync_gog_game
    g = con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
    src = remote_achievement_source(con, g) if g is not None else None
    if src == "steam":
        return sync_steam_game(con, gid)
    if src == "gog":
        return sync_gog_game(con, gid)
    return 0


# ---------- tri et filtre de la liste des jeux (volet gauche des succès) ----------
# L'ordre de la tuple EST l'ordre du menu (les libellés la suivent, index pour
# index) : « name » (le tri par défaut) ouvre la liste à l'indice 0
ACH_GAME_SORTS = ("name", "completion", "recent")
ACH_GAME_SOURCES = ("all", "ra", "steam", "gog", "custom")


def latest_unlocks(con):
    """{gid: date (epoch) du dernier succès débloqué}, toutes sources activées confondues.
    Un jeu sans aucun succès débloqué est absent."""
    from .ra import ra_enabled  # import local : évite un cycle de chargement
    from .steam import steam_enabled
    from .gog import gog_enabled
    tables = [("achievements", "unlocked_at")]
    tables += [(table, "earned_at") for table, enabled in
               (("ra_achievements", ra_enabled), ("steam_achievements", steam_enabled),
                ("gog_achievements", gog_enabled)) if enabled(con)]
    out = {}
    for table, col in tables:
        for r in con.execute(f"SELECT game_id, MAX({col}) FROM {table} WHERE {col}>0 GROUP BY game_id"):
            out[r[0]] = max(out.get(r[0], 0), r[1])
    return out


def filter_sort_game_rows(rows, comp, sort="name", source="all", latest=None):
    """Liste de gauche des succès : filtre par source, puis tri.

    `rows` : (gid, nom, a_un_suivi, a_un_lien_ra, a_du_steam, a_du_gog) — la sortie d'
    `achievement_games()`. Un jeu multi-sources est retenu pour CHACUNE de ses
    sources ; le filtre « all » garde tout le monde.

    `comp` : {gid: (done, total)} de `completions()` — le tri « completion »
    ordonne par POURCENTAGE (done/total) décroissant, départagé par le nom :
    3/3 (100 %) passe devant 20/100 (20 %), même si ce dernier compte plus de
    réussites. Un jeu sans total (inconnu ou vide) vaut 0 %.

    `latest` : {gid: date} de `latest_unlocks()` — le tri « recent » met en tête le jeu au succès
    le plus récent ; les jeux sans aucun succès débloqué ferment la liste, par nom.

    Modes inconnus : ramenés aux valeurs par défaut (« all » / « name »), comme
    `filter_achievements` le fait pour les succès eux-mêmes."""
    if source not in ACH_GAME_SOURCES:
        source = "all"
    if source != "all":
        idx = {"ra": 3, "steam": 4, "gog": 5, "custom": 2}[source]
        rows = [r for r in rows if r[idx]]
    if sort == "completion":
        # Le TAUX (done/total) décide, jamais la somme brute des réussites :
        # c'est le pourcentage qui dit à quel point un jeu est terminé.
        def _taux(gid):
            d, t = comp.get(gid, (0.0, 0))
            return d / t if t else 0.0
        rows = sorted(rows, key=lambda r: (-_taux(r[0]), r[1].lower()))
    elif sort == "recent":
        rows = sorted(rows, key=lambda r: (-(latest or {}).get(r[0], 0), r[1].lower()))
    else:
        rows = sorted(rows, key=lambda r: r[1].lower())
    return rows


def show_hidden(con):
    """Réglage global « Reveal hidden achievements » : faut-il afficher les succès `hidden`.

    Sémantique de la valeur en base, écritue par la case des réglages :
      - `'1'`  → les succès secrets sont AFFICHÉS même verrouillés ;
      - `'0'`  → ils sont MASQUÉS ;
      - absent → ils sont MASQUÉS (c'est le comportement par défaut).

    ⚠️ Attention : le réglage `show_hidden` (sans préfixe) existe déjà mais
    concerne les JEUX masqués de la bibliothèque — d'où le préfixe `ach_`.

    Ne pas écrire `== "0"` ici : cela inverserait le sens de la case (cocher
    masquerait les succès). Le `'1'` de cette ligne correspond au `'1'` écrit
    par `_on_ach_show_hidden` quand la case est cochée."""
    return get_setting(con, "ach_show_hidden") == "1"


# ---------- complétion (barres de pourcentage) ----------

_DEFS_CACHE = {}   # (chemin, mtime_ns, taille) -> définitions, ou None si le YAML est cassé


def _cached_defs(yaml_path):
    """Définitions du YAML, relues seule si le fichier a changé (mtime).

    Le cache évite de re-parser le YAML à chaque rafraîchissement de la liste : la
    progression elle-même vit en base (table `achievements`), il ne manque que les
    cibles. Un YAML cassé est mémorisé `None` — on n'essaye pas à chaque appel."""
    try:
        st = os.stat(yaml_path)
    except OSError:
        return None
    key = (str(yaml_path), st.st_mtime_ns, st.st_size)
    if key not in _DEFS_CACHE:
        try:
            _DEFS_CACHE[key] = load_tracker(yaml_path)
        except (OSError, ValueError):
            _DEFS_CACHE[key] = None
    return _DEFS_CACHE[key]


def _yaml_done(con, gid, defs):
    """Somme des fractions de progression : débloqué = 1, sinon `count`/`target`.

    `defs` indexe les définitions par id. Seules les lignes EN BASE sont sommées — un
    succès jamais apparu dans le log vaut 0 (mais reste au total, voir `completion`)."""
    done = 0.0
    rows = con.execute("SELECT ach_id, count, unlocked_at FROM achievements WHERE game_id=?",
                       (gid,))
    for r in rows:
        d = defs.get(r["ach_id"])
        if d is None:
            continue  # succès retiré du YAML depuis : plus compté ni au numérateur
        done += 1.0 if r["unlocked_at"] else min(r["count"], d["target"]) / d["target"]
    return done


def completion(con, gid):
    """(done, total) d'un jeu — done est une SOMME DE FRACTIONS (un 3/5 vaut 0,6).

    Trois sources cumulées, même dénominateur que le compteur « 12/30 » de la fiche :
    les définitions du YAML du jeu (progression lue EN BASE, jamais re-scan des logs),
    puis les succès RetroAchievements et Steam si leur source est active dans les
    réglages — binaires, `earned_at` non nul vaut 1. Un succès jamais apparu dans le
    log compte 0 au numérateur mais reste au total. (0, 0) sans source : la barre de
    l'UI est simplement omise, sans division par zéro."""
    done, total = 0.0, 0
    cfg = tracker_paths(con, gid)
    if cfg:
        defs = _cached_defs(cfg[0])
        if defs:
            done += _yaml_done(con, gid, {d["id"]: d for d in defs})
            total += len(defs)
    from .ra import ra_enabled  # import local : évite un cycle de chargement
    from .steam import steam_enabled
    from .gog import gog_enabled
    for table, on in (("ra_achievements", ra_enabled(con)),       # noms figés du module,
                      ("steam_achievements", steam_enabled(con)),  # jamais de saisie utilisateur
                      ("gog_achievements", gog_enabled(con))):
        if not on:
            continue
        r = con.execute(f"SELECT COUNT(*) AS n, COALESCE(SUM(earned_at > 0), 0) AS k "
                        f"FROM {table} WHERE game_id=?", (gid,)).fetchone()
        done += float(r["k"])
        total += r["n"]
    return done, total


def completions(con):
    """{gid: (done, total)} pour TOUS les jeux de la liste Succès, en une passe.

    Chaque table est lue une seule fois (groupée par jeu) : aucune requête par jeu —
    seuls les YAML sont lus jeu par jeu, et via le cache de mtime. Mêmes règles que
    `completion`, et mêmes exclusions que `achievement_games()` (source coupée = non
    comptée)."""
    out = {}
    for gid, _name, yaml_path, _log in tracked_games(con):
        defs = _cached_defs(yaml_path)
        out[gid] = [_yaml_done(con, gid, {d["id"]: d for d in defs}), len(defs)] \
            if defs else [0.0, 0]
    from .ra import ra_enabled  # import local : évite un cycle de chargement
    from .steam import steam_enabled
    from .gog import gog_enabled
    for table, on in (("ra_achievements", ra_enabled(con)),
                      ("steam_achievements", steam_enabled(con)),
                      ("gog_achievements", gog_enabled(con))):
        if not on:
            continue
        rows = con.execute(f"SELECT game_id, COUNT(*) AS n, COALESCE(SUM(earned_at > 0), 0) AS k "
                           f"FROM {table} GROUP BY game_id")
        for r in rows:
            acc = out.setdefault(r["game_id"], [0.0, 0])
            acc[0] += float(r["k"])
            acc[1] += r["n"]
    return {gid: (d, t) for gid, (d, t) in out.items()}


def watch_paths(con, gid):
    """Chemins dont l'écriture signale « ce jeu est en train d'être joué ».

    Trois sources, cumulées — que l'une ou l'autre bouge suffit :
      - suivi YAML → son log ;
      - jeu importé par RetroArch (sucés RetroAchievements) → le fichier de
        runtime `.lrtl` que RetroArch met à jour en jouant ;
      - jeu Steam → son `appmanifest_<appid>.acf`, où Steam écrit `LastPlayed` ;
      - jeu GOG (Heroic) → `store/timestamp.json` de Heroic, réécrit au lancement
        et à la fermeture d'un jeu.
    Renvoie [] s'il n'y a rien à surveiller pour ce jeu."""
    from .importers import runtime_path_for  # import local : évite un cycle
    from .steam import appmanifest_path
    out = []
    p = tracker_paths(con, gid)
    if p:
        out.append(p[1])
    g = con.execute("SELECT source, ext_id FROM games WHERE id=?", (gid,)).fetchone()
    if g is None:
        return out
    if g["source"] == "retroarch":
        rt = runtime_path_for(g["ext_id"])
        if rt and rt not in out:
            out.append(rt)
    if g["source"] == "steam" and g["ext_id"].isdigit():
        am = appmanifest_path(g["ext_id"])
        if am and am not in out:
            out.append(am)
    if g["source"] == "heroic" and g["ext_id"].isdigit():
        from .gog import heroic_timestamps
        ts = heroic_timestamps()
        if ts and str(ts) not in map(str, out):
            out.append(ts)
    return out


def log_fingerprint(con, gid):
    """(taille, mtime_ns) des logs du jeu ; (0, 0) s'il n'en a aucun ou s'ils ont disparu.

    Sert à repérer une écriture sans ouvrir le fichier — bien plus cheap qu'un
    scan, et suffisant pour savoir si le jeu tourne encore. Les sources possibles
    (log YAML, runtime RetroArch) sont cumulées : que l'une ou l'autre bouge, le
    jeu est en train d'être joué."""
    paths = watch_paths(con, gid)
    if not paths:
        return (0, 0)
    size, mtime = 0, 0
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue          # fichier disparu : il ne borne pas les autres
        size += st.st_size
        mtime = max(mtime, st.st_mtime_ns)
    return (size, mtime)


class LogWatcher:
    """Détecte les logs en cours d'écriture pour actualiser les succès sans permission.

    On repère l'écriture du fichier de log plutôt qu'un processus : le chemin est
    déjà connu, et ça marche avec n'importe quel jeu.

    Politique, une seule passe par sonde :
      - le log a changé depuis la sonde précédente → le jeu écrit → « write » ;
      - il ne change plus alors qu'il écrivait encore → fermeture → « closed »
        (une seule fois, pour récupérer les dernières lignes écrites) ;
      - rien ne bouge → aucune notification, aucun travail.

    La première sonde établit la base sans rien renvoyer, sinon tous les jeux
    seraient rescannés au démarrage."""

    def __init__(self):
        self._prev = {}
        self._writing = set()

    def poll(self, con):
        """[(gid, raison)] des jeux à re-scanner : « write » ou « closed ».

        On parcourt la liste des jeux SUIVIS (liste de gauche de la page
        Succès) : y figurent les jeux à log YAML — et aussi les jeux reliés à
        RetroAchievements, dont la partie se repère sur le runtime `.lrtl`."""
        out, alive = [], set()
        for gid, _name, _has_tracker, _has_ra, _has_steam, _has_gog in achievement_games(con):
            alive.add(gid)
            fp = log_fingerprint(con, gid)
            prev = self._prev.get(gid)
            self._prev[gid] = fp
            if prev is None:
                continue                       # premier relevé : base établie
            if fp != prev:
                self._writing.add(gid)
                out.append((gid, "write"))
            elif gid in self._writing:         # les écritures viennent de s'arrêter
                self._writing.discard(gid)
                out.append((gid, "closed"))
        # un jeu retiré du suivi ne doit pas garder un état fantôme
        for gid in list(self._prev):
            if gid not in alive:
                del self._prev[gid]
                self._writing.discard(gid)
        return out


def _gunzip(data):
    """Fichier d'état compressé en gzip (ex. badges.dat de Shattered Pixel Dungeon).

    Un fichier en cours de réécriture peut être tronqué : on le lit alors comme vide, le
    scan suivant le relira en entier."""
    try:
        return gzip.decompress(data)
    except (OSError, EOFError, zlib.error):
        return b""


def scan(con, gid, now=None):
    """Scanne les nouvelles lignes du log du jeu et met à jour les succès.

    Renvoie la liste des définitions avec leur état ({..., 'progress', 'done',
    'unlocked_at'}) — les succès verrouillés compris — ou None si aucun suivi
    n'est configuré. Lève ValueError (YAML invalide) / FileNotFoundError (log
    absent).
    """
    cfg = tracker_paths(con, gid)
    if cfg is None:
        return None
    yaml_path, log_path = cfg
    data_yaml = read_tracker_file(yaml_path)
    defs = load_defs(data_yaml)
    snapshot = bool(rules.parse_header(data_yaml).get("snapshot"))
    now = time.time() if now is None else now
    fp = _yaml_fingerprint(yaml_path)

    with open(log_path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        row = con.execute(
            "SELECT offset, size, prefix, yaml FROM tracker_logs WHERE game_id=? AND log_path=?",
            (gid, str(log_path))).fetchone()
        # « lignée » : si le début du fichier a changé, c'est un log réécrit depuis
        # zéro (rotation) → on re-scanne tout ; sinon c'est une simple append.
        check_n = min(4096, row["size"]) if row else 0
        keep = check_n and f.read(check_n).decode("latin-1") == row["prefix"]
        f.seek(0)
        prefix = f.read(min(4096, size)).decode("latin-1")
        # Position produite par un autre YAML : elle ne dit plus rien de ce fichier.
        changed = row is not None and row["yaml"] != fp
        if row is None or not keep or row["offset"] > size or changed or snapshot:
            start = 0  # premier scan, log réécrit, tronqué, YAML différent ou fichier d'état
        else:
            start = row["offset"]
        f.seek(start)
        data = f.read(max(0, size - start))  # jamais au-delà de la taille mémorisée
    before = {r["ach_id"]: (r["count"], r["unlocked_at"], r["state"]) for r in con.execute(
        "SELECT ach_id, count, unlocked_at, state FROM achievements WHERE game_id=?", (gid,))}
    if changed:
        # On recompte tout avec les nouvelles définitions : conserver l'état
        # additionnerait aux compteurs déjà posés.
        con.execute("DELETE FROM achievements WHERE game_id=?", (gid,))
    rows = {r["ach_id"]: r for r in con.execute(
        "SELECT ach_id, count, unlocked_at, seen_patterns, state FROM achievements WHERE game_id=?", (gid,))}
    states = {d["id"]: rules.load_state(d, rows.get(d["id"])) for d in defs}
    if snapshot:
        # Fichier d'état relu en entier : la progression des succès encore
        # verrouillés repart de ce que dit le fichier (sinon chaque relecture
        # additionnerait). Un succès débloqué le reste.
        for d in defs:
            if not states[d["id"]]["unlocked_at"]:
                states[d["id"]] = rules.new_state()
    if start == 0 and data[:2] == b"\x1f\x8b":
        data = _gunzip(data)
    rules.run(defs, states, data.decode("utf-8", "replace").splitlines(), now,
              rules.LineClock.from_header(rules.parse_header(data_yaml)))

    if changed:
        # Nouvelle version du fichier : tout est recompté, mais un succès déjà obtenu garde sa date (sous son id
        # ou l'un de ses `replaces`), sinon il passerait pour tout juste débloqué.
        for d in defs:
            st = states[d["id"]]
            olds = [before[i][1] for i in (d["id"], *d["replaces"]) if i in before and before[i][1]]
            if st["unlocked_at"] and olds:
                st["unlocked_at"] = min(olds)
    for d in defs:
        st = states[d["id"]]
        if (d["id"] in rows or st["count"] or st["unlocked_at"] or st["seen"] or st["step"] or st["value"]
                or st["times"]):
            seen, extra = rules.dump_state(d, st)
            con.execute(
                "INSERT INTO achievements (game_id, ach_id, count, unlocked_at, seen_patterns, state) "
                "VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(game_id, ach_id) DO UPDATE SET count=excluded.count, "
                "unlocked_at=excluded.unlocked_at, seen_patterns=excluded.seen_patterns, state=excluded.state",
                (gid, d["id"], st["count"], st["unlocked_at"], seen, extra))
    con.execute(
        "INSERT INTO tracker_logs (game_id, log_path, offset, size, prefix, yaml) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(game_id, log_path) DO UPDATE SET offset=excluded.offset, size=excluded.size, "
        "prefix=excluded.prefix, yaml=excluded.yaml",
        (gid, str(log_path), size, size, prefix, fp))
    con.commit()
    after = {r["ach_id"]: (r["count"], r["unlocked_at"], r["state"]) for r in con.execute(
        "SELECT ach_id, count, unlocked_at, state FROM achievements WHERE game_id=?", (gid,))}
    if after != before:                  # succès obtenu ou progression : la page en direct suit
        _notify_live(con)

    return _state_list(defs, states)


def _state_list(defs, states):
    out = []
    for d in defs:
        st = states[d["id"]]
        out.append({"id": d["id"], "name": d["name"], "description": d["description"],
                    "icon": d["icon"], "target": d["target"], "progress": st["count"],
                    "hidden": d["hidden"], "op": d["op"],
                    "unlocked_at": st["unlocked_at"], "done": bool(st["unlocked_at"])})
    return out


def saved_state(con, gid):
    """Succès du suivi YAML tels qu'enregistrés EN BASE, sans lire le log.

    Sert quand le log a disparu (jeu désinstallé, dossier du mod supprimé) : la
    progression déjà acquise reste visible. None sans suivi ; ValueError si le
    YAML est cassé, FileNotFoundError s'il a disparu lui aussi."""
    cfg = tracker_paths(con, gid)
    if cfg is None:
        return None
    defs = load_tracker(cfg[0])
    rows = {r["ach_id"]: r for r in con.execute(
        "SELECT ach_id, count, unlocked_at, seen_patterns, state FROM achievements WHERE game_id=?", (gid,))}
    return _state_list(defs, {d["id"]: rules.load_state(d, rows.get(d["id"])) for d in defs})


# ---------- filtre des succès (partagé par les succès YAML et RetroAchievements) ----------
ACHIEVEMENT_FILTERS = ("all", "unlocked", "locked")


def _norm(s):
    """Texte ramené à sa racine (sans accents ni ponctuation) pour la recherche/tri."""
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def is_unlocked(a):
    """Un succès est débloqué selon sa source : `done` (YAML) ou `earned_at` (RetroAchievements)."""
    return bool(a.get("done") or a.get("earned_at"))


def _title(a):
    """Nom d'affichage : `name` pour les succès YAML, `title` pour RetroAchievements."""
    return a.get("name") or a.get("title") or ""


def _description(a):
    return a.get("description") or ""


def is_masked(a, show_hidden=False):
    """Le succès est-il affiché sous un libellé générique (spoiler protégé) ?

    Source unique de vérité du masquage : le rendu de l'UI et la recherche des
    succès doivent donner le même verdict, sinon la barre de recherche sert
    d'oracle — on tape un nom au hasard et l'apparition d'une ligne confirme le
    spoiler. `hidden` n'existe pas chez RetroAchievements (jamais masqués), mais
    existe dans le YAML local ET dans le schéma Steam (drapeau 0/1) : le verdict
    passe par `is_unlocked`, seule fonction qui connaît toutes les sources, pour
    qu'un succès caché se révèle dès qu'il est acquis."""
    return bool(a.get("hidden")) and not is_unlocked(a) and not show_hidden


def filter_achievements(rows, status="all", query="", show_hidden=False):
    """Sous-liste de `rows` selon le statut et la recherche (insensible aux accents).

    La recherche porte sur le titre ET la description **de ce qui s'affiche** :
    un succès masqué n'est retrouvable que par son libellé générique, jamais par
    son vrai nom ni par sa description (sinon la recherche trahirait le
    spoiler). `rows` est retourné tel quel quand aucun filtre n'est appliqué
    (la liste d'origine n'est pas copiée)."""
    if status not in ACHIEVEMENT_FILTERS:
        status = "all"
    if status != "all":
        want = status == "unlocked"
        rows = [a for a in rows if is_unlocked(a) == want]
    q = _norm(query)
    if q:
        generic = _norm(tr("Hidden achievement"))

        def matches(a):
            if is_masked(a, show_hidden):
                return q in generic
            return q in _norm(_title(a)) or q in _norm(_description(a))

        rows = [a for a in rows if matches(a)]
    return rows
