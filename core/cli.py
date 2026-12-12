#!/usr/bin/env python3
"""cli.py — interface en ligne de commande (argparse) de Ludodex."""
import argparse, datetime, urllib.error

from i18n import available, get_lang, tr
from .db import db, find, save_lang, get_note, set_note
from .launch import launch_text, set_launch_override, check_command
from .steam import backfill_steam_logs
from .tags import diagnose, fetch_gog_links, fetch_missing_early_access, fetch_missing_tags
from .covers import sgdb_key, covers_dir, cover_file, fetch_missing_covers, fetch_cover, SgdbAuthError, \
    set_custom_cover, clear_custom_cover, igdb_credentials, igdb_configured, save_igdb_credentials, igdb_token, \
    IgdbAuthError
from .stats import auto_tidy, refresh_stats, week_text, month_text, year_text, fmt_minutes
from .game_collections import find_collection, list_collections, add_collection, rename_collection, delete_collection, \
    collection_game_ids, add_game_to_collection, remove_game_from_collection
from .importers import import_all, add_custom
from .pick import excluded_tags, pick, STATUS_WEIGHT
from .sources import source_cond
from . import authoring, logger_scaffold, community, export as retro_export, hltb, livesplit, speedrun, speedrun_com, splits_repo
from . import saves, saves_archive
from . import rules as tracker_rules, tracker
from .tracker import (tracked_games, tracker_paths, set_tracker, clear_tracker, scan, reset,
                      show_hidden)
from .ra import (ra_user, ra_key, set_ra_credentials, sync_account, sync_game, ra_achievements,
                 ra_linked_games, link, RaError, account_games)


def _authoring(args):
    """`repo dry-run <yaml> --log <fichier>` et `repo scan-log <log>` (avec `--splits` : auto-splitters)."""
    if not args.query:
        raise SystemExit(tr("usage: repo {action} <file>", action=args.action))
    try:
        if args.action == "dry-run":
            if not args.log:
                raise SystemExit(tr("usage: repo dry-run <file.yaml> --log <log file> [--splits]"))
            text = open(args.query, encoding="utf-8").read()
            lines = authoring.read_lines(args.log)
            report = (authoring.dry_run_splits if args.splits else authoring.dry_run_achievements)(text, lines)
            print("\n".join(authoring.summary(report)))
            if not report["ok"]:
                raise SystemExit(1)
            return
        lines = authoring.read_lines(args.query)
        if args.splits:
            out = authoring.splits_to_yaml(authoring.suggest_splits(lines))
        else:
            out = authoring.to_yaml(authoring.suggest_achievements(lines))
        if args.out:
            open(args.out, "w", encoding="utf-8").write(out)
            print(tr("written: {path}", path=args.out))
        else:
            print(out)
    except OSError as e:
        raise SystemExit(f"! {e}")


def _logger(args):
    """`logger engines` · `logger new <moteur> <jeu> -e "BOSS DEFEATED: name" …` : squelette d'un mod de log."""
    S = logger_scaffold
    if args.action == "engines":
        for key, (label, _folder, _files, _log) in S.ENGINES.items():
            print(f"{key:10} {label}")
        return
    if args.action != "new" or len(args.args) != 2:
        raise SystemExit(tr("usage: logger new <engine> <game> --event \"BOSS DEFEATED: name\" [--event …] [--out folder]"))
    engine, game = args.args
    try:
        events = list(args.event or [])
        if args.events_file:
            events += open(args.events_file, encoding="utf-8").read().splitlines()
        dest = args.out or f"ludodex-logger-{tracker_rules.slug(game)}"
        for path in S.generate(engine, game, events, dest, force=args.force):
            print(path)
    except (S.ScaffoldError, OSError) as e:
        raise SystemExit(f"! {e}")
    print(tr("Now call each generated function where the event happens in the game: see README.md"))


def _saves(con, args):
    """`saves …` : versions des sauvegardes d'un jeu (Ludusavi)."""
    if args.action in ("export", "import"):
        try:
            if args.action == "export":
                games, n = saves_archive.export(args.game)
                print(tr("Exported {versions} version(s) from {games} game(s)", games=games, versions=n) if n
                      else tr("No saves to export"))
            else:
                r = saves_archive.restore_archive(args.game)
                print(tr("Imported {added} version(s) for {games} game(s)", added=r["added"], games=r["games"]))
        except (ValueError, OSError) as e:
            raise SystemExit(tr("Failed: {e}", e=e))
        return
    g = find(con, args.game)
    try:
        if args.action == "folder":
            if args.version is not None:          # "" : retour à l'automatique
                saves.set_custom_dir(con, g["id"], args.version)
            print(saves.custom_dir(con, g["id"]) or tr("automatic"))
        elif args.action == "backup":
            print(saves.message(saves.backup(con, g)))
        elif args.action == "list":
            for v in saves.versions(con, g):
                when = datetime.datetime.fromtimestamp(v["when"]).strftime("%Y-%m-%d %H:%M")
                print(f"{v['id']}  {when}  {v['size'] / 1e6:.1f} MB")
        else:
            if not args.version:
                raise SystemExit(tr("usage: saves restore <game> <version>"))
            saves.restore(con, g, args.version)
            print(tr("Save restored"))
    except saves.SaveError as e:
        raise SystemExit(str(e))


def _speedrun(con, args):
    """`speedrun …` : LiveSplit, speedrun.com, analyses."""
    g = find(con, args.game)
    cats = speedrun.categories(con, g["id"])
    cat = next((c for c in cats if args.category and c["name"].casefold() == args.category.casefold()),
               speedrun.current_category(con, g["id"]) if not args.category else None)
    if args.action == "import-lss":
        if not args.file:
            raise SystemExit(tr("usage: speedrun import-lss <game> <file.lss>"))
        try:
            res = livesplit.import_file(con, g["id"], args.file)
        except ValueError as e:
            raise SystemExit(f"! {e}")
        print(tr("{n} runs imported ({done} finished)", n=res["runs"], done=res["finished"]))
        return
    if cat is None:
        raise SystemExit(tr("no such category"))
    if args.action == "export-lss":
        if not args.file:
            raise SystemExit(tr("usage: speedrun export-lss <game> <file.lss>"))
        n, a = livesplit.export(con, cat["id"], args.file)
        print(tr("{n} splits, {a} attempts written to {path}", n=n, a=a, path=args.file))
    elif args.action == "link":
        try:
            res = speedrun_com.link(con, cat["id"])
        except speedrun_com.SpeedrunComError as e:
            raise SystemExit(f"! {e}")
        print(tr("World record: {time}", time=speedrun.format_time(res["wr_ms"])) if res["wr_ms"]
              else tr("Linked, no world record found"))
    elif args.action == "loss":
        for r in speedrun.time_loss(con, cat["id"]):
            print(f"{r['name']:<28} {speedrun.format_time(r['loss'], 1):>9}  "
                  + tr("resets: {n} ({pct}%)", n=r["resets"], pct=r["reset_pct"]))
    elif args.action == "trend":
        t = speedrun.trend(con, cat["id"], args.period)
        for p in t["periods"]:
            print(f"{p['start']}  {p['attempts']:>4}  {speedrun.format_time(p['best'], 1):>9}  "
                  f"{speedrun.format_time(p['pb'], 1):>9}")
        if t["gain"]:
            print(tr("Gained {time} since the first period", time=speedrun.format_time(abs(t["gain"]), 1)))


def _splits_repo(con, args):
    """`repo … --splits` : les auto-splitters communautaires."""
    if args.action == "validate":
        if not args.query:
            raise SystemExit(tr("usage: repo validate <file.yaml>"))
        try:
            preset = speedrun.read_preset(args.query)
        except (OSError, ValueError) as e:
            raise SystemExit(f"! {e}")
        print(f"{preset['name']} · " + tr("{n} splits", n=len(preset["splits"])))
        return
    if args.action not in ("list", "search", "info", "install"):
        raise SystemExit(tr("with --splits: list, search, info, install or validate"))
    try:
        index = splits_repo.load_index()
        if args.action in ("list", "search"):
            for e in splits_repo.search(index, args.query or ""):
                print(f"{e['id']:<44} {e['name']:<34} {e['category']:<12} {e.get('author', '')}")
            return
        if not args.query:
            raise SystemExit(tr("game id or name required"))
        hits = splits_repo.search(index, args.query)
        hits = [e for e in index if e["id"] == args.query] or hits
        if len(hits) != 1:
            raise SystemExit(tr("{n} results for '{frag}': ", n=len(hits), frag=args.query)
                             + ", ".join(e["id"] for e in hits))
        e = hits[0]
        if args.action == "info":
            print(f"{e['name']} — {e['category']} ({e['id']}), " + tr("{n} splits", n=e["count"]))
            for k in ("mod", "author", "version", "description"):
                if e.get(k):
                    print(f"  {k}: {e[k]}")
            return
        path = splits_repo.install(e)
        print(tr("installed: {path}", path=path))
        if args.mod and splits_repo.has_mod(e):
            print(tr("Mod saved in {folder}", folder=splits_repo.install_mod(e)))
        if args.game:
            g = find(con, args.game)
            speedrun.import_preset(con, g["id"], path)
            print(tr("attached to {name}", name=g["name"]))
    except community.CommunityError as e:
        raise SystemExit(f"! {e}")


def _repo(con, args):
    """Sous-commandes `repo` : parcourir, installer et valider les fichiers de succès communautaires."""
    if args.splits:
        return _splits_repo(con, args)
    if args.action == "validate":
        if not args.query:
            raise SystemExit(tr("usage: repo validate <file.yaml>"))
        try:
            data = tracker.read_tracker_file(args.query)
            defs = tracker.load_defs(data)
        except (OSError, ValueError) as e:
            raise SystemExit(f"! {e}")
        head = tracker_rules.parse_header(data)
        print(tr("{n} achievement(s), {h} hidden", n=len(defs), h=sum(1 for d in defs if d["hidden"]))
              + (f" · {head['name']}" if head.get("name") else ""))
        for w in tracker_rules.lint(data):
            print("  ⚠", w)
        return
    try:
        index = community.load_index()
        if args.action in ("list", "search"):
            have = community.installed()
            for e in community.search(index, args.query or ""):
                mark = "✓" if e["id"] in have else " "
                print(f"{mark} {e['id']:<18} {e['name']:<34} {e['count']:>4}  {e.get('author', '')}")
        elif args.action == "installed":
            for i, m in community.installed().items():
                print(f"{i:<18} {m.get('version') or '-':<8} {m['yaml']}")
        elif args.action == "update":
            todo = community.outdated(index)
            for e in todo:
                print(tr("updated: {path}", path=community.install(e)))
            if not todo:
                print(tr("all installed files are up to date"))
        else:
            if not args.query:
                raise SystemExit(tr("game id or name required"))
            hits = community.search(index, args.query)
            exact = [e for e in hits if e["id"] == args.query]
            hits = exact or hits
            if len(hits) != 1:
                raise SystemExit(tr("{n} results for '{frag}': ", n=len(hits), frag=args.query)
                                 + ", ".join(e["id"] for e in hits))
            e = hits[0]
            if args.action == "info":
                print(f"{e['name']} ({e['id']}) — {e['count']} " + tr("achievements")
                      + (f", {e['hidden']} " + tr("hidden") if e.get("hidden") else ""))
                for k, label in (("log", "log"), ("mod", "mod"), ("author", "author"), ("version", "version"),
                                 ("description", "description")):
                    if e.get(k):
                        print(f"  {label}: {e[k]}")
            elif args.action == "uninstall":
                print(tr("removed: ") + e["id"] if community.uninstall(e["id"]) else tr("not installed"))
            else:
                path = community.install(e, with_extras=args.mod)
                print(tr("installed: {path}", path=path))
                if args.game:
                    g = find(con, args.game)
                    log = args.log or community.resolve_log(path, g)
                    if log:
                        set_tracker(con, g["id"], path, log)
                        print(tr("attached to {name}", name=g["name"]) + f" ({log})")
                    else:
                        print(tr("next: tracker attach \"{name}\" {path} <log file>", name=g["name"], path=path))
                if e.get("log"):
                    print(tr("log: {log}", log=e["log"]))
    except community.CommunityError as e:
        raise SystemExit(f"! {e}")


# ---------- gestion ----------
def main():
    con = db()  # d'abord : charge la langue avant de construire les textes d'aide
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("import")
    p = sub.add_parser("pick")
    p.add_argument("-t", "--time", type=int, help=tr("minutes available"))
    p.add_argument("-m", "--mood", action="append", help=tr("mood(s): -m calm -m short, or -m calm,short"))
    p.add_argument("--mood-mode", choices=["any", "all"], default="any",
                   help=tr("moods filter: any (at least one, default) or all"))
    p.add_argument("-c", "--collection", action="append",
                   help=tr("restrict the draw to collection(s) (name; repeatable, or comma-separated)"))
    p.add_argument("-x", "--exclude", action="append",
                   help=tr("tag(s) to exclude from the draw (repeatable, or comma-separated)"))
    p.add_argument("-f", "--finish-in", type=float, metavar="HOURS",
                   help=tr("only games whose remaining main story (HowLongToBeat) is closest to this many hours"))
    p.add_argument("--chase-achievements", action="store_true",
                   help=tr("only games with few achievements left to get (at least half done, or 3 or fewer left)"))
    lg_ = sub.add_parser("logger", help=tr("generate the skeleton of a logging mod for a game"))
    lg_.add_argument("action", choices=["engines", "new"])
    lg_.add_argument("args", nargs="*", help=tr("new: <engine> <game>"))
    lg_.add_argument("-e", "--event", action="append", metavar="\"KEY: detail, detail\"",
                     help=tr("an event to log (repeatable), e.g. \"BOSS DEFEATED: name, hp\""))
    lg_.add_argument("--events-file", help=tr("a file with one event per line"))
    lg_.add_argument("--out", help=tr("destination folder (default: ludodex-logger-<game>)"))
    lg_.add_argument("--force", action="store_true", help=tr("overwrite existing files"))
    f = sub.add_parser("finish", help=tr("games that look finished (all achievements unlocked)"))
    f.add_argument("--accept", action="append", metavar="GAME", help=tr("mark this game as Finished (repeatable)"))
    f.add_argument("--dismiss", action="append", metavar="GAME", help=tr("stop suggesting this game"))
    f.add_argument("--accept-all", action="store_true", help=tr("mark every suggested game as Finished"))
    s = sub.add_parser("set")
    s.add_argument("name")
    s.add_argument("--status", choices=list(STATUS_WEIGHT))
    s.add_argument("--tags")
    s.add_argument("--min", type=int, dest="session_length")
    s.add_argument("--cover", help=tr("image file copied as this game's custom cover"))
    s.add_argument("--clear-cover", action="store_true", help=tr("remove the custom cover"))
    a = sub.add_parser("add")  # jeu hors Steam
    a.add_argument("name"); a.add_argument("command")
    rn = sub.add_parser("rename")  # le nom modifié résiste aux réimportations
    rn.add_argument("name"); rn.add_argument("new", help=tr('new name ("" = original name on next import)'))
    nt = sub.add_parser("note")  # note libre attachée à un jeu
    nt.add_argument("name")
    nt.add_argument("text", nargs="?", default=None, help=tr('no argument: show; "": clear the note'))
    ex = sub.add_parser("exe")  # chemin ou commande de lancement personnalisé
    ex.add_argument("name")
    ex.add_argument("command", nargs="?", default=None, help=tr('no argument: show; "": restore the default launch'))
    sub.add_parser("list")
    lg = sub.add_parser("lang")  # langue de l'interface : sans argument, affiche la langue courante
    lg.add_argument("code", nargs="?", choices=[c for c, _ in available()])
    sub.add_parser("stats")
    sub.add_parser("backfill")
    for nm in ("hide", "unhide"):
        sub.add_parser(nm).add_argument("name")
    col = sub.add_parser("col")  # collections : col <action> <nom> [extra]
    col.add_argument("action", choices=["list", "add", "rename", "del", "show", "add-game", "remove-game"])
    col.add_argument("name", nargs="?")
    col.add_argument("extra", nargs="?")
    tg = sub.add_parser("tags")
    tg.add_argument("-n", "--limit", type=int, default=100)
    tg.add_argument("--retry", action="store_true", help=tr("retry Steam / Itch / Lutris games whose fetch failed"))
    sub.add_parser("diag").add_argument("name", nargs="?", default="")
    cv = sub.add_parser("covers")
    cv.add_argument("-n", "--limit", type=int, default=0, help=tr("max games per run (default: all)"))
    cv.add_argument("--retry", action="store_true", help=tr("retry games without a cover"))
    cv.add_argument("--status", action="store_true", help=tr("cover status, no network"))
    ig = sub.add_parser("igdb")  # IGDB : couvertures de dernier recours (identifiants Twitch)
    ig.add_argument("action", choices=["login", "status", "clear", "test"])
    ig.add_argument("client_id", nargs="?")
    ig.add_argument("client_secret", nargs="?")
    ex_ = sub.add_parser("export")  # rétrospective exportable : Web (HTML + CSS), PNG, PDF
    ex_.add_argument("kind", choices=list(retro_export.KINDS))
    ex_.add_argument("format", choices=list(retro_export.FORMATS))
    ex_.add_argument("-o", "--output", help=tr("output file (default: ./ludodex-retro-<period>-<date>.<ext>)"))
    ex_.add_argument("--game", help=tr("only games whose name contains this text"))
    ex_.add_argument("--date", help=tr("any day of the period to export, YYYY-MM-DD (default: today)"))
    ex_.add_argument("--inline", action="store_true", help=tr("html: embed the CSS instead of writing a .css file"))
    ex_.add_argument("--theme", choices=["dark", "light"], help=tr("png/pdf theme (default: dark for png, light for pdf)"))
    rp = sub.add_parser("repo")  # dépôt communautaire de fichiers de succès (achievements/)
    rp.add_argument("action", choices=["list", "search", "info", "install", "installed", "update", "uninstall",
                                       "validate", "dry-run", "scan-log"])
    rp.add_argument("query", nargs="?", help=tr("game id or name (validate: YAML file)"))
    rp.add_argument("--game", help=tr("install: library game to attach the file to"))
    rp.add_argument("--log", help=tr("install: log file of that game; dry-run: the recorded log to replay"))
    rp.add_argument("--out", help=tr("scan-log: write the draft to this file instead of printing it"))
    rp.add_argument("--mod", action="store_true", help=tr("install: also download the logger mod"))
    rp.add_argument("--splits", action="store_true", help=tr("speedrun auto-splitters instead of achievements"))
    sr = sub.add_parser("speedrun")
    sr.add_argument("action", choices=["import-lss", "export-lss", "link", "loss", "trend"])
    sr.add_argument("game", help=tr("game name"))
    sr.add_argument("file", nargs="?", help=tr("LiveSplit file (.lss)"))
    sr.add_argument("--category", help=tr("category name (default: the current one)"))
    sr.add_argument("--period", choices=["day", "week", "month"], default="week")
    sv = sub.add_parser("saves", help=tr("back up and restore game saves (Ludusavi, or RetroArch files)"))
    sv.add_argument("action", choices=["backup", "list", "restore", "folder", "export", "import"])
    sv.add_argument("game", help=tr("game name (export, import: .zip file)"))
    sv.add_argument("version", nargs="?", help=tr("restore: version (see list); folder: save folder"))
    hl = sub.add_parser("hltb")  # durées HowLongToBeat (jamais récupérées sans cette commande ou le bouton des réglages)
    hl.add_argument("action", choices=["fetch", "show", "link", "set"])
    hl.add_argument("name", nargs="?", help=tr("game name"))
    hl.add_argument("id", nargs="?", type=int, help=tr("link: HowLongToBeat game id (howlongtobeat.com/game/<id>)"))
    hl.add_argument("-n", "--limit", type=int, default=30)
    hl.add_argument("--retry", action="store_true", help=tr("retry games not found recently"))
    for part in ("main", "extra", "complete"):
        hl.add_argument(f"--{part}", type=float, metavar="HOURS", help=tr("set: duration in hours"))
    c1 = sub.add_parser("cover")  # forcer l'id SteamGridDB d'un jeu (quand la recherche par nom échoue)
    c1.add_argument("name"); c1.add_argument("sgdb_id", type=int)
    tk = sub.add_parser("tracker")  # succès définis par l'utilisateur, détectés dans les logs d'un jeu moddé
    tk.add_argument("action", choices=["list", "attach", "status", "scan", "clear", "reset"])
    tk.add_argument("name", nargs="?", help=tr("game name"))
    tk.add_argument("yaml", nargs="?", help=tr("achievements file (YAML)"))
    tk.add_argument("log", nargs="?", help=tr("game log file"))
    ra = sub.add_parser("ra")  # synchronisation du compte RetroAchievements (API Web)
    ra.add_argument("action", choices=["login", "status", "sync", "show", "link", "games"])
    ra.add_argument("name", nargs="?", help=tr("game name (login: username)"))
    ra.add_argument("key", nargs="?", help=tr("login: Web API key"))
    ra.add_argument("--game", type=int, help=tr("RetroAchievements game id (link)"))
    args = ap.parse_args()
    if args.cmd != "import":
        auto_tidy(con)
    if args.cmd == "import":
        import_all(con)
    elif args.cmd == "pick":
        moods = [m.strip() for v in (args.mood or []) for m in v.split(",") if m.strip()]
        names = [n.strip() for v in (args.collection or []) for n in v.split(",") if n.strip()]
        cids = [find_collection(con, n)["id"] for n in names] or None
        excl = set(excluded_tags(con))
        excl.update(t.strip() for v in (args.exclude or []) for t in v.split(",") if t.strip())
        pick(con, args.time, moods or None, cids, args.mood_mode, sorted(excl),
             round(args.finish_in * 60) if args.finish_in is not None else None, args.chase_achievements)
    elif args.cmd == "finish":
        from . import finish
        todo = finish.pending(con)
        if args.accept_all:
            args.accept = [t["name"] for t in todo]
        for name in args.accept or []:
            g = find(con, name)
            finish.accept(con, g["id"])
            print(tr("{game} marked as Finished", game=g["name"]))
        for name in args.dismiss or []:
            g = find(con, name)
            finish.dismiss(con, g["id"])
            print(tr("{game}: no longer suggested", game=g["name"]))
        if not (args.accept or args.dismiss):
            for t in todo:
                print(f"{t['name']}: {t['text']}")
            if not todo:
                print(tr("Nothing to suggest."))
    elif args.cmd == "set":
        g = find(con, args.name)
        for col in ("status", "tags", "session_length"):
            if getattr(args, col) is not None:
                con.execute(f"UPDATE games SET {col}=? WHERE id=?", (getattr(args, col), g["id"]))
        con.commit()
        if args.cover:
            try:
                set_custom_cover(con, g["id"], args.cover)
            except OSError as e:
                raise SystemExit(tr("cannot read {path}: {e}", path=args.cover, e=e))
        if args.clear_cover:
            clear_custom_cover(con, g["id"])
        print("OK:", g["name"])
    elif args.cmd == "add":
        try:
            _, missing = add_custom(con, args.name, args.command)
        except ValueError as e:
            raise SystemExit(tr("invalid command: {e}", e=e))
        print("OK:", args.name, tr("(warning, not found: {cmd})", cmd=missing) if missing else "")
    elif args.cmd == "rename":
        g = find(con, args.name)
        new = args.new.strip()
        if new:
            con.execute("UPDATE games SET name=?, name_locked=1 WHERE id=?", (new, g["id"]))
        else:
            con.execute("UPDATE games SET name_locked=0 WHERE id=?", (g["id"],))
        con.commit()
        print("OK:", new or tr("{name} (original name restored on next import)", name=g["name"]))
    elif args.cmd == "note":
        g = find(con, args.name)
        if args.text is None:
            print(get_note(con, g["id"]))
        else:
            set_note(con, g["id"], args.text)
            print("OK:", g["name"] if args.text.strip() else tr("note cleared"))
    elif args.cmd == "exe":
        g = find(con, args.name)
        if args.command is None:
            print(launch_text(g))
        elif not args.command.strip():
            if g["ext_id"].startswith("custom:"):
                raise SystemExit(tr("manually added game: a command is required"))
            set_launch_override(con, g["id"], "")
            print(tr("default launch restored:"), launch_text(con.execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()))
        else:
            try:
                missing = check_command(args.command)
            except ValueError as e:
                raise SystemExit(tr("invalid command: {e}", e=e))
            set_launch_override(con, g["id"], args.command)
            print("OK:", args.command, tr("(warning, not found: {cmd})", cmd=missing) if missing else "")
    elif args.cmd in ("hide", "unhide"):
        g = find(con, args.name)
        con.execute("UPDATE games SET hidden=? WHERE id=?", (int(args.cmd == "hide"), g["id"]))
        con.commit()
        print(tr("hidden: " if args.cmd == "hide" else "unhidden: ") + g["name"])
    elif args.cmd == "covers" and args.status:
        print(tr("API key: {state} | folder: {folder}",
                                  state=tr("present") if sgdb_key() else tr("MISSING"), folder=covers_dir()))
        print(tr("IGDB (fallback): {state}", state=tr("present") if igdb_configured() else tr("MISSING")))
        for g in con.execute("SELECT * FROM games WHERE removed=0"
                             + ((" AND " + source_cond(con)) if source_cond(con) else "")
                             + " ORDER BY source, name"):
            f = cover_file(g)
            fetched = datetime.datetime.fromtimestamp(g["cover_fetched"]).strftime("%Y-%m-%d") if g["cover_fetched"] else tr("never")
            state = (tr("{name} ({kb} KB)", name=f.name, kb=f.stat().st_size // 1024) if f
                     else tr("file missing") if g["cover_path"] else tr("none"))
            print(tr("[{source}] {name}: {state} | attempt: {fetched} | SGDB id: {sgdb}",
                  source=g["source"], name=g["name"], state=state, fetched=fetched, sgdb=g["sgdb_id"] or "-"))
    elif args.cmd == "covers":
        if args.retry:  # sans clé, le CDN de Steam s'en charge quand même
            con.execute("UPDATE games SET cover_fetched=0 WHERE cover_path=''"
                        + (" OR cover_src != 'sgdb'" if sgdb_key() else ""))
            con.commit()
        print(tr("{n} cover(s) fetched", n=fetch_missing_covers(con, args.limit if args.limit > 0 else -1, progress=print)))
    elif args.cmd == "export":
        now = None
        if args.date:
            try:
                now = datetime.datetime.strptime(args.date, "%Y-%m-%d").replace(hour=12).timestamp()
            except ValueError:
                raise SystemExit(tr("invalid date: {d} (YYYY-MM-DD)", d=args.date))
        out = args.output or retro_export.filename(args.kind, now, args.format) + "." + args.format
        for path in retro_export.export(con, args.kind, args.format, out, now=now, game=args.game,
                                        inline=args.inline, theme=args.theme):
            print(path)
    elif args.cmd == "saves":
        _saves(con, args)
    elif args.cmd == "speedrun":
        _speedrun(con, args)
    elif args.cmd == "logger":
        _logger(args)
    elif args.cmd == "repo" and args.action in ("dry-run", "scan-log"):
        _authoring(args)
    elif args.cmd == "repo":
        _repo(con, args)
    elif args.cmd == "hltb":
        if args.action == "fetch":
            print(tr("{n} game(s) matched on HowLongToBeat",
                     n=hltb.fetch_missing(con, args.limit, progress=print, retry=args.retry)))
        else:
            if not args.name:
                raise SystemExit(tr("game name required"))
            g = find(con, args.name)
            if args.action == "link":
                if not args.id:
                    raise SystemExit(tr("usage: hltb link <game> <hltb_id>"))
                try:
                    ok = hltb.link(con, g["id"], args.id)
                except (hltb.HltbError, urllib.error.URLError, OSError) as e:
                    raise SystemExit(f"! {e}")
                print("OK:" if ok else tr("no such HowLongToBeat game:"), g["name"])
            elif args.action == "set":
                hltb.set_manual(con, g["id"], args.main, args.extra, args.complete)
                print("OK:", g["name"])
            g = con.execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
            print(f"{g['name']}: " + (hltb.summary(g) or tr("no HowLongToBeat data")))
    elif args.cmd == "igdb":
        if args.action == "login":
            if not (args.client_id and args.client_secret):
                raise SystemExit(tr("usage: igdb login <client_id> <client_secret>"))
            save_igdb_credentials(args.client_id, args.client_secret)
            print(tr("IGDB credentials saved"))
        elif args.action == "clear":
            save_igdb_credentials("", "")
            print(tr("IGDB credentials removed"))
        elif args.action == "test":
            try:
                igdb_token(force=True)
            except (IgdbAuthError, urllib.error.URLError, OSError) as e:
                raise SystemExit(f"! {e}")
            print(tr("IGDB: connection OK"))
        else:
            print(tr("IGDB (fallback): {state}", state=tr("present") if igdb_credentials()[0] else tr("MISSING")))
    elif args.cmd == "cover":
        if not sgdb_key():
            raise SystemExit(tr("No API key: set STEAMGRIDDB_API_KEY."))
        g = find(con, args.name)
        con.execute("UPDATE games SET sgdb_id=? WHERE id=?", (args.sgdb_id, g["id"]))
        g = con.execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
        try:
            print(tr("cover fetched") if fetch_cover(con, g) else tr("no cover found for this id"))
        except (SgdbAuthError, urllib.error.URLError, OSError) as e:
            print(f"! {e}")
    elif args.cmd == "diag":
        diagnose(con, args.name)
    elif args.cmd == "tags":
        if args.retry:
            con.execute("UPDATE games SET tags_fetched=0 WHERE store_tags='' AND source IN ('steam', 'itch', 'lutris')")
            con.commit()
        fetch_gog_links(con, progress=print)
        print(tr("{n} game(s) tagged", n=fetch_missing_tags(con, args.limit, progress=print)))
        fetch_missing_early_access(con, args.limit, progress=print)
    elif args.cmd == "backfill":
        added, nfiles, nlines = backfill_steam_logs(con)
        print(tr("{files} log file(s), {lines} launch(es) recognised, {added} day(s) added",
                  files=nfiles, lines=nlines, added=added))
        if not nlines:
            print(tr("Nothing recognised. Check: grep -h 'adding PID' ~/.local/share/Steam/logs/*.txt | head"))
    elif args.cmd == "stats":
        refresh_stats(con)
        print(week_text(con))
        print()
        print(month_text(con))
        print()
        print(year_text(con))
        for g in con.execute("SELECT id, name, playtime_min FROM games WHERE playtime_min > 0"
                             + ((" AND " + source_cond(con)) if source_cond(con) else "")
                             + " ORDER BY playtime_min DESC LIMIT 15"):
            print(f"{fmt_minutes(g['playtime_min']):>8}  {g['name']}")
    elif args.cmd == "lang":
        if args.code:
            save_lang(con, args.code)
        print(tr("language: {code}", code=get_lang()))
    elif args.cmd == "col":
        if args.action == "list":
            cols = list_collections(con, include_disabled=True)
            if not cols:
                print(tr("no collections"))
            for c in cols:
                print(f"{c['n']:>3}  {c['name']}" + (tr("  (auto)") if c["kind"] == "auto" else ""))
        elif args.action == "add":
            if not args.name:
                raise SystemExit(tr("collection name required"))
            try:
                add_collection(con, args.name)
            except ValueError as e:
                raise SystemExit(str(e))
            print("OK:", args.name)
        elif args.action == "rename":
            if not (args.name and args.extra):
                raise SystemExit(tr("collection name and new name required"))
            c = find_collection(con, args.name)
            try:
                rename_collection(con, c["id"], args.extra)
            except ValueError as e:
                raise SystemExit(str(e))
            print("OK:", args.extra)
        elif args.action == "del":
            c = find_collection(con, args.name)
            try:
                delete_collection(con, c["id"])
            except ValueError as e:
                raise SystemExit(str(e))
            print(tr("deleted: ") + c["name"])
        elif args.action == "show":
            c = find_collection(con, args.name)
            ids = collection_game_ids(con, c["id"])
            for g in sorted((r for r in con.execute("SELECT * FROM games") if r["id"] in ids),
                            key=lambda r: r["name"].casefold()):
                print(f"{g['status']:<10} {g['name']}")
        elif args.action in ("add-game", "remove-game"):
            if not (args.name and args.extra):
                raise SystemExit(tr("collection name and game name required"))
            c = find_collection(con, args.name)
            g = find(con, args.extra)
            try:
                if args.action == "add-game":
                    add_game_to_collection(con, c["id"], g["id"])
                else:
                    remove_game_from_collection(con, c["id"], g["id"])
            except ValueError as e:
                raise SystemExit(str(e))
            print(tr("added to “{col}”: {game}", col=c["name"], game=g["name"]) if args.action == "add-game"
                  else tr("removed from “{col}”: {game}", col=c["name"], game=g["name"]))
    elif args.cmd == "list":
        q = "SELECT * FROM games WHERE removed=0" + ((" AND " + source_cond(con)) if source_cond(con) else "")
        for g in con.execute(q + " ORDER BY status, name"):
            print(f"{g['status']:<10} {g['name']:<40} {g['tags']}  ({g['session_length']} min)")
    elif args.cmd == "tracker":
        if args.action == "list":
            games = tracked_games(con)
            if not games:
                print(tr("no tracker configured"))
            for gid, name, yaml_path, log_path in games:
                try:
                    state = scan(con, gid)
                    print(f"{name}: {sum(1 for a in state if a['done'])}/{len(state)}")
                except (ValueError, FileNotFoundError) as e:
                    print(f"{name}: {e}")
        else:
            if not args.name:
                raise SystemExit(tr("game name required"))
            g = find(con, args.name)
            if args.action == "attach":
                if not (args.yaml and args.log):
                    raise SystemExit(tr("usage: tracker attach <game> <yaml> <log>"))
                set_tracker(con, g["id"], args.yaml, args.log)
                print("OK:", g["name"])
            elif args.action == "clear":
                clear_tracker(con, g["id"])
                print(tr("tracker removed for {name}", name=g["name"]))
            elif args.action == "reset":
                reset(con, g["id"])
                print(tr("progress reset for {name}", name=g["name"]))
            else:  # status / scan
                if tracker_paths(con, g["id"]) is None:
                    raise SystemExit(tr("no tracker configured for {name}", name=g["name"]))
                prev = {r["ach_id"] for r in con.execute(
                    "SELECT ach_id FROM achievements WHERE game_id=? AND unlocked_at>0", (g["id"],))}
                try:
                    state = scan(con, g["id"])
                except FileNotFoundError as e:
                    raise SystemExit(tr("log file missing: {path}", path=e.filename))
                except ValueError as e:
                    raise SystemExit(tr("invalid achievements file: {e}", e=e))
                unlocked = sum(1 for a in state if a["done"])
                if args.action == "status":
                    for a in state:
                        if a["done"]:
                            date = datetime.datetime.fromtimestamp(a["unlocked_at"]).strftime("%d/%m/%Y")
                            print(f"✓ {a['name']} · {date}")
                        elif a["hidden"] and not show_hidden(con):
                            # réglage global « Reveal hidden achievements » (UI réglages → Succès)
                            print(f"· {tr('Hidden achievement')}")
                        elif a["target"] > 1:
                            print(f"· {a['name']} ({a['progress']}/{a['target']})")
                        else:
                            print(f"· {a['name']}")
                else:  # scan
                    new = [a for a in state if a["done"] and a["id"] not in prev]
                    if new:
                        print(tr("{n} new achievement(s) unlocked", n=len(new)))
                    for a in new:
                        print(f"✓ {a['name']}")
                    if not new:
                        print(tr("scan: nothing new"))
                    print(tr("{u}/{t} unlocked", u=unlocked, t=len(state)))
    elif args.cmd == "ra":
        if args.action == "login":
            if not (args.name and args.key):
                raise SystemExit(tr("usage: ra login <username> <api_key>"))
            set_ra_credentials(con, args.name, args.key)
            print(tr("RetroAchievements account saved: {user}", user=args.name))
        elif args.action == "status":
            print(tr("RetroAchievements: {state} | API key: {key} | {n} linked game(s)",
                     state=ra_user(con) or tr("not configured"),
                     key=tr("present") if ra_key(con) else tr("MISSING"),
                     n=len(ra_linked_games(con))))
        elif args.action == "sync":
            try:
                n = sync_account(con)
            except RaError as e:
                raise SystemExit(str(e))
            print(tr("{n} game(s) linked to RetroAchievements", n=n))
        elif args.action == "games":
            try:
                games = account_games(con)
            except RaError as e:
                raise SystemExit(str(e))
            print(tr("{n} game(s) on RetroAchievements", n=len(games)))
            for g in games[:30]:
                print(f"- {g['title']} ({g['console']})")
        else:  # show / link
            if not args.name:
                raise SystemExit(tr("game name required"))
            g = find(con, args.name)
            if args.action == "link":
                if not args.game:
                    raise SystemExit(tr("usage: ra link <game> --game <ra_game_id>"))
                link(con, g["id"], args.game, g["name"])
                print("OK:", g["name"])
            else:
                try:
                    n = sync_game(con, g["id"])
                except RaError as e:
                    raise SystemExit(str(e))
                print(tr("{name}: {n} RetroAchievements", name=g["name"], n=n))
                for a in ra_achievements(con, g["id"]):
                    mark = "✓" if a["earned_at"] else "·"
                    date = datetime.datetime.fromtimestamp(a["earned_at"]).strftime("%d/%m/%Y") if a["earned_at"] else ""
                    print(f"{mark} {a['title']} ({a['points']})" + (f" · {date}" if date else ""))


if __name__ == "__main__":
    main()
