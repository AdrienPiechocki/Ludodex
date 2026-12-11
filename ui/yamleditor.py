"""yamleditor.py — éditeur de fichiers YAML (succès ou auto-splitter) dans une fenêtre.

Contrôle le texte pendant la frappe (même validation que le chargement du jeu), le rejoue à sec sur un log
enregistré (rien n'est écrit en base) et, à partir d'un log, propose un brouillon de règles. Voir
`core/authoring.py` : toute la logique y est, ce fichier ne fait que l'afficher."""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from core import authoring
from i18n import tr

KINDS = ("achievements", "splits")


def _background(work, done):
    """`work()` hors du fil principal, `done(résultat)` dans le fil principal (erreurs : `done(exception)`)."""
    def run():
        try:
            out = work()
        except Exception as e:                    # noqa: BLE001 — présenté à l'utilisateur
            out = e
        GLib.idle_add(lambda: done(out) and False)
    threading.Thread(target=run, daemon=True).start()


def choose_log(parent, done, title=None):
    """Sélecteur de fichier de log : `done(chemin)`."""
    dlg = Gtk.FileDialog(title=title or tr("Choose a log file"))

    def picked(d, res):
        try:
            f = d.open_finish(res)
        except GLib.Error:
            return
        if f is not None and f.get_path():
            done(f.get_path())
    dlg.open(parent, None, picked)


def open_editor(parent, title, text, kind, on_save, log_path="", game_name=""):
    """Ouvre l'éditeur. `kind` : « achievements » ou « splits » ; `on_save(texte)` reçoit un texte VALIDE ;
    `log_path` : log déjà attaché au jeu (bouton « Tester sur le log du jeu »)."""
    assert kind in KINDS
    check = authoring.check_achievements if kind == "achievements" else authoring.check_preset
    dlg = Adw.Dialog(content_width=900, content_height=720, title=title)
    view = Gtk.TextView(monospace=True, top_margin=8, bottom_margin=8, left_margin=10, right_margin=10,
                        wrap_mode=Gtk.WrapMode.NONE, accepts_tab=False)
    view.get_buffer().set_text(text)
    status = Gtk.Label(xalign=0, wrap=True, selectable=True)
    report = Gtk.TextView(monospace=True, editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                          top_margin=6, bottom_margin=6, left_margin=10, right_margin=10)
    save = Gtk.Button(label=tr("Save"), css_classes=["suggested-action"])
    state = {"ok": False, "timer": 0, "busy": False}

    def current():
        b = view.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), True)

    def show(lines):
        report.get_buffer().set_text("\n".join(lines))

    def validate():
        state["timer"] = 0
        res = check(current())
        state["ok"] = res["ok"]
        save.set_sensitive(res["ok"])
        if res["ok"]:
            n = len(res["defs"]) if kind == "achievements" else len(res["preset"]["splits"])
            status.set_label("✓ " + (tr("{n} achievement(s)", n=n) if kind == "achievements"
                                     else tr("{n} splits", n=n))
                             + ("  ⚠ " + " · ".join(res["warnings"][:3]) if res["warnings"] else ""))
            status.remove_css_class("error")
            status.add_css_class("success")
        else:
            status.set_label("✗ " + res["error"])
            status.remove_css_class("success")
            status.add_css_class("error")
        return False

    def changed(_b):
        if state["timer"]:
            GLib.source_remove(state["timer"])
        state["timer"] = GLib.timeout_add(350, validate)
    view.get_buffer().connect("changed", changed)

    # -- test à sec
    def test_on(path):
        if state["busy"]:
            return
        state["busy"] = True
        show([tr("Replaying {path}…", path=path)])
        text_now = current()
        run = authoring.dry_run_achievements if kind == "achievements" else authoring.dry_run_splits

        def work():
            return authoring.summary(run(text_now, authoring.read_lines(path)))

        def done(out):
            state["busy"] = False
            show([tr("Failed: {e}", e=out)] if isinstance(out, Exception) else out)
        _background(work, done)

    # -- assistant : brouillon à partir d'un log
    def scan_on(path):
        if state["busy"]:
            return
        state["busy"] = True
        show([tr("Reading {path}…", path=path)])

        def work():
            lines = authoring.read_lines(path)
            if kind == "achievements":
                return authoring.to_yaml(authoring.suggest_achievements(lines), game_name or "My game"), len(lines)
            return authoring.splits_to_yaml(authoring.suggest_splits(lines), game_name=game_name or "My game"), len(lines)

        def done(out):
            state["busy"] = False
            if isinstance(out, Exception):
                show([tr("Failed: {e}", e=out)])
                return
            draft, n = out
            if current().strip():
                # on n'écrase pas le travail en cours : le brouillon est ajouté à la suite, en commentaire
                b = view.get_buffer()
                b.insert(b.get_end_iter(), "\n# " + tr("Draft from the log (review it, then merge by hand):") + "\n"
                         + "\n".join("# " + ln for ln in draft.splitlines()) + "\n")
            else:
                view.get_buffer().set_text(draft)
            show([tr("Draft written from {n} log lines. Names and thresholds are guesses: read them.", n=n)])
            validate()
        _background(work, done)

    def button(label, cb, tip=""):
        b = Gtk.Button(label=label, tooltip_text=tip)
        b.connect("clicked", cb)
        return b

    tools = Gtk.Box(spacing=6, margin_start=12, margin_end=12)
    if log_path:
        tools.append(button(tr("Test on the game's log"), lambda *_: test_on(log_path),
                            tr("Replay the file on the log already attached, without saving anything")))
    tools.append(button(tr("Test on a log…"), lambda *_: choose_log(dlg.get_root() or parent, test_on),
                        tr("Replay the file on a recorded log: which lines unlock what")))
    tools.append(button(tr("Draft from a log…"), lambda *_: choose_log(dlg.get_root() or parent, scan_on),
                        tr("Read a log and propose rules for the events that come back")))

    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6, margin_bottom=12)
    paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True, position=430)
    paned.set_start_child(Gtk.ScrolledWindow(child=view, vexpand=True, css_classes=["card"],
                                             margin_start=12, margin_end=12))
    paned.set_end_child(Gtk.ScrolledWindow(child=report, vexpand=True, css_classes=["card"],
                                           margin_start=12, margin_end=12, margin_top=6))
    status.set_margin_start(12)
    status.set_margin_end(12)
    body.append(status)
    body.append(paned)
    body.append(tools)

    def do_save(*_):
        validate()
        if state["ok"]:
            on_save(current())
            dlg.close()
    save.connect("clicked", do_save)
    header = Adw.HeaderBar()
    header.pack_end(save)
    tv = Adw.ToolbarView(content=body)
    tv.add_top_bar(header)
    dlg.set_child(tv)
    validate()
    dlg.present(parent)
    return dlg


def open_report(parent, title, lines):
    """Petite fenêtre qui affiche un résultat de test à sec (texte)."""
    dlg = Adw.Dialog(content_width=700, content_height=520, title=title)
    view = Gtk.TextView(monospace=True, editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                        top_margin=8, bottom_margin=8, left_margin=10, right_margin=10)
    view.get_buffer().set_text("\n".join(lines))
    tv = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=view))
    tv.add_top_bar(Adw.HeaderBar())
    dlg.set_child(tv)
    dlg.present(parent)
    return dlg



def open_logger_wizard(parent, game_name="", on_done=None):
    """Assistant « Nouveau mod de log » : moteur + événements → squelette du mod et fichier de succès assorti
    (`core/logger_scaffold.py`). `on_done(dossier)` est appelé après l'écriture."""
    import pathlib
    from core import logger_scaffold as S
    from core.platform import data_dir
    from core.rules import slug

    dlg = Adw.Dialog(content_width=620, content_height=640, title=tr("New logging mod"))
    page = Adw.PreferencesPage()
    intro = Adw.PreferencesGroup(description=tr(
        "A logging mod writes one line per game event to a text file that Ludodex reads. This writes the mod's "
        "skeleton, one function per event, and a matching achievements file. You then call each function where the "
        "event happens in the game."))
    page.add(intro)
    grp = Adw.PreferencesGroup()
    page.add(grp)
    name = Adw.EntryRow(title=tr("Game"), text=game_name)
    engines = list(S.ENGINES)
    engine = Adw.ComboRow(title=tr("Engine"), model=Gtk.StringList.new([S.ENGINES[k][0] for k in engines]))
    dest = Adw.EntryRow(title=tr("Destination folder"))
    for r in (name, engine, dest):
        grp.add(r)
    ev_grp = Adw.PreferencesGroup(title=tr("Events"), description=tr(
        "One per line: KEY: detail, detail — capitals for the key, e.g. BOSS DEFEATED: name, hp"))
    page.add(ev_grp)
    events = Gtk.TextView(monospace=True, top_margin=8, bottom_margin=8, left_margin=10, right_margin=10,
                          wrap_mode=Gtk.WrapMode.NONE)
    events.get_buffer().set_text("BOSS DEFEATED: name\nLEVEL UP: level\nGAME SAVED")
    scroll = Gtk.ScrolledWindow(child=events, min_content_height=150, css_classes=["card"])
    ev_grp.add(scroll)
    status = Gtk.Label(xalign=0, wrap=True, selectable=True, css_classes=["dim-label"])
    create = Gtk.Button(label=tr("Create"), css_classes=["suggested-action"], halign=Gtk.Align.END)
    foot = Adw.PreferencesGroup()
    foot.add(status)
    foot.add(create)
    page.add(foot)

    def default_dest(*_):
        if not dest.get_text() or dest.get_text().startswith(str(data_dir() / "logger-mods")):
            dest.set_text(str(data_dir() / "logger-mods" / (slug(name.get_text()) or "my-game")))
    name.connect("changed", default_dest)
    default_dest()

    def make(_b):
        buf = events.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        try:
            files = S.generate(engines[engine.get_selected()], name.get_text(), text, dest.get_text())
        except (S.ScaffoldError, OSError) as e:
            status.set_text(str(e))
            status.add_css_class("error")
            return
        folder = pathlib.Path(dest.get_text()).expanduser()
        status.remove_css_class("error")
        status.set_text(tr("{n} files written in {folder}", n=len(files), folder=str(folder)))
        if on_done:
            on_done(folder)
        try:
            Gtk.FileLauncher.new(Gio.File.new_for_path(str(folder))).launch(parent, None, None, None)
        except Exception:                          # noqa: BLE001 — ouvrir le dossier est un plus
            pass
    create.connect("clicked", make)
    view = Adw.ToolbarView(content=page)
    view.add_top_bar(Adw.HeaderBar())
    dlg.set_child(view)
    dlg.present(parent)
