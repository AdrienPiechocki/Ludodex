#!/usr/bin/env python3
"""launch.py — construction et exécution des commandes de lancement, d'installation et
de désinstallation."""
import json, os, pathlib, re, shutil, sqlite3, subprocess, tempfile, threading, time
import urllib.error, urllib.request
from urllib.parse import quote

from i18n import tr
from . import platform
from .db import LUTRIS_DBS, ITCH_DBS, RETRO_DIRS, _ro
from .platform import uri_command, split_command, join_command
from .steam import steam_appid_of, champ_acf
from .stats import span_minutes
from . import overlay


def default_command(g):
    src, ext = g["source"], g["ext_id"]
    if src == "steam":
        return uri_command(f"steam://rungameid/{ext}"), None
    if src == "flatpak":
        return ["flatpak", "run", ext], None
    if src == "lutris":
        kind, gid = ext.split(":", 1)
        uri = f"lutris:rungameid/{gid}"
        return (["lutris", uri] if kind == "native" else ["flatpak", "run", "net.lutris.Lutris", uri]), None
    if src == "retroarch":
        d = json.loads(ext)
        base = ["flatpak", "run", "org.libretro.RetroArch"] if d["f"] else ["retroarch"]
        return base + ["-L", d["core"], d["content"]], None
    if src == "itch":
        return uri_command(f"itch://caves/{ext}/launch"), None
    if src == "heroic":
        return uri_command(heroic_uri(ext)), None
    if ext.startswith("custom:"):
        raise ValueError(tr("missing command"))
    return parse_command(ext)


ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def split_env(argv):
    """Sépare les 'NAME=value' placés en tête (comme un shell) -> (env, argv restant)."""
    env, i = {}, 0
    while i < len(argv) and ENV_ASSIGN.match(argv[i]):
        k, _, v = argv[i].partition("=")
        env[k] = v
        i += 1
    return env, argv[i:]


def heroic_uri(ext):
    """URI de lancement (donc d'installation) d'un jeu chez Heroic.

    Son protocole n'accepte que `ping` et `launch` — mais `launch` d'un jeu NON
    installé ouvre la fenêtre « Is Not Installed, do you wish to Install it? » de
    Heroic et s'occupe du téléchargement. La forme en requête est la seule non
    ambiguë : le nom lu par le chemin (`pathname.split('/')`) ne serait pas décoder,
    lui, tandis que `searchParams.get` l'est — et sans runner, Heroic cherche le jeu
    chez tous les siens (legendary, gog, nile).
    """
    return f"heroic://launch?appName={quote(str(ext), safe='')}"


def parse_command(text):
    """Chemin brut (même avec des espaces) ou commande complète -> (argv, dossier de travail)."""
    text = text.strip()
    path = pathlib.Path(os.path.expanduser(text))
    if text and path.is_file():
        return [str(path)], str(path.parent)
    try:
        argv = [os.path.expanduser(a) for a in split_command(text)]
    except ValueError:
        raise ValueError(tr("unclosed quotes")) from None
    if not argv:
        raise ValueError(tr("empty command"))
    _, prog = split_env(argv)  # le dossier de travail se déduit du programme, pas des variables
    first = pathlib.Path(prog[0]) if prog else pathlib.Path(argv[0])
    return argv, (str(first.parent) if first.is_file() else None)


def launch_command(g):
    """Commande personnalisée du jeu si elle existe, sinon celle de sa source."""
    ov = g["launch_override"] if "launch_override" in g.keys() else ""
    return parse_command(ov) if ov else default_command(g)


def launch_text(g, use_override=True):
    return join_command((launch_command if use_override else default_command)(g)[0])


def check_command(text):
    """None si la commande semble exister, sinon son premier mot (ValueError si elle est mal formée)."""
    argv, _ = parse_command(text)
    _, prog = split_env(argv)
    if not prog:
        raise ValueError(tr("empty command"))
    if platform.in_flatpak():
        # Dans le bac à sable, les binaires hôtes ne sont ni dans le PATH ni (sous /usr)
        # visibles : on interroge l'hôte plutôt que de fausser l'alerte.
        try:
            r = subprocess.run(["flatpak-spawn", "--host", "sh", "-c",
                                'command -v "$1" >/dev/null 2>&1', "sh", prog[0]],
                               capture_output=True, timeout=10)
            return None if r.returncode == 0 else prog[0]
        except (OSError, subprocess.SubprocessError):
            return None
    return None if (os.path.isfile(prog[0]) or shutil.which(prog[0])) else prog[0]


def which_bin(nom):
    """True si le binaire `nom` existe — chez l'utilisateur, y depuis le bac à sable.

    `shutil.which` dans le sandbox ne voit que le runtime (`/app/bin:/usr/bin`) :
    ni lutris, ni retroarch, ni legendary, ni flatpak (même absent du runtime) —
    les boutons « ouvrir le lanceur » et « désinstaller » seraient silencieusement
    faux ou muets. Hôte injoignable : False, le repli d'aujourd'hui (bouton absent)
    plutôt qu'un faux positif."""
    if platform.in_flatpak():
        try:
            r = subprocess.run(["flatpak-spawn", "--host", "sh", "-c",
                                'command -v "$1" >/dev/null 2>&1', "sh", nom],
                               capture_output=True, timeout=10)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return shutil.which(nom) is not None


def set_launch_override(con, gid, text):
    """text vide = retour à la commande par défaut."""
    con.execute("UPDATE games SET launch_override=? WHERE id=?", (text.strip(), gid))
    con.commit()


PROGRESS_MIN_MINUTES = 5  # une session doit durer ce temps-là pour qu'un jeu passe en 'en_cours'
EXIT_GRACE_SEC = 5        # se terminer avant ce délai, ce n'était pas le jeu : un passe-plat
                          # (`xdg-open steam://…`) rend la main en quelques dizaines de ms


def close_open_sessions(con, now=None):
    """Clôt les sessions encore ouvertes (ended=0) et enregistre leur durée.

    C'est ICI que se décide le statut, et non plus au lancement : c'est le seul
    moment où la durée est connue. Une session d'au moins PROGRESS_MIN_MINUTES
    fait passer le jeu en « en cours » — un aperçu de trente secondes, lui, ne
    doit pas le faire sauter de « To play » au premier rang de la bibliothèque.
    Un statut choisi à la main (« Terminé », « Abandonné ») n'est jamais écrasé,
    et un jeu déjà en cours n'est jamais rétrogradé."""
    now = int(time.time()) if now is None else now
    rows = con.execute("SELECT id, game_id, started FROM sessions WHERE ended=0").fetchall()
    for r in rows:
        # Durée = écart des horaires affichés par la frise (jamais (now-start)//60 :
        # tronquer chaque fragment à l'unité inférieure perdait jusqu'à 1 min/session)
        minutes = span_minutes(r["started"], now)
        con.execute("UPDATE sessions SET ended=?, minutes=? WHERE id=?", (now, minutes, r["id"]))
        if now - r["started"] >= PROGRESS_MIN_MINUTES * 60:  # règle de statut au moment près
            con.execute("UPDATE games SET status='en_cours' "
                        "WHERE id=? AND status IN ('backlog','pause')", (r["game_id"],))
    con.commit()
    if rows:
        _notify_live(con)
    return len(rows)


def close_session(con, sid, now=None):
    """Clôt UNE session à sa vraie fin — le jeu s'est terminé (`EXIT_GRACE_SEC`).

    La règle de statut est celle de `close_open_sessions` ; sans effet si la
    session est déjà fermée (l'application a pu la clôturer avant, en se fermant,
    ou un lancement suivant l'a fait)."""
    now = int(time.time()) if now is None else now
    row = con.execute("SELECT game_id, started FROM sessions WHERE id=? AND ended=0", (sid,)).fetchone()
    if not row:
        return False
    minutes = span_minutes(row["started"], now)
    con.execute("UPDATE sessions SET ended=?, minutes=? WHERE id=?", (now, minutes, sid))
    if now - row["started"] >= PROGRESS_MIN_MINUTES * 60:
        con.execute("UPDATE games SET status='en_cours' "
                    "WHERE id=? AND status IN ('backlog','pause')", (row["game_id"],))
    con.commit()
    _notify_live(con)
    return True


def _notify_live(con):
    """Rétrospective « en direct » (core/live.py) : republiée à chaque début ou fin de session."""
    from . import live
    live.notify(con)


def _watch_game(proc, sid, on_exit, debut):
    """Attend la fin du processus de jeu, puis referme sa session — par le rappel
    fourni par l'APPLICATION (le fil principal doit faire ça : un autre fil ne
    touche jamais à sa connexion). Une fin dans la grâce n'était pas le jeu."""
    proc.wait()
    if time.monotonic() - debut >= EXIT_GRACE_SEC:
        on_exit(sid)


URI_ATTENTE_JEU = 90   # s : fenêtre pour voir apparaître le jeu (wine, bwrap et Heroic démarrent lentement)
URI_POLL_SEC = 2       # s : rythme des sondes /proc
URI_SORTIE_CONFIRMES = 3   # sondes vides consécutives = sortie confirmée (un bref trou ne clôture pas)
URI_INCONNUS_MAX = 30  # sondes en échec consécutives (None) = abandon de la surveillance,
                       # sans clôture : ~1 min de scan cassé (~8,5 min si chaque sonde
                       # bloque le plein timeout de 15 s) ne doit pas tenir un fil éveillé


def filtre_motifs(motifs):
    """Les répères retenus : assez longs pour ne jamais deviner (un dossier, un
    exécutable — pas un mot quelconque)."""
    return sorted(m for m in motifs if len(m) >= 5)


def motifs_jeu(g, env=None, home=None):
    """Mots reconnaissant le VRAI processus du jeu dans /proc, lus aux sources
    mêmes du jeu :

    - Heroic : enveloppe gogdl / dict legendary (`install_path`) et manifeste
      (`launch_exe`) ;
    - Steam : `installdir` de l'appmanifest -> dossier `common/…` ;
    - itch : cave -> `install_locations.path` + `install_folder_name`, ou le
      dossier personnalisé ;
    - Lutris : `directory` et `executable` de pga.db (id préfixé du runner).

    Pour un lancement par URI (`xdg-open steam://…`), le processus que `launch`
    tient en main est le passe-plat : c'est le jeu lui-même qu'il faut surveiller,
    sinon la session reste ouverte jusqu'à la fermeture de Ludodex et la frise
    affiche des heures jouées là où il y en a eu une. [] = inconnu : pas de
    devinettes, l'ancien repli s'applique (jamais de clôture inventée)."""
    src, ext = g["source"], str(g["ext_id"])
    motifs = set()
    if src == "steam":
        for racine in platform.steam_roots(home):
            try:
                t = (racine / f"appmanifest_{ext}.acf").read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue  # pas installé dans cette bibliothèque
            dossier = champ_acf(t, "installdir")
            if dossier:
                motifs.add(str(racine / "common" / dossier))
        return filtre_motifs(motifs)
    if src == "itch":
        for path in ITCH_DBS:
            if not path.exists():
                continue
            try:
                base = _ro(path)
                try:
                    row = base.execute(
                        "SELECT COALESCE(NULLIF(c.custom_install_folder, ''), "
                        "l.path || '/' || c.install_folder_name) "
                        "FROM caves c LEFT JOIN install_locations l ON l.id = c.install_location_id "
                        "WHERE c.id = ?", (ext,)).fetchone()
                finally:
                    base.close()
            except sqlite3.Error:
                continue  # schéma différent : repli plutôt que plantage
            if row and row[0]:
                motifs.add(str(row[0]))
        return filtre_motifs(motifs)
    if src == "lutris":
        try:
            kind, gid = ext.split(":", 1)
            gid = int(gid)
        except ValueError:
            return []
        for k, path in LUTRIS_DBS:
            if k != kind or not path.exists():
                continue
            try:
                base = _ro(path)
                try:
                    row = base.execute("SELECT directory, executable FROM games WHERE id=?",
                                       (gid,)).fetchone()
                finally:
                    base.close()
            except sqlite3.Error:
                continue
            if row:
                motifs.update(v for v in row if isinstance(v, str) and v)
        return filtre_motifs(motifs)
    if src != "heroic":
        return []
    fichiers = [d / "gog_store" / "installed.json" for d in platform.heroic_dirs(env, home)] + \
               [d / "installed.json" for d in platform.legendary_dirs(env, home)]
    for path in fichiers:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue  # forme inattendue : rien à y lire, le lancement ne doit pas caser
        # gogdl enveloppe sous "installed" ; legendary écrit un dict plat {appName: …}
        entrees = data.get("installed") if isinstance(data.get("installed"), list) else data.values()
        for e in entrees:
            if not isinstance(e, dict) or str(e.get("appName") or e.get("app_name") or "") != ext:
                continue
            for k in ("install_path", "executable", "launch_exe"):
                if isinstance(e.get(k), str) and e[k]:
                    motifs.add(e[k])
    # Heroic garde aussi le manifeste du lanceur (launch_exe) quand installed.json est vide
    for d in platform.heroic_dirs(env, home):
        try:
            data = json.loads((d / "store_cache" / "legendary_install_info.json")
                              .read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        ent = data.get(ext) if isinstance(data, dict) else None
        manifeste = ent.get("manifest") if isinstance(ent, dict) else None
        if isinstance(manifeste, dict) and manifeste.get("launch_exe"):
            motifs.add(str(manifeste["launch_exe"]))
    return filtre_motifs(motifs)


def _pids_sous(motifs):
    """PIDs dont cmdline, cwd ou exe contiennent l'un des motifs (lecture /proc).

    None = inconnu (échec de lecture) : à ne pas confondre avec la liste vide,
    qui signifie « le jeu n'est pas là »."""
    if not motifs:
        return []
    if platform.in_flatpak():
        # /proc du bac à sable ne voit que nos processus : le scan est délégué à l'hôte.
        return platform.host_pids_sous(motifs)
    bas = [m.lower() for m in motifs]
    moi, trouves = os.getpid(), []
    try:
        # list() : sur les Python où iterdir est paresseux (générateur, 3.12),
        # l'OSError ne sortirait qu'à l'itération, CEE try — ici, toujours.
        entrees = list(pathlib.Path("/proc").iterdir())
    except OSError:
        return None
    for ent in entrees:
        if not ent.name.isdigit() or int(ent.name) == moi:
            continue
        try:
            texte = (ent / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "ignore")
            texte += " " + os.readlink(ent / "cwd") + " " + os.readlink(ent / "exe")
        except OSError:
            continue  # processus disparu entre-temps
        if any(m in texte.lower() for m in bas):
            trouves.append(int(ent.name))
    return trouves


def _watch_uri(motifs, sid, on_exit, debut, fenetre=None, lister=None, dormir=None):
    """Attend que le JEU apparaisse (motifs dans /proc), puis attende sa sortie —
    par le rappel de l'APPLICATION, sur son fil principal, comme `_watch_game`.

    Jamais vu dans la fenêtre : on ne clôture rien (l'ancien repli — fermeture à la
    fermeture de l'appli — vaut mieux qu'une durée inventée). Une sonde en échec
    (None) est INCONNUE : elle n'avance ni l'apparition ni la sortie ; trop
    d'échecs consécutifs (URI_INCONNUS_MAX) abandonnent la surveillance sans
    jamais clôturer — mieux vaut l'ancien repli qu'une session fermée à tort.
    Résidu connu : si Ludodex est démarré avec un cwd sur un motif de jeu, les
    sondes ne seront jamais vides — repli documenté, jamais une clôture fausse."""
    fenetre = URI_ATTENTE_JEU if fenetre is None else fenetre
    lister = _pids_sous if lister is None else lister
    dormir = time.sleep if dormir is None else dormir
    vu = False
    limite = debut + fenetre
    while time.monotonic() < limite:
        if lister(motifs):
            vu = True
            break
        dormir(URI_POLL_SEC)
    if not vu:
        return
    vides, inconnus = 0, 0
    while vides < URI_SORTIE_CONFIRMES:
        dormir(URI_POLL_SEC)
        pids = lister(motifs)
        if pids is None:                     # échec du scan : inconnu
            inconnus += 1
            if inconnus >= URI_INCONNUS_MAX:
                return                       # abandon, sans clôture inventée
            continue
        inconnus = 0                          # un scan fiable remet le compteur
        vides = vides + 1 if not pids else 0
    if time.monotonic() - debut >= EXIT_GRACE_SEC:
        on_exit(sid)


def _surveiller_echec(proc, errfile, on_fail):
    """Un lanceur qui échoue (jeu absent, `flatpak run` refusé…) sort en quelques instants, sans
    rien montrer : le bouton semblait « ne rien faire ». Dans la fenêtre de grâce, un code de
    sortie non nul est rapporté avec la fin de la sortie d'erreur."""
    try:
        code = proc.wait(timeout=EXIT_GRACE_SEC)
    except subprocess.TimeoutExpired:
        return                                   # toujours là : c'est le jeu
    if code == 0:
        return
    try:
        errfile.seek(0)
        fin = errfile.read().decode("utf-8", "replace").strip().splitlines()[-3:]
    except (OSError, ValueError):
        fin = []
    msg = " ".join(l.strip() for l in fin) or tr("exit code {code}", code=code)
    print(tr("! couldn't launch: {e}", e=msg))
    if on_fail:
        on_fail(msg)


def launch(con, g, on_exit=None, on_fail=None):
    """Lance le jeu et ouvre sa session. Avec `on_exit`, un fil d'attente referme
    cette session à la vraie sortie du jeu — sans quoi la fin n'était que le
    prochain lancement ou la fermeture de l'application, et la frise affichait
    (« 13h14 → 13h25 ») une partie qui en avait coûté deux."""
    try:
        cmd, cwd = launch_command(g)
        env, argv = split_env(cmd)
        if not argv:
            raise ValueError(tr("empty command"))
        errfile = tempfile.TemporaryFile()       # stderr du lanceur, lue seulement s'il échoue vite
        proc = subprocess.Popen(platform.host_argv(argv, env), cwd=cwd,
                                env={**os.environ, **env} if env else None,
                                stderr=errfile, start_new_session=True)
    except (OSError, ValueError) as e:
        print(tr("! couldn't launch: {e}", e=e))
        return False
    threading.Thread(target=_surveiller_echec, args=(proc, errfile, on_fail), daemon=True).start()
    now = int(time.time())
    close_open_sessions(con, now=now)  # lancer un jeu clôt la session précédente
    con.execute("UPDATE games SET last_played=? WHERE id=?", (now, g["id"]))
    cur = con.execute("INSERT OR IGNORE INTO sessions (game_id, started, ended, minutes) VALUES (?, ?, 0, 0)",
                      (g["id"], now))
    con.commit()
    _notify_live(con)
    if on_exit is not None:   # lancement depuis l'application (pas la CLI) : l'overlay accompagne la session
        overlay.start(con, g["id"], proc.pid)
    if on_exit is not None and cur.rowcount:  # INSERT ignoré = rien d'ouvert à suivre
        # Un argv contenant "://" est remis à xdg-open : le processus tenu n'est que
        # le passe-plat, qui rend la main en ms. Pour un jeu connu (Heroic), on suit
        # alors le JEU lui-même (motifs /proc) — c'est cette clôture qui manquait.
        uri = any("://" in a for a in argv)
        try:
            motifs = motifs_jeu(g) if uri else []
        except (OSError, ValueError):   # fichiers Heroic illisibles : l'ancien repli vaut mieux qu'un plantage
            motifs = []
        if motifs:
            threading.Thread(target=_watch_uri,
                             args=(motifs, cur.lastrowid, on_exit, time.monotonic()),
                             daemon=True).start()
        else:
            threading.Thread(target=_watch_game,
                             args=(proc, cur.lastrowid, on_exit, time.monotonic()),
                             daemon=True).start()
    print(f"▶ {g['name']}.")
    return True


def lutris_install_uri(ext):
    """`lutris:install/{slug}` du jeu, ou None.

    Lutris n'installe pas à partir d'un id numérique : `lutris:rungameid/{id}` ne fait
    que lancer, et seul son help annonce `lutris:install/game-identifier`. Le slug
    n'est pas dans notre base — il est relu dans `pga.db`, la même que l'import ouvre
    déjà (c'est ainsi que « native:10 » se résout en « hedgewars »)."""
    try:
        kind, gid = str(ext).split(":", 1)
        gid = int(gid)
    except ValueError:  # pas de deux-points, ou id non numérique
        return None
    for k, path in LUTRIS_DBS:
        if k != kind or not path.exists():
            continue
        src = _ro(path)
        try:
            row = src.execute("SELECT slug FROM games WHERE id=?", (gid,)).fetchone()
        finally:
            src.close()
        if row is not None and row["slug"]:
            return f"lutris:install/{row['slug']}"
    return None


LUTRIS_CATALOGUE = "https://lutris.net/api/installers/"


def lutris_installer_count(slug, timeout=4):
    """Nombre d'installateurs que lutris.net range derrière `slug`, ou None si on ne
    sait pas.

    Lutris se tait quand ce compte est nul : `get_installers()` renvoie `[]`, aucune
    fenêtre d'installation n'apparaît et l'application sort en 0 sans un mot (constaté
    sur `lutris lutris:install/hedgewars`, dont le catalogue ne compte rien). Seule une
    certitude — la réponse JSON du catalogue — bloque ; tout le reste, réseau mort ou
    page illisible, laisse passer : Lutris restant juge de sa maison."""
    try:
        with urllib.request.urlopen(LUTRIS_CATALOGUE + quote(slug), timeout=timeout) as r:
            return int(json.load(r)["count"])
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError):
        return None


def itch_game_id(g):
    """Identifiant itch.io du jeu, ou None — ce qu'attend `itch://install?game_id=`.

    Un jeu possédé jamais installé le porte dans son `ext_id` (`game:<id>`). Sinon
    `ext_id` est l'id d'un cave, qui disparaît de `butler.db` avec la désinstallation ;
    la page du jeu (`store_url`, posée à l'importation) reste, et la table `games` de
    butler — un cache des jeux vus, que le retrait ne vide pas — la relie à son id."""
    try:
        ext, url = str(g["ext_id"]), g["store_url"]
    except (IndexError, KeyError, TypeError):
        return None
    if ext.startswith("game:"):     # possédé, jamais installé : l'id est dans l'ext_id
        return int(ext[5:]) if ext[5:].isdigit() else None
    if not url:
        return None
    for db in ITCH_DBS:
        if not db.exists():
            continue
        try:
            src = _ro(db)
            try:
                r = src.execute("SELECT id FROM games WHERE url=?", (url,)).fetchone()
            finally:
                src.close()
        except sqlite3.Error:
            continue
        if r:
            return int(r[0])
    return None


def install_command(g):
    """Commande installant le jeu, ou None : sa source ne sait pas installer.

    LE point de décision : l'interface n'affiche « Installer » que si cette fonction
    renvoie un argv, donc jamais de bouton muet. Steam passe par son appid (`steam_appid_of`,
    seule source de la règle « c'est un appid »), Flatpak par sa page Flathub (navigateur), Lutris par le slug
    relu plus haut et itch par `itch://install?game_id=` — le lien que l'app itch elle-même traite
    en mettant le jeu en file d'installation (son id : `itch_game_id`).
    Une ROM ne se « télécharge » pas."""
    try:
        src, ext = g["source"], g["ext_id"]
    except (IndexError, KeyError, TypeError):
        return None
    if src == "steam":
        appid = steam_appid_of(g)
        return uri_command(f"steam://install/{appid}") if appid else None
    if src == "flatpak":
        return platform.open_url_command(f"https://flathub.org/apps/{ext}/install")
    if src == "heroic":
        # Heroic 2.22 propose bien l'installation (`heroic://launch` d'un jeu absent),
        # mais son « Oui » ne fait rien : l'interface enregistre `showInstallModal`
        # sans que rien ne l'affiche. Son protocole n'a que `ping` et `launch` : on
        # ouvre donc sa fenêtre (un second appel la ramène, même depuis la zone de
        # notification) et l'utilisateur installe le jeu de là.
        return uri_command(LAUNCHER_URIS["heroic"])
    if src == "retroarch":
        # Pas de téléchargement : « Installer » remet la ROM dans sa playlist
        # (`retroarch_reinstall`) — l'interface demande le fichier s'il a disparu.
        try:
            d = json.loads(ext)
            pl = _retro_base(d["f"])
        except (ValueError, KeyError, TypeError):
            return None
        return _retro_add_command(pl, d["core"], d["content"], g["name"]) if pl is not None else None
    if src == "itch":
        gid = itch_game_id(g)
        return uri_command(f"itch://install?game_id={gid}") if gid else None
    if src == "lutris":
        uri = lutris_install_uri(ext)
        if uri is None:
            return None
        # Lutris est lui-même un flatpak : le chemin est celui du lancement.
        return (["flatpak", "run", "net.lutris.Lutris", uri] if str(ext).split(":", 1)[0] == "flatpak"
                else uri_command(uri))
    return None


def _detached(cmd):
    """Lance `cmd` hors de la session de la fenêtre et sans capter sa sortie : un
    téléchargement ou une désinstallation dure bien plus que l'application, qui ne doit
    ni s'arrêter avec elle ni se bloquer dessus. Renvoie l'erreur éventuelle, ou None.

    Les 'NAME=value' de tête deviennent de vraies variables d'environnement : Popen ne
    passe pas par un shell, sans quoi le binaire recevrait ces paires en ARGUMENTS."""
    env, argv = split_env(cmd)
    try:
        subprocess.Popen(platform.host_argv(argv, env), env={**os.environ, **env} if env else None,
                         start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return None
    except OSError as e:
        return e


def install(g):
    """Lance l'installation chez la source du jeu. False s'il n'est pas installable.

    Contrairement à `launch`, rien n'est enregistré : le jeu n'a pas démarré, une
    session serait fausse. Ludodex apprend l'installation à la prochaine importation,
    quand la source a écrit ses fichiers.

    Lutris est la seule source qu'on INTERROGE avant d'ouvrir : sans installateur au
    slug, il ne montre rien et sort en 0 (`lutris_installer_count`), et le «⬇» de
    complaisance ferait croire à une fenêtre jamais ouverte. La question ne coûte que
    quelques centaines de millisecondes, au clic — jamais au dressage d'un menu."""
    cmd = install_command(g)
    if cmd is None:
        return False
    if g["source"] == "lutris":
        uri = lutris_install_uri(g["ext_id"])
        if uri and lutris_installer_count(uri.rsplit("/", 1)[-1]) == 0:
            print(tr("! no Lutris installer for this game"))
            return False
    e = _detached(cmd)
    if e is not None:
        print(tr("! couldn't open the installation: {e}", e=e))
        return False
    print(f"⬇ {g['name']}.")
    return True


# Ce que le play d'une collection ouvre pour sa source : son CLIENT par le protocole
# qu'il a déclaré lui-même (gestionnaire de schéma, Flatpak compris) — Steam ouvre sa
# fenêtre par `steam://nav/games` (« Opens a Steam window » — Steam browser protocol) ;
# Flatpak, qui n'a pas de client, ouvre le catalogue flathub.org dans le navigateur.
LAUNCHER_URIS = {"steam": "steam://nav/games", "itch": "itch://",
                 "heroic": "heroic://", "flatpak": "https://flathub.org"}


def launcher_url(source):
    """Adresse web que le play de `source` ouvre (Flatpak → flathub.org), ou None quand c'est un
    client ou un protocole (steam://, itch://…). L'interface ouvre les adresses web par le portail
    du bureau — le navigateur par défaut — plutôt que par `xdg-open`, absent ou muet sur
    certains postes sans qu'aucune erreur ne remonte."""
    uri = LAUNCHER_URIS.get(source)
    return uri if uri and uri.startswith(("http://", "https://")) else None


def launcher_command(source):
    """Commande ouvrant le launcher de `source` (son client lui-même, pas un jeu),
    ou None : cette source n'a rien à ouvrir — Imported est une commande arbitraire
    de l'utilisateur. L'interface n'affiche le bouton que si ce rendu est non vide,
    donc jamais de bouton muet."""
    uri = LAUNCHER_URIS.get(source)
    if uri:
        return uri_command(uri)
    if source == "lutris":  # son protocole est rejeté (`lutris lutris://` sort en 1) : son binaire
        if which_bin("lutris"):
            exe = shutil.which("lutris")
            # Sous le sandbox, le chemin natif est inconnu : le nom brut suffit,
            # host_argv le résout sur l'hôte.
            return [exe] if exe else ["lutris"]
        return ["flatpak", "run", "net.lutris.Lutris"]
    if source == "retroarch":  # aucun protocole : son exécutable, PATH puis flatpak
        if which_bin("retroarch"):
            exe = shutil.which("retroarch")
            return [exe] if exe else ["retroarch"]
        return ["flatpak", "run", "org.libretro.RetroArch"]
    return None


def open_launcher(source):
    """Ouvre le launcher de la plateforme de `source`. False si elle n'en a pas ou si
    le spawn casse. Comme `install`, on ne peut pas savoir si le gestionnaire d'URI a
    réellement trouvé le client — seule la sortie du processus le dirait, et l'attendre
    bloquerait l'interface (xdg-open peut suivre le client jusqu'à la fermer)."""
    cmd = launcher_command(source)
    if cmd is None:
        return False
    e = _detached(cmd)
    if e is not None:
        print(tr("! couldn't open the launcher: {e}", e=e))
        return False
    return True


_LEG_CACHE = {}


def _installed_ids(f):
    """ext_id des jeux d'un `installed.json` Legendary/gogdl (frozenset vide si illisible).

    Cache à la volée, indexé sur mtime+taille : ces fichiers ne bougent que pendant
    une installation, et la question est posée pour chaque carte affichée."""
    from .importers import parse_legendary  # import local : évite un cycle de chargement
    try:
        st = os.stat(f)
    except OSError:
        return frozenset()
    key = (str(f), st.st_mtime_ns, st.st_size)
    if key not in _LEG_CACHE:
        try:
            data = json.loads(pathlib.Path(f).read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            data = []
        _LEG_CACHE[key] = frozenset(g["ext_id"] for g in parse_legendary(data))
    return _LEG_CACHE[key]


def legendary_install_dir(ext):
    """Dossier de config de Legendary où `ext` figure comme INSTALLÉ, ou None.

    Deux pièges que cette recherche écarte :
    - Heroic garde sa config À PART de celle de Legendary autonome — sans
      `LEGENDARY_CONFIG_PATH`, le binaire ne verrait aucun des jeux de Heroic ;
    - un jeu GOG n'est pas dans ces fichiers (c'est `gogdl` qui l'a installé) :
      `legendary uninstall 999` ne retirerait rien. Il passe par `heroic_gog_installed`."""
    ext = str(ext)
    for d in platform.legendary_dirs():
        if ext in _installed_ids(d / "installed.json"):
            return d
    return None


def heroic_gog_installed(ext):
    """`gog_store/installed.json` de Heroic où le jeu GOG `ext` figure comme installé, ou None."""
    ext = str(ext)
    for d in platform.heroic_dirs():
        f = d / "gog_store" / "installed.json"
        if ext in _installed_ids(f):
            return f
    return None


# Binaires que Heroic embarque (Legendary, gogdl, nile) : ils ne sont pas dans le PATH.
HEROIC_BIN_DIRS = ("/usr/lib/heroic-games-launcher/app.asar.unpacked/build/bin/x64/linux",  # paquet AUR
                   "/opt/Heroic/resources/app.asar.unpacked/build/bin/x64/linux")         # .deb / .rpm


def _host_exec(path):
    """True si `path` est un exécutable de l'HÔTE (le bac à sable ne voit pas son /usr)."""
    if platform.in_flatpak():
        try:
            return subprocess.run(["flatpak-spawn", "--host", "test", "-x", path],
                                  capture_output=True, timeout=10).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return os.access(path, os.X_OK)


def legendary_bin():
    """Commande Legendary : celle du PATH, sinon celle qu'embarque Heroic ; None sinon."""
    if which_bin("legendary"):
        return "legendary"
    for d in HEROIC_BIN_DIRS:
        if _host_exec(f"{d}/legendary"):
            return f"{d}/legendary"
    return None


# Ce que fait Heroic lui-même pour désinstaller un jeu GOG — `gogdl` n'a pas de commande
# de retrait : retirer le dossier d'installation, puis l'entrée de `gog_store/installed.json`.
# Le préfixe Wine (sauvegardes des jeux Windows) reste, comme le laisse Heroic par défaut.
# Garde : jamais `~` ni un dossier à moins de trois niveaux de la racine. Écriture atomique.
HEROIC_GOG_UNINSTALL = (
    "import json, os, shutil, sys\n"
    "f, app = sys.argv[1], sys.argv[2]\n"
    "with open(f, encoding='utf-8') as h:\n"
    "    d = json.load(h)\n"
    "garde, partis = [], []\n"
    "for g in d.get('installed', []):\n"
    "    (partis if g.get('appName') == app else garde).append(g)\n"
    "for g in partis:\n"
    "    p = os.path.realpath(g.get('install_path') or '')\n"
    "    if os.path.isdir(p) and p != os.path.expanduser('~') and p.count(os.sep) >= 3:\n"
    "        shutil.rmtree(p)\n"
    "d['installed'] = garde\n"
    "tmp = f + '.ludodex'\n"
    "with open(tmp, 'w', encoding='utf-8') as h:\n"
    "    json.dump(d, h, indent=2)\n"
    "os.replace(tmp, f)\n"
)


# Ce que la fenêtre « Désinstaller » de Lutris exécute chez elle — seule voie de
# retrait : ni `lutris:uninstall/` (absent de son parseur), ni option de CLI. Trois
# relevés de sa source, sans quoi rien ne fonctionne :
# 1. le bootstrap GTK3 de son point d'entrée : sans lui, `game.py` importe Gtk sans
#    version, charge Gdk 4.0 par défaut et saute sur `require_version("Gdk", "3.0")` ;
# 2. une boucle GLib : son corbeillage est une chaîne de callbacks DBus, et un
#    processus qui se termine meurt avant même que le message ne parte ;
# 3. un achèvement : ce portail (`org.freedesktop.portal.Trash`) est REFUSÉ sur
#    nombreux bureaux (« could not be moved to the trash — you will need to delete it
#    yourself », constaté ici), auquel cas Lutris laisse les fichiers sur le disque.
#    Notre contrat à l'écran dit « Ses fichiers quittent votre ordinateur » : le
#    dossier qui tient encore après la pompe part pour de bon, par la garde de Lutris
#    lui-même (`delete_folder` refuse `~`).
LUTRIS_UNINSTALL = (
    "import os, time, gi\n"
    "gi.require_version('Gtk', '3.0')\n"
    "gi.require_version('Gdk', '3.0')\n"
    "from lutris.game import Game\n"
    "from lutris.util.system import delete_folder\n"
    "from gi.repository import GLib\n"
    "g = Game({gid})\n"
    "d = g.directory\n"
    "g.uninstall(delete_files=True)\n"
    "ctx = GLib.MainContext.default()\n"
    "for _ in range(500):\n"
    "    while ctx.pending():\n"
    "        ctx.iteration(False)\n"
    "    time.sleep(0.01)\n"
    "if d and os.path.isdir(d):\n"
    "    delete_folder(d)\n"
)


# Ce que fait l'application itch pour désinstaller : elle demande à SON démon butler
# (`Uninstall.Perform`), qui lance l'éventuel désinstalleur, efface le dossier du cave
# et retire celui-ci de `butler.db`. On démarre une instance butlerd sur la même base
# (l'app en fait autant, SQLite partagé), on s'authentifie avec le secret qu'elle
# annonce, puis on appelle la méthode. Une requête que butler NOUS adresserait reçoit
# une erreur plutôt qu'un silence qui le bloquerait. Sortie non nulle en cas d'échec.
ITCH_UNINSTALL = (
    "import json, os, socket, subprocess, sys\n"
    "b, db, cave = sys.argv[1], sys.argv[2], sys.argv[3]\n"
    "p = subprocess.Popen([b, '--json', '--dbpath', db, 'daemon', '--destiny-pid', str(os.getpid())],\n"
    "                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)\n"
    "try:\n"
    "    for line in p.stdout:\n"
    "        m = json.loads(line)\n"
    "        if m.get('type') == 'butlerd/listen-notification':\n"
    "            break\n"
    "    else:\n"
    "        sys.exit(1)\n"
    "    h, port = m['tcp']['address'].rsplit(':', 1)\n"
    "    s = socket.create_connection((h, int(port)), timeout=3600)\n"
    "    f = s.makefile('rw', encoding='utf-8')\n"
    "    def call(i, meth, params):\n"
    "        f.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': meth, 'params': params}) + '\\n')\n"
    "        f.flush()\n"
    "        while True:\n"
    "            line = f.readline()\n"
    "            if not line:\n"
    "                sys.exit(1)\n"
    "            r = json.loads(line)\n"
    "            if 'method' in r and 'id' in r:\n"
    "                f.write(json.dumps({'jsonrpc': '2.0', 'id': r['id'],\n"
    "                                    'error': {'code': -32601, 'message': 'unsupported'}}) + '\\n')\n"
    "                f.flush()\n"
    "            elif r.get('id') == i:\n"
    "                if 'error' in r:\n"
    "                    sys.exit(1)\n"
    "                return r['result']\n"
    "    call(1, 'Meta.Authenticate', {'secret': m['secret']})\n"
    "    call(2, 'Uninstall.Perform', {'caveId': cave})\n"
    "finally:\n"
    "    p.terminate()\n"
)


def _version_key(name):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", name))


def itch_butler(db):
    """Binaire butler que l'app itch a téléchargé à côté de sa base `db`, ou None.

    `<itch>/db/butler.db` → `<itch>/broth/butler/versions/<v>/butler` : la version que
    l'app a choisie (`.chosen-version`), sinon la plus récente."""
    vers = pathlib.Path(db).parent.parent / "broth" / "butler" / "versions"
    try:
        chosen = (vers.parent / ".chosen-version").read_text().strip()
    except OSError:
        chosen = ""
    cands = ([vers / chosen] if chosen else []) + \
        sorted((d for d in vers.glob("*") if d.is_dir()), key=lambda d: _version_key(d.name), reverse=True)
    for d in cands:
        if os.access(d / "butler", os.X_OK):
            return str(d / "butler")
    return None


def itch_cave_db(cave):
    """`butler.db` où figure le cave `cave`, ou None (jeu déjà retiré chez itch)."""
    for db in ITCH_DBS:
        if not db.exists():
            continue
        try:
            src = _ro(db)
            try:
                if src.execute("SELECT 1 FROM caves WHERE id=?", (str(cave),)).fetchone():
                    return db
            finally:
                src.close()
        except sqlite3.Error:
            continue
    return None


# Retrait d'un jeu RetroArch : ses entrées dans toutes les playlists, historique et
# favoris compris. La ROM, elle, reste sur le disque — c'est un fichier de l'utilisateur ;
# « Installer » la remet dans sa playlist (`retroarch_reinstall`).
RETROARCH_UNINSTALL = (
    "import json, os, sys\n"
    "pl, content = sys.argv[1], sys.argv[2]\n"
    "for n in sorted(os.listdir(pl)):\n"
    "    if not n.endswith('.lpl'):\n"
    "        continue\n"
    "    f = os.path.join(pl, n)\n"
    "    try:\n"
    "        d = json.load(open(f, encoding='utf-8'))\n"
    "    except (OSError, ValueError):\n"
    "        continue\n"
    "    items = d.get('items') or []\n"
    "    garde = [i for i in items if i.get('path') != content]\n"
    "    if len(garde) == len(items):\n"
    "        continue\n"
    "    d['items'] = garde\n"
    "    tmp = f + '.ludodex'\n"
    "    with open(tmp, 'w', encoding='utf-8') as h:\n"
    "        json.dump(d, h, indent=2, ensure_ascii=False)\n"
    "    os.replace(tmp, f)\n"
)


# Remise d'un jeu dans une playlist RetroArch (créée au besoin) : l'entrée en JSON,
# ajoutée sauf si ce contenu y figure déjà. Écriture atomique, comme le retrait.
RETROARCH_ADD = (
    "import json, os, sys\n"
    "f, item = sys.argv[1], json.loads(sys.argv[2])\n"
    "try:\n"
    "    d = json.load(open(f, encoding='utf-8'))\n"
    "except FileNotFoundError:\n"
    "    d = {'version': '1.5', 'default_core_path': '', 'default_core_name': '',\n"
    "         'label_display_mode': 0, 'right_thumbnail_mode': 0, 'left_thumbnail_mode': 0,\n"
    "         'sort_mode': 0, 'items': []}\n"
    "items = d.setdefault('items', [])\n"
    "if all(i.get('path') != item['path'] for i in items):\n"
    "    items.append(item)\n"
    "    tmp = f + '.ludodex'\n"
    "    with open(tmp, 'w', encoding='utf-8') as h:\n"
    "        json.dump(d, h, indent=2, ensure_ascii=False)\n"
    "    os.replace(tmp, f)\n"
)


def _retro_base(flat):
    """Dossier `playlists` de l'installation RetroArch `flat` (0 natif, 1 Flatpak), ou None."""
    for f, base in RETRO_DIRS:
        if f == flat and (base / "playlists").is_dir():
            return base / "playlists"
    return None


def _rom_ext(content):
    return os.path.splitext(str(content).split("#")[-1])[1].lower()


def retroarch_target(pl, core, content=""):
    """(fichier .lpl, nom du core) où remettre un jeu lancé par `core` : d'abord la
    playlist qui a le plus de ROM de même extension que `content` sous ce core — un
    core sert souvent plusieurs systèmes (mGBA : GB, GBC et GBA) —, puis celle dont
    c'est le core par défaut, puis celle qui l'emploie le plus ; à défaut `Ludodex.lpl`.
    Le nom du core vient d'une entrée qui l'emploie (RetroArch l'affiche), sinon du fichier."""
    ext = _rom_ext(content)
    best, score, name = None, None, ""
    for f in sorted(pl.glob("*.lpl")):
        if f.name.startswith("content_"):     # historique / favoris
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        items = d.get("items", [])
        defaut = d.get("default_core_path") or ""
        # une entrée `DETECT` (ou sans core) est lancée par le core par défaut de sa playlist
        memes = [i for i in items
                 if (i.get("core_path") if i.get("core_path") not in (None, "", "DETECT") else defaut) == core]
        for i in memes:
            if i.get("core_name") not in (None, "", "DETECT"):
                name = name or i["core_name"]
        est_defaut = defaut == core
        if est_defaut:
            name = name or d.get("default_core_name") or ""
        if not memes and not est_defaut:
            continue
        # même extension d'abord ; puis le core par défaut, et parmi ces playlists la
        # plus vide (celle que RetroArch a créée pour ce système et qui l'attend) ;
        # sinon celle qui emploie le plus ce core
        n = (sum(1 for i in memes if ext and _rom_ext(i.get("path", "")) == ext),
             est_defaut, -len(items) if est_defaut else len(memes))
        if score is None or n > score:
            best, score = f, n
    return (best or pl / "Ludodex.lpl"), (name or pathlib.Path(core).stem.removesuffix("_libretro"))


def _retro_add_command(pl, core, content, label):
    f, core_name = retroarch_target(pl, core, content)
    item = {"path": content, "label": label, "core_path": core, "core_name": core_name,
            "crc32": "DETECT", "db_name": f.name}
    return ["python3", "-c", RETROARCH_ADD, str(f), json.dumps(item, ensure_ascii=False)]


def retroarch_reinstall(con, g, content=None):
    """Remet un jeu RetroArch dans sa playlist ; `content` = la ROM à employer (par
    défaut celle d'avant). True si c'est fait : la fiche repasse alors en installé tout
    de suite, et son `ext_id` suit la ROM — l'importation suivante retrouve la même
    fiche (statut, notes, sessions) au lieu d'en créer une seconde."""
    try:
        d = json.loads(g["ext_id"])
        flat, core = d["f"], d["core"]
        content = content or d["content"]
    except (ValueError, KeyError, TypeError):
        return False
    pl = _retro_base(flat)
    if pl is None or not os.path.isfile(content.split("#")[0]):
        return False
    try:
        r = subprocess.run(platform.host_argv(_retro_add_command(pl, core, content, g["name"])),
                           capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode != 0:
        return False
    ext = json.dumps({"f": flat, "core": core, "content": content}, sort_keys=True)
    if ext != g["ext_id"] and con.execute("SELECT 1 FROM games WHERE source='retroarch' AND ext_id=?",
                                          (ext,)).fetchone() is None:
        con.execute("UPDATE games SET ext_id=? WHERE id=?", (ext, g["id"]))
    con.execute("UPDATE games SET installed=1 WHERE id=?", (g["id"],))
    con.commit()
    print(f"⬇ {g['name']}.")
    return True


def retroarch_playlists(ext):
    """(dossier des playlists, contenu) d'un jeu RetroArch, ou None : `ext_id` illisible,
    ou contenu déjà absent du disque."""
    try:
        d = json.loads(ext)
        flat, content = d["f"], d["content"]
    except (ValueError, KeyError, TypeError):
        return None
    if not content or not os.path.isfile(content.split("#")[0]):
        return None
    pl = _retro_base(flat)
    return (pl, content) if pl is not None else None


def _host_python():
    return "python3" if (shutil.which("python3") or which_bin("python3")) else None


def uninstall_command(g):
    """Commande désinstallant le jeu, ou None : sa source ne sait pas désinstaller.

    Le miroir exact de `install_command` — même rôle, même mécanisme — mais la liste des
    sources est plus courte, parce qu'un retrait se prouve moins bien qu'une URI
    d'installation :

    - **Steam** — `steam://uninstall/{appid}`, listé par Valve parmi ses commandes
      implémentées, et le client réclame sa propre confirmation (« uninstall … from
      this device? ») : jamais de retrait silencieux. L'appid vient de `steam_appid_of`.
    - **Flatpak** — `flatpak uninstall -y {id}`, qui ouvre la place mais laisse les
      données `~/.var/app` en place.
    - **Lutris** — par sa propre porte : ni `lutris:uninstall/` (absent de son parseur,
      lu dans sa source) ni option de CLI (`--help` complet) ; seule sa méthode Python
      `Game.uninstall` sait retirer les fichiers et le marqueur `installed`, rappelée
      dans un python qui l'importe (voir `LUTRIS_UNINSTALL`).

    - **itch** — par le démon butler de l'app (`Uninstall.Perform`), comme elle le fait :
      voir `ITCH_UNINSTALL`. L'app ouverte ne le voit qu'à son prochain rafraîchissement.
    - **RetroArch** — ses entrées sont retirées des playlists ; la ROM reste sur le
      disque (voir `RETROARCH_UNINSTALL`), et « Installer » l'y remet.
    - **Heroic** — un jeu Epic par `legendary uninstall` (le binaire du PATH ou celui
      qu'embarque Heroic, avec SA config : voir `legendary_install_dir`) ; un jeu GOG
      comme le fait Heroic, faute de commande dans `gogdl` (voir `HEROIC_GOG_UNINSTALL`),
      par le python de l'hôte. Heroic ouvert ne le voit qu'à son prochain rafraîchissement."""
    try:
        src, ext = g["source"], g["ext_id"]
    except (IndexError, KeyError, TypeError):
        return None
    if src == "steam":
        appid = steam_appid_of(g)
        return uri_command(f"steam://uninstall/{appid}") if appid else None
    if src == "flatpak":
        return ["flatpak", "uninstall", "-y", str(ext)]
    if src == "lutris":
        try:
            kind, gid = str(ext).split(":", 1)
            gid = int(gid)
        except ValueError:  # pas de deux-points, ou id non numérique
            return None
        script = LUTRIS_UNINSTALL.format(gid=gid)
        if kind == "native":  # le python qui importe Lutris, pas celui de Ludodex
            py = shutil.which("python3")
            if py and shutil.which("lutris"):
                return [py, "-c", script]
            # Sous le sandbox : binaires hôtes, nom brut résolu par host_argv.
            if platform.in_flatpak() and which_bin("python3") and which_bin("lutris"):
                return ["python3", "-c", script]
            return None
        return ["flatpak", "run", "--command=python3", "net.lutris.Lutris", "-c", script] \
            if (platform.in_flatpak() or shutil.which("flatpak")) else None
    if src == "heroic":
        d = legendary_install_dir(ext)
        if d is not None:
            leg = legendary_bin()
            # `-y` est global (stdin fermé : la question attendrait un « y » qui ne vient pas) ;
            # pas de désinstalleur Windows, que Heroic saute aussi sous Linux.
            return [f"LEGENDARY_CONFIG_PATH={d}", leg, "-y", "uninstall", "--skip-uninstaller", str(ext)] if leg else None
        f = heroic_gog_installed(ext)
        if f is not None and _host_python():
            return ["python3", "-c", HEROIC_GOG_UNINSTALL, str(f), str(ext)]
    if src == "itch":
        db = itch_cave_db(ext)
        b = itch_butler(db) if db is not None else None
        if b and _host_python():
            return ["python3", "-c", ITCH_UNINSTALL, b, str(db), str(ext)]
    if src == "retroarch":
        r = retroarch_playlists(ext)
        if r is not None and _host_python():
            return ["python3", "-c", RETROARCH_UNINSTALL, str(r[0]), r[1]]
    return None


def uninstall(g):
    """Désinstalle le jeu chez sa source. False si sa source ne sait pas.

    Comme `install`, rien n'est écrit en base : Steam affiche sa propre confirmation et
    on ne peut pas savoir si elle sera validée — c'est l'importation suivante, quand le
    fichier `appmanifest` aura disparu, qui bascule la fiche. Une désinstallation
    anticipée mentirait jusqu'alors sur un jeu encore présent sur le disque."""
    cmd = uninstall_command(g)
    if cmd is None:
        return False
    e = _detached(cmd)
    if e is not None:
        print(tr("! couldn't open the uninstall: {e}", e=e))
        return False
    print(f"⌫ {g['name']}.")
    return True
