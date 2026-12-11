"""speedrun.py — page « Speedrun » : les splits et l'auto-splitter de chaque jeu, et les statistiques
de ses runs. Le chronomètre, lui, est le widget Speedrun de l'overlay."""
import datetime
import os
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

import picker as P
from core import authoring
from core import live as LIVE
from core import livesplit as LSS
from core import speedrun as SR
from core import speedrun_backup as BACKUP
from core import speedrun_com as SC
from core import speedrun_web as WEB
from core import splits_repo as REPO
from i18n import tr

from . import yamleditor as YE

ICON = "ludodex-stopwatch-symbolic"
HISTORY_ROWS = 30


class SpeedrunMixin:

    # ---------- page : liste des jeux + détail ----------
    def _build_speedrun_page(self):
        self.sr_game_id = None
        self._sr_sig = None

        self.sr_search = Gtk.SearchEntry(margin_start=6, margin_end=6, margin_bottom=6)
        if hasattr(self.sr_search, "set_placeholder_text"):  # GTK >= 4.10
            self.sr_search.set_placeholder_text(tr("Search games…"))
        self.sr_search.connect("search-changed", lambda *_: self._fill_sr_games())
        self.sr_only = Gtk.ToggleButton(icon_name=ICON, active=bool(SR.games_with_runs(self.con)),
                                        tooltip_text=tr("Only games with splits"), valign=Gtk.Align.CENTER)
        self.sr_only.connect("toggled", lambda *_: self._on_sr_filter_changed())
        self.sr_installed = Gtk.ToggleButton(icon_name="drive-harddisk-symbolic",
                                             active=P.get_setting(self.con, "speedrun_only_installed") == "1",
                                             tooltip_text=tr("Only installed games"), valign=Gtk.Align.CENTER)
        self.sr_installed.connect("toggled", self._on_sr_installed_toggled)
        head = Gtk.Box(spacing=6, margin_top=8, margin_bottom=6, margin_start=12, margin_end=6)
        head.append(Gtk.Label(label=tr("Speedrun"), xalign=0, hexpand=True, css_classes=["heading"]))
        head.append(self.sr_installed)
        head.append(self.sr_only)
        head.append(self._sr_share_button())
        self.sr_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["navigation-sidebar"])
        self.sr_list.connect("row-selected", self._on_sr_game)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left.append(head)
        left.append(self.sr_search)
        left.append(Gtk.ScrolledWindow(child=self.sr_list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

        empty = Adw.StatusPage(icon_name=ICON, vexpand=True, title=tr("Speedrun"),
                               description=tr("Pick a game on the left to define its splits and see your runs. "
                                              "The timer is the Speedrun widget of the in-game overlay."))
        self.sr_detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                                 margin_top=12, margin_bottom=18, margin_start=12, margin_end=12)
        self.sr_scroll = Gtk.ScrolledWindow(child=Adw.Clamp(maximum_size=900, child=self.sr_detail),
                                            hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.sr_right = Gtk.Stack()
        self.sr_right.add_named(empty, "empty")
        self.sr_right.add_named(self.sr_scroll, "detail")

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_start_child(left)
        paned.set_end_child(self.sr_right)
        paned.set_resize_start_child(False)
        paned.set_shrink_start_child(False)
        paned.set_position(260)
        self._fill_sr_games()
        return paned

    def _sr_share_button(self):
        """Menu : exporter ou importer les statistiques de tous les jeux."""
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for label, cb in ((tr("Export stats (.zip)…"), self._on_sr_export_zip),
                          (tr("Import stats (.zip)…"), self._on_sr_import_zip),
                          (tr("Export as a web page…"), self._on_sr_export_web)):
            b = Gtk.Button(child=Gtk.Label(label=label, xalign=0), css_classes=["flat"])
            b.connect("clicked", lambda _b, cb=cb: (pop.popdown(), cb()))
            box.append(b)
        pop.set_child(box)
        return Gtk.MenuButton(icon_name="view-more-symbolic", popover=pop, css_classes=["flat"],
                              tooltip_text=tr("Export and import"), valign=Gtk.Align.CENTER)

    def _sr_games(self):
        with_runs = SR.games_with_runs(self.con)
        q = self.sr_search.get_text().strip().casefold()
        only, installed = self.sr_only.get_active(), self.sr_installed.get_active()
        rows = self.con.execute("SELECT id, name, hidden, installed FROM games ORDER BY name COLLATE NOCASE").fetchall()
        # le jeu affiché reste dans la liste même hors filtres (ouvert depuis sa fiche) ;
        # activer un filtre qui l'écarte le désélectionne (_on_sr_filter_changed)
        return [(g, g["id"] in with_runs) for g in rows
                if (g["id"] == self.sr_game_id or self._sr_passes(g, with_runs, only, installed))
                and (not q or q in g["name"].casefold())]

    @staticmethod
    def _sr_passes(g, with_runs, only, installed):
        return bool((g["id"] in with_runs or (not only and not g["hidden"]))
                    and (g["installed"] or not installed))

    def _on_sr_filter_changed(self):
        if self.sr_game_id is not None:
            g = self.con.execute("SELECT id, hidden, installed FROM games WHERE id=?",
                                 (self.sr_game_id,)).fetchone()
            if g is None or not self._sr_passes(g, SR.games_with_runs(self.con), self.sr_only.get_active(),
                                                self.sr_installed.get_active()):
                self.sr_game_id = None
                self.sr_right.set_visible_child_name("empty")
        self._fill_sr_games()

    def _on_sr_installed_toggled(self, btn):
        P.set_setting(self.con, "speedrun_only_installed", "1" if btn.get_active() else "0")
        self._on_sr_filter_changed()

    def _fill_sr_games(self):
        while (child := self.sr_list.get_first_child()) is not None:
            self.sr_list.remove(child)
        selected = None
        for g, has in self._sr_games():
            row = Adw.ActionRow(title=GLib.markup_escape_text(g["name"]))
            row._gid = g["id"]
            if has:
                row.add_suffix(Gtk.Image(icon_name=ICON, css_classes=["accent"]))
            self.sr_list.append(row)
            if g["id"] == self.sr_game_id:
                selected = row
        if selected is not None:
            self.sr_list.select_row(selected)

    def _on_sr_game(self, _lb, row):
        if row is not None and row._gid != self.sr_game_id:
            self._show_sr_game(row._gid)

    def _goto_speedrun_game(self, gid, win=None):
        """Depuis la fiche d'un jeu : ouvre la page Speedrun sur ce jeu."""
        if win is not None:
            win.close()
        self.sr_search.set_text("")
        self.stack.set_visible_child_name("speedrun")
        self._show_sr_game(gid)
        self._fill_sr_games()

    def _refresh_speedrun(self):
        """À l'ouverture de la page et au retour sur la fenêtre : des runs ont pu être faits en jeu.
        Rien n'est reconstruit si la base n'a pas bougé (la saisie en cours reste en place)."""
        self._fill_sr_games()
        if self.sr_game_id is not None and self._sr_signature() != self._sr_sig:
            self._show_sr_game(self.sr_game_id)

    def _sr_signature(self):
        gid = self.sr_game_id
        return tuple(tuple(tuple(r) for r in self.con.execute(
            f"SELECT * FROM {table} WHERE game_id=? ORDER BY rowid", (gid,)))
            for table in ("speedrun_categories", "speedrun_segments", "speedrun_runs"))

    # ---------- détail d'un jeu ----------
    def _show_sr_game(self, gid):
        keep = self.sr_scroll.get_vadjustment().get_value() if gid == self.sr_game_id else 0
        self.sr_game_id = gid
        g = self.con.execute("SELECT name FROM games WHERE id=?", (gid,)).fetchone()
        while (child := self.sr_detail.get_first_child()) is not None:
            self.sr_detail.remove(child)
        if g is None:
            self.sr_game_id = None
            self.sr_right.set_visible_child_name("empty")
            return
        self.sr_right.set_visible_child_name("detail")
        self.sr_detail.append(Gtk.Label(label=g["name"], xalign=0, wrap=True, css_classes=["title-2"]))
        cat = SR.current_category(self.con, gid)
        if cat is None:
            self.sr_detail.append(self._sr_no_category())
        else:
            self.sr_detail.append(self._sr_category_bar(cat))
            st = SR.stats(self.con, cat["id"])
            self.sr_detail.append(self._sr_tiles(st))
            self.sr_detail.append(self._sr_timing_group(cat, st))
            self.sr_detail.append(self._sr_splits_group(cat, st))
            self.sr_detail.append(self._sr_auto_group(cat))
            self._sr_history(cat, st)
            self._sr_analysis(cat, st)
        self._sr_sig = self._sr_signature()
        if keep:
            GLib.idle_add(lambda: self.sr_scroll.get_vadjustment().set_value(keep) and False)

    def _sr_reload(self):
        if self.sr_game_id is not None:
            self._show_sr_game(self.sr_game_id)
        self._fill_sr_games()

    def _sr_no_category(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=24)
        box.append(Gtk.Label(label=tr("No speedrun for this game yet."), css_classes=["dim-label"]))
        new = Gtk.Button(label=tr("New category"), halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        new.connect("clicked", self._on_sr_new)
        comm = Gtk.Button(label=tr("Community auto-splitters…"), halign=Gtk.Align.CENTER, css_classes=["pill"])
        comm.connect("clicked", self._on_sr_community)
        imp = Gtk.Button(label=tr("Import an auto-splitter…"), halign=Gtk.Align.CENTER, css_classes=["pill"])
        imp.connect("clicked", self._on_sr_import)
        box.append(new)
        box.append(comm)
        box.append(imp)
        return box

    def _sr_category_bar(self, cat):
        cats = SR.categories(self.con, self.sr_game_id)
        ids = [c["id"] for c in cats]
        dd = Gtk.DropDown.new_from_strings([c["name"] for c in cats])
        dd.set_selected(ids.index(cat["id"]))
        dd.set_tooltip_text(tr("Category (also the one the overlay times)"))

        def picked(w, _p):
            SR.set_current(self.con, self.sr_game_id, ids[w.get_selected()])
            GLib.idle_add(lambda: self._sr_reload() and False)
        dd.connect("notify::selected", picked)
        bar = Gtk.Box(spacing=6)
        bar.append(dd)
        for icon, tip, cb in (("list-add-symbolic", tr("New category"), self._on_sr_new),
                              ("document-edit-symbolic", tr("Rename category"), self._on_sr_rename),
                              ("user-trash-symbolic", tr("Delete category"), self._on_sr_delete),
                              ("document-open-symbolic", tr("Import an auto-splitter…"), self._on_sr_import),
                              ("system-users-symbolic", tr("Community auto-splitters…"), self._on_sr_community)):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat"])
            b.connect("clicked", cb)
            bar.append(b)
        bar.append(self._sr_more_menu(cat))
        return bar

    def _sr_more_menu(self, cat):
        """Menu de la catégorie : éditeur YAML, test sur un log, LiveSplit."""
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for label, cb in ((tr("Edit as YAML…"), self._on_sr_edit_yaml),
                          (tr("Test the auto-splitter on a log…"), self._on_sr_test_log),
                          (tr("Import a LiveSplit file (.lss)…"), self._on_sr_import_lss),
                          (tr("Export as a LiveSplit file (.lss)…"), self._on_sr_export_lss)):
            b = Gtk.Button(child=Gtk.Label(label=label, xalign=0), css_classes=["flat"])
            b.connect("clicked", lambda _b, cb=cb: (pop.popdown(), cb()))
            box.append(b)
        pop.set_child(box)
        return Gtk.MenuButton(icon_name="view-more-symbolic", popover=pop, css_classes=["flat"],
                              tooltip_text=tr("More"), valign=Gtk.Align.CENTER)

    # -- chronométrage, comparaison et record du monde
    def _sr_timing_group(self, cat, st):
        group = Adw.PreferencesGroup(
            title=tr("Timing and comparison"),
            description=tr("The comparison is what the overlay timer measures you against; cycle through them "
                           "with the Speedrun widget's comparison button."))
        cid = cat["id"]
        kinds = [k for k in SR.COMPARISONS if st["comparisons"].get(k) or k == cat["comparison"]]
        cmp_row = Adw.ComboRow(title=tr("Compare to"),
                               model=Gtk.StringList.new([SR.comparison_label(k) for k in kinds]))
        cmp_row.set_selected(kinds.index(cat["comparison"]) if cat["comparison"] in kinds else 0)

        def cmp_changed(row, _p):
            SR.set_category(self.con, cid, comparison=kinds[row.get_selected()])
            self._sr_sig = self._sr_signature()
        cmp_row.connect("notify::selected", cmp_changed)
        group.add(cmp_row)

        timing_row = Adw.ComboRow(title=tr("Clock"), subtitle=tr(
            "Without loads: loading screens stop the timer (needs pause/resume patterns). Real time: they count. "
            "In-game time: the game's own clock, read from the log (see the IGT pattern below)."),
            model=Gtk.StringList.new([SR.timing_label(k) for k in SR.TIMINGS]))
        timing_row.set_selected(SR.TIMINGS.index(cat["timing"]) if cat["timing"] in SR.TIMINGS else 0)

        def timing_changed(row, _p):
            SR.set_category(self.con, cid, timing=SR.TIMINGS[row.get_selected()])
            self._sr_sig = self._sr_signature()
        timing_row.connect("notify::selected", timing_changed)
        group.add(timing_row)

        wr = Adw.ActionRow(title=tr("World record"),
                           subtitle=SR.format_time(cat["wr_ms"]) if cat["wr_ms"] else tr("Not set"))
        link = Gtk.Button(icon_name="network-workgroup-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                          tooltip_text=tr("Look it up on speedrun.com (sends this game's name there)"))
        link.connect("clicked", self._on_sr_link, cat)
        edit = Gtk.Button(icon_name="document-edit-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                          tooltip_text=tr("Enter it by hand"))
        edit.connect("clicked", self._on_sr_wr_manual, cat)
        wr.add_suffix(link)
        wr.add_suffix(edit)
        if cat["src_category"]:
            wr.set_subtitle(wr.get_subtitle() + " · speedrun.com")
            unlink = Gtk.Button(icon_name="edit-clear-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                                tooltip_text=tr("Forget the speedrun.com link and the record"))
            unlink.connect("clicked", lambda _b: (SC.unlink(self.con, cid), self._sr_reload()))
            wr.add_suffix(unlink)
        group.add(wr)
        return group

    def _on_sr_link(self, _b, cat):
        self._sr_toast(tr("Asking speedrun.com…"))

        def work():
            con = P.db()
            try:
                return SC.link(con, cat["id"])
            finally:
                con.close()

        def done(res):
            if isinstance(res, Exception):
                self._sr_toast(str(res))
            else:
                self._sr_toast(tr("World record: {time}", time=SR.format_time(res["wr_ms"])) if res["wr_ms"]
                               else tr("Linked, but no world record found"))
            self._sr_reload()
        YE._background(work, done)

    def _on_sr_wr_manual(self, _b, cat):
        def done(text):
            ms = SC.parse_duration(text) if text.strip() else 0
            if ms is None:
                raise ValueError(tr("Not a time: use 1:23:45.6, 83.5 or 1h02m03s"))
            SC.set_manual_wr(self.con, cat["id"], ms)
            self._sr_reload()
        self._prompt_collection(tr("World record"), SR.format_time(cat["wr_ms"], 2) if cat["wr_ms"] else "", done)

    # -- YAML, test sur un log, LiveSplit
    def _on_sr_edit_yaml(self):
        cat = SR.current_category(self.con, self.sr_game_id)
        game = self.con.execute("SELECT name FROM games WHERE id=?", (self.sr_game_id,)).fetchone()

        def save(text):
            check = authoring.check_preset(text)
            changes = SR.preset_changes(self.con, cat["id"], check["preset"])

            def apply():
                SR.apply_preset(self.con, cat["id"], check["preset"])
                self._sr_reload()
            if changes["lost_times"]:
                self._sr_confirm(tr("Delete the removed splits?"),
                                 tr("Their recorded times are lost: {names}", names=", ".join(changes["lost_times"])),
                                 apply)
            else:
                apply()
        YE.open_editor(self, tr("Edit the auto-splitter"), SR.preset_yaml(self.con, cat["id"]), "splits", save,
                       log_path=cat["log_path"] if cat["log_path"] and os.path.isfile(cat["log_path"]) else "",
                       game_name=game["name"] if game else "")

    def _on_sr_test_log(self):
        cat = SR.current_category(self.con, self.sr_game_id)
        text = SR.preset_yaml(self.con, cat["id"])

        def chosen(path):
            def work():
                return authoring.summary(authoring.dry_run_splits(text, authoring.read_lines(path)))

            def done(lines):
                YE.open_report(self, tr("Test on a log"), [tr("Failed: {e}", e=lines)]
                               if isinstance(lines, Exception) else lines)
            YE._background(work, done)
        YE.choose_log(self, chosen)

    def _on_sr_import_lss(self):
        gid = self.sr_game_id

        def chosen(path):
            try:
                res = LSS.import_file(self.con, gid, path)
            except (ValueError, OSError) as e:
                self._sr_toast(tr("Cannot import this file: {error}", error=str(e)))
                return
            self._sr_toast(tr("{n} runs imported ({done} finished)", n=res["runs"], done=res["finished"]))
            SR.set_current(self.con, gid, res["category"])
            self._sr_reload()
        self._sr_choose_file(tr("Import a LiveSplit file (.lss)…"), chosen, lss=True)

    def _on_sr_export_lss(self):
        cat = SR.current_category(self.con, self.sr_game_id)

        def export(path):
            n, a = LSS.export(self.con, cat["id"], path)
            self._sr_toast(tr("{n} splits, {a} attempts written to {path}", n=n, a=a, path=path))
        self._sr_save_file(f"{cat['name']}.lss".replace("/", "-"), export)

    def _sr_tiles(self, st):
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=8,
                           row_spacing=8, max_children_per_line=6, min_children_per_line=2)
        pb, sob = st["pb"], st["sum_of_best"]
        save = None if pb is None or sob is None else max(0, pb - sob)
        rate = f"{st['finished']} ({round(100 * st['finished'] / st['attempts'])} %)" if st["attempts"] else "0"
        for label, value in ((tr("Personal best"), SR.format_time(pb)),
                             (tr("Sum of best"), SR.format_time(sob)),
                             (tr("Possible time save"), SR.format_time(save)),
                             (tr("Attempts"), str(st["attempts"])),
                             (tr("Finished runs"), rate),
                             (tr("Time in runs"), SR.format_time(st["total_ms"], 0))):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["retro-card"])
            card.append(Gtk.Label(label=value, xalign=0, css_classes=["title-3", "numeric"]))
            card.append(Gtk.Label(label=label, xalign=0, wrap=True, css_classes=["dim-label", "caption"]))
            flow.append(card)
        return flow

    # -- splits
    def _sr_splits_group(self, cat, st):
        group = Adw.PreferencesGroup(
            title=tr("Splits"),
            description=tr("In order; the last one ends the run. The auto-split pattern (optional) is a regular "
                           "expression: the split is taken when the mod writes a matching line."))
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        practice = SR.practice_stats(self.con, cat["id"])
        heads = (tr("Name"), tr("Group"), tr("Auto-split pattern"), tr("PB segment"), tr("Best"), tr("Average"),
                 tr("Practice"))
        for col, text in enumerate(heads):
            grid.attach(Gtk.Label(label=text, xalign=0 if col < 3 else 1, css_classes=["dim-label", "caption"]),
                        col, 0, 1, 1)
        for row, seg in enumerate(st["segments"], start=1):
            name = Gtk.Entry(text=seg["name"], hexpand=True, width_chars=12)
            name.connect("changed", self._on_sr_segment_name, seg["id"])
            grp = Gtk.Entry(text=seg["group"], width_chars=8, placeholder_text=tr("none"),
                            tooltip_text=tr("Consecutive splits with the same group are summed in the overlay"))
            grp.connect("changed", self._on_sr_segment_group, seg["id"])
            regex = Gtk.Entry(text=seg["regex"], hexpand=True, width_chars=12, placeholder_text=tr("manual"))
            regex.connect("changed", self._on_sr_segment_regex, seg["id"])
            self._sr_mark_pattern(regex)
            grid.attach(name, 0, row, 1, 1)
            grid.attach(grp, 1, row, 1, 1)
            grid.attach(regex, 2, row, 1, 1)
            for col, key in ((3, "pb_segment"), (4, "best"), (5, "average")):
                grid.attach(Gtk.Label(label=SR.format_time(seg[key]), xalign=1, css_classes=["numeric"]),
                            col, row, 1, 1)
            p = practice.get(seg["id"])
            grid.attach(Gtk.Label(label=SR.format_time(p["best"]) if p else "—", xalign=1,
                                  css_classes=["numeric", "dim-label"],
                                  tooltip_text=tr("{n} practice attempts", n=p["attempts"]) if p else None),
                        6, row, 1, 1)
            actions = Gtk.Box()
            for icon, tip, cb, on in (
                    ("go-up-symbolic", tr("Move up"), lambda _b, s=seg["id"]: self._sr_move(s, -1), row > 1),
                    ("go-down-symbolic", tr("Move down"), lambda _b, s=seg["id"]: self._sr_move(s, 1),
                     row < len(st["segments"])),
                    ("user-trash-symbolic", tr("Delete split"), lambda _b, s=seg["id"]: self._sr_remove(s), True)):
                b = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["flat"], sensitive=on)
                b.connect("clicked", cb)
                actions.append(b)
            grid.attach(actions, 7, row, 1, 1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if st["segments"]:
            box.append(grid)
        add = Gtk.Entry(hexpand=True, placeholder_text=tr("New split (Enter to add)"))
        add.connect("activate", self._on_sr_add_split, cat["id"])
        box.append(add)
        self._sr_add_entry = add
        group.add(box)
        return group

    def _sr_mark_pattern(self, entry):
        """Motif invalide : le champ passe en rouge (il sera ignoré en jeu)."""
        text = entry.get_text()
        if text and SR.compile_pattern(text) is None:
            entry.add_css_class("error")
        else:
            entry.remove_css_class("error")

    def _on_sr_segment_name(self, entry, sid):
        if entry.get_text().strip():
            SR.update_segment(self.con, sid, name=entry.get_text().strip())
            self._sr_sig = self._sr_signature()

    def _on_sr_segment_group(self, entry, sid):
        SR.update_segment(self.con, sid, group=entry.get_text())
        self._sr_sig = self._sr_signature()

    def _on_sr_segment_regex(self, entry, sid):
        self._sr_mark_pattern(entry)
        SR.update_segment(self.con, sid, regex=entry.get_text())
        self._sr_sig = self._sr_signature()

    def _on_sr_add_split(self, entry, cid):
        SR.add_segment(self.con, cid, entry.get_text().strip())
        self._sr_reload()
        self._sr_add_entry.grab_focus()      # on enchaîne les splits au clavier

    def _sr_move(self, sid, delta):
        SR.move_segment(self.con, sid, delta)
        self._sr_reload()

    def _sr_remove(self, sid):
        seg = self.con.execute("SELECT name FROM speedrun_segments WHERE id=?", (sid,)).fetchone()
        recorded = self.con.execute("SELECT 1 FROM speedrun_splits WHERE segment_id=?", (sid,)).fetchone()

        def remove():
            SR.delete_segment(self.con, sid)
            self._sr_reload()
        if seg is None:
            return
        if recorded:
            self._sr_confirm(tr("Delete “{name}”?", name=seg["name"]),
                             tr("The times recorded for this split are lost."), remove)
        else:
            remove()

    # -- auto-splitter
    def _sr_auto_group(self, cat):
        group = Adw.PreferencesGroup(title=tr("Auto-splitter"))
        expander = Adw.ExpanderRow(
            title=tr("Follow a mod's log file"),
            subtitle=GLib.markup_escape_text(cat["log_path"] or tr("Not set: splits are taken by hand")))
        path = Adw.EntryRow(title=tr("Log file"), text=cat["log_path"])
        browse = Gtk.Button(icon_name="document-open-symbolic", tooltip_text=tr("Choose a file"),
                            css_classes=["flat"], valign=Gtk.Align.CENTER)
        browse.connect("clicked", lambda _b: self._sr_choose_file(tr("Log file"), lambda p: path.set_text(p)))
        path.add_suffix(browse)

        def changed(row, key):
            SR.set_auto(self.con, cat["id"], **{key: row.get_text().strip() if key == "log_path" else row.get_text()})
            if key == "log_path":
                expander.set_subtitle(GLib.markup_escape_text(row.get_text() or tr("Not set: splits are taken by hand")))
            else:
                self._sr_mark_pattern(row)
            self._sr_sig = self._sr_signature()
        path.connect("changed", changed, "log_path")
        expander.add_row(path)
        for key, title in (("start_regex", tr("Start pattern")), ("reset_regex", tr("Reset pattern")),
                           ("pause_regex", tr("Pause pattern (loading starts)")),
                           ("resume_regex", tr("Resume pattern (loading ends)")),
                           ("igt_regex", tr("In-game time pattern (seconds in the first group, e.g. IGT=(\\d+\\.\\d+))"))):
            row = Adw.EntryRow(title=title, text=cat[key])
            self._sr_mark_pattern(row)
            row.connect("changed", changed, key)
            expander.add_row(row)
        group.add(expander)
        return group

    # -- historique
    def _sr_history(self, cat, st):
        if len(st["history"]) > 1:
            group = Adw.PreferencesGroup(title=tr("Progress"), description=tr("Finished runs, oldest first."))
            group.add(self._sr_chart([ms for _s, ms in st["history"]]))
            self.sr_detail.append(group)
        rows = SR.runs(self.con, cat["id"], limit=HISTORY_ROWS)
        if not rows:
            return
        group = Adw.PreferencesGroup(title=tr("History"))
        total = len(st["segments"])
        for r in rows:
            if r["total_ms"]:
                title = SR.format_time(r["total_ms"]) + ("  🏆 PB" if r["id"] == st["pb_id"] else "")
            else:
                title = tr("Abandoned ({n}/{total} splits)", n=r["reached"], total=total)
            row = Adw.ActionRow(title=title,
                                subtitle=datetime.datetime.fromtimestamp(r["started"]).strftime("%x %H:%M"))
            b = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("Delete run"),
                           css_classes=["flat"], valign=Gtk.Align.CENTER)
            b.connect("clicked", self._on_sr_delete_run, r["id"])
            if r["video"] and os.path.isfile(r["video"]):
                play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text=tr("Watch the video"),
                                  css_classes=["flat"], valign=Gtk.Align.CENTER)
                play.connect("clicked", self._on_sr_video, r["video"])
                row.add_suffix(play)
            row.add_suffix(b)
            group.add(row)
        self.sr_detail.append(group)

    def _sr_chart(self, times):
        """Courbe des temps des runs terminés : plus bas = plus rapide."""
        area = Gtk.DrawingArea(content_height=150, hexpand=True, css_classes=["retro-card"])

        def draw(widget, cr, w, h):
            fg = widget.get_color()
            lo, hi = min(times), max(times)
            left, pad = 70, 14
            def x(i):
                return left + i * (w - left - pad) / (len(times) - 1)

            def y(ms):
                return pad + (hi - ms) / (hi - lo) * (h - 2 * pad) if hi > lo else h / 2
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.7)
            cr.set_font_size(11)
            for ms in {lo, hi}:
                cr.move_to(6, y(ms) + 4)
                cr.show_text(SR.format_time(ms, 1))
            cr.set_source_rgba(0.208, 0.518, 0.894, 1)
            cr.set_line_width(2)
            for i, ms in enumerate(times):
                (cr.line_to if i else cr.move_to)(x(i), y(ms))
            cr.stroke()
            best = None
            for i, ms in enumerate(times):
                record = best is None or ms < best       # un nouveau record à ce moment-là : en or
                best = ms if record else best
                cr.set_source_rgba(*((0.96, 0.77, 0.26, 1) if record else (0.208, 0.518, 0.894, 1)))
                cr.arc(x(i), y(ms), 4 if record else 2.5, 0, 6.2832)
                cr.fill()
        area.set_draw_func(draw)
        return area

    # -- analyses : écart au PB, pertes de temps, progression
    def _sr_analysis(self, cat, st):
        rows = SR.pace(self.con, cat["id"], against=cat["comparison"] if cat["comparison"] in st["comparisons"]
                       and st["comparisons"][cat["comparison"]] else "pb", st=st)
        if sum(1 for r in rows if r["delta"] is not None) >= 2:
            group = Adw.PreferencesGroup(
                title=tr("Gap to {what}", what=SR.comparison_label(cat["comparison"]).lower()),
                description=tr("Your last run, split by split: green bars are time gained, red bars time lost "
                               "(cumulative, at each split)."))
            group.add(self._sr_pace_chart(rows))
            self.sr_detail.append(group)
        loss = [r for r in SR.time_loss(self.con, cat["id"], st) if r["loss"] or r["resets"]][:5]
        if loss:
            group = Adw.PreferencesGroup(
                title=tr("Where you lose time"),
                description=tr("Average minus best segment, and the attempts you gave up in each split."))
            for r in loss:
                row = Adw.ActionRow(title=GLib.markup_escape_text(r["name"]), subtitle=tr(
                    "Average loss {loss} · PB loss {pb} · {n} reset(s) ({pct}%)",
                    loss=SR.format_time(r["loss"], 1), pb=SR.format_time(r["pb_loss"], 1), n=r["resets"],
                    pct=r["reset_pct"]))
                group.add(row)
            self.sr_detail.append(group)
        trend = SR.trend(self.con, cat["id"], "week")
        shown = [p for p in trend["periods"] if p["best"] is not None]
        if len(shown) >= 2:
            note = (tr("{time} gained since the first week", time=SR.format_time(trend["gain"], 1))
                    if trend["gain"] and trend["gain"] > 0 else "")
            group = Adw.PreferencesGroup(title=tr("Weekly progress"), description=note)
            for p in reversed(shown[-8:]):
                group.add(Adw.ActionRow(
                    title=p["start"].strftime("%x"),
                    subtitle=tr("{n} attempt(s) · best {best} · personal best {pb}", n=p["attempts"],
                                best=SR.format_time(p["best"], 1), pb=SR.format_time(p["pb"], 1))))
            self.sr_detail.append(group)

    def _sr_pace_chart(self, rows):
        area = Gtk.DrawingArea(content_height=170, hexpand=True, css_classes=["retro-card"])
        known = [r["delta"] for r in rows if r["delta"] is not None]
        top = max(abs(d) for d in known) or 1

        def draw(widget, cr, w, h):
            fg = widget.get_color()
            left, pad = 70, 14
            mid, step = h / 2, (w - left - pad) / len(rows)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.35)
            cr.set_line_width(1)
            cr.move_to(left, mid)
            cr.line_to(w - pad, mid)
            cr.stroke()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.7)
            cr.set_font_size(11)
            for value, y in ((-top, pad + 4), (top, h - pad + 4)):
                cr.move_to(6, y)
                cr.show_text(SR.format_delta(value))
            for i, r in enumerate(rows):
                if r["delta"] is None:
                    continue
                height = abs(r["delta"]) / top * (mid - pad)
                y = mid - height if r["delta"] < 0 else mid
                cr.set_source_rgba(*((0.18, 0.62, 0.38, 1) if r["delta"] <= 0 else (0.82, 0.27, 0.23, 1)))
                cr.rectangle(left + i * step + 2, y, max(step - 4, 1), max(height, 1))
                cr.fill()
        area.set_draw_func(draw)
        area.set_tooltip_text(", ".join(f"{r['name']}: {SR.format_delta(r['delta'])}"
                                        for r in rows if r["delta"] is not None))
        return area

    # ---------- actions ----------
    def _on_sr_new(self, *_):
        gid = self.sr_game_id

        def done(name):
            SR.add_category(self.con, gid, name)
            self._sr_reload()
        self._prompt_collection(tr("New category"), "Any%", done)

    def _on_sr_rename(self, *_):
        cat = SR.current_category(self.con, self.sr_game_id)

        def done(name):
            SR.rename_category(self.con, cat["id"], name)
            self._sr_reload()
        self._prompt_collection(tr("Rename category"), cat["name"], done)

    def _on_sr_delete(self, *_):
        cat = SR.current_category(self.con, self.sr_game_id)

        def delete():
            SR.delete_category(self.con, cat["id"])
            self._sr_reload()
        self._sr_confirm(tr("Delete “{name}”?", name=cat["name"]),
                         tr("Its splits and all its runs are lost."), delete)

    def _on_sr_video(self, _b, path):
        try:
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path, None), None)
        except GLib.Error as e:
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(e.message)))

    def _on_sr_delete_run(self, _b, rid):
        def delete():
            SR.delete_run(self.con, rid)
            self._sr_reload()
        self._sr_confirm(tr("Delete this run?"),
                         tr("It no longer counts in the statistics. Its video file is kept."), delete)

    def _on_sr_community(self, *_):
        """Dépôt communautaire : « Utiliser » crée la catégorie avec ses splits et son auto-splitter,
        « Mod » télécharge le mod qui écrit le log. Réseau en arrière-plan."""
        gid = self.sr_game_id
        game = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        dlg = Adw.Dialog(content_width=620, content_height=640, title=tr("Community auto-splitters"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        search = Gtk.SearchEntry(text=game["name"])
        status = Gtk.Label(label=tr("Loading…"), css_classes=["dim-label"], xalign=0, wrap=True)
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"],
                              valign=Gtk.Align.START)
        for w in (search, status, Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                     child=listbox)):
            box.append(w)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        dlg.set_child(view)
        state = {"index": None}

        def background(work, done):
            def run():
                try:
                    result = work()
                except Exception as e:
                    GLib.idle_add(lambda msg=tr("Failed: {e}", e=e): status.set_label(msg) and False)
                    return
                GLib.idle_add(lambda: done(result) and False)
            threading.Thread(target=run, daemon=True).start()

        def use(entry):
            def installed(path):
                try:
                    SR.import_preset(self.con, gid, path)
                except (OSError, ValueError) as e:
                    status.set_label(tr("Cannot import this file: {error}", error=str(e)))
                    return
                dlg.close()
                self._sr_reload()
            background(lambda: REPO.install(entry), installed)

        def get_mod(entry):
            status.set_label(tr("Loading…"))
            background(lambda: REPO.install_mod(entry),
                       lambda folder: status.set_label(tr("Mod saved in {folder}", folder=str(folder))))

        def fill(*_):
            if state["index"] is None:
                return
            while (r := listbox.get_first_child()) is not None:
                listbox.remove(r)
            hits = REPO.search(state["index"], search.get_text())
            status.set_label(tr("{n} auto-splitter(s)", n=len(hits)) if hits
                             else tr("No shared auto-splitter for this game yet"))
            for e in hits[:60]:
                sub = f"{e.get('category', '')} · " + tr("{n} splits", n=e["count"])
                if str(e.get("description") or "").upper().startswith("UNTESTED"):
                    sub = "⚠️ " + tr("Untested") + " · " + sub
                if e.get("description"):
                    sub += "\n" + str(e["description"])
                row = Adw.ActionRow(title=GLib.markup_escape_text(e["name"]),
                                    subtitle=GLib.markup_escape_text(sub), subtitle_lines=0)
                if REPO.has_mod(e):
                    mod = Gtk.Button(label=tr("Mod"), valign=Gtk.Align.CENTER, css_classes=["flat"],
                                     tooltip_text=tr("Download the logger mod"))
                    mod.connect("clicked", lambda _b, e=e: get_mod(e))
                    row.add_suffix(mod)
                button = Gtk.Button(label=tr("Use"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
                button.connect("clicked", lambda _b, e=e: use(e))
                row.add_suffix(button)
                listbox.append(row)

        def loaded(index):
            state["index"] = index
            if REPO.match_game(index, game) is None:     # pas de correspondance exacte : on montre tout
                search.set_text("")
            fill()
        search.connect("search-changed", fill)
        background(REPO.load_index, loaded)
        dlg.present(self)

    def _on_sr_import(self, *_):
        gid = self.sr_game_id

        def chosen(path):
            try:
                SR.import_preset(self.con, gid, path)
            except (OSError, ValueError) as e:
                self.toasts.add_toast(Adw.Toast.new(tr("Cannot import this file: {error}", error=str(e))))
                return
            self._sr_reload()
        self._sr_choose_file(tr("Import an auto-splitter…"), chosen, yaml=True)

    # -- export et import des statistiques
    def _sr_toast(self, text):
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(text)))

    def _sr_save_file(self, name, done):
        dlg = Gtk.FileDialog(title=tr("Export"), initial_name=name)

        def chosen(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                  # annulé
            try:
                done(path)
            except OSError as e:
                self._sr_toast(tr("Failed: {e}", e=e))
        dlg.save(self, None, chosen)

    def _on_sr_export_zip(self):
        def export(path):
            games, _cats, runs = BACKUP.backup(self.con, path)
            self._sr_toast(tr("Exported {runs} run(s) from {games} game(s): {path}", runs=runs, games=games,
                              path=path) if games else tr("No speedrun to export"))
        self._sr_save_file(f"speedrun-{datetime.date.today().isoformat()}.zip", export)

    def _on_sr_export_web(self):
        """Page Web, facultativement « en direct » via un Worker : Ludodex y publie les stats après chaque run."""
        self._ask_worker_export("speedrun", tr(
            "Optional: with the address and token of a Cloudflare Worker, the page refreshes itself, as "
            "Ludodex publishes your speedrun stats to it after each run. Anyone with the Worker address can "
            "read what is published. Leave empty for a static page. A ready-made Worker can be downloaded "
            "below."), self._sr_export_web_file)

    def _sr_export_web_file(self, live_url=""):
        """Préparée hors du fil principal : jaquettes à réduire, puis publication sur le Worker."""
        def export(path):
            def work():
                try:
                    con = P.db()
                    try:
                        page = WEB.speedrun_html(con, live_url=live_url)
                        with open(path, "w", encoding="utf-8") as f:
                            f.write(page)
                        msg = tr("Exported: {path}", path=path)
                        if live_url:             # la page relit tout de suite des données à jour
                            try:
                                LIVE.push(con, channel="speedrun")
                            except Exception as e:
                                msg += " — " + tr("publishing failed: {e}", e=e)
                    finally:
                        con.close()
                except Exception as e:
                    msg = tr("Failed: {e}", e=e)
                GLib.idle_add(lambda: self._sr_toast(msg) and False)
            threading.Thread(target=work, daemon=True).start()
        self._sr_save_file("speedrun.html", export)

    def _on_sr_import_zip(self):
        zips = Gtk.FileFilter(name="ZIP")
        zips.add_pattern("*.zip")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(zips)
        dlg = Gtk.FileDialog(title=tr("Import stats (.zip)…"), filters=filters)

        def chosen(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return                  # annulé
            try:
                r = BACKUP.restore(self.con, path)
            except (ValueError, OSError) as e:
                self._sr_toast(tr("Failed: {e}", e=e))
                return
            parts = [tr("Imported {runs} run(s), {n} new category(ies)", runs=r["runs"], n=r["categories"])]
            if r["skipped"]:
                parts.append(tr("{n} run(s) already there", n=r["skipped"]))
            if r["unknown"]:
                parts.append(tr("Not in your library: {games}", games=", ".join(r["unknown"][:5])))
            self._sr_toast(" — ".join(parts))
            self._sr_reload()
        dlg.open(self, None, chosen)

    def _sr_choose_file(self, title, done, yaml=False, lss=False):
        dlg = Gtk.FileDialog(title=title)
        if yaml or lss:
            filt = Gtk.FileFilter(name="LiveSplit" if lss else "YAML")
            for pattern in (("*.lss",) if lss else ("*.yaml", "*.yml")):
                filt.add_pattern(pattern)
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(filt)
            dlg.set_filters(filters)

        def picked(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return                  # annulé
            if f is not None and f.get_path():
                done(f.get_path())
        dlg.open(self, None, picked)

    def _sr_confirm(self, heading, body, on_yes):
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("delete", tr("Delete"))
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "delete" and on_yes())
        dlg.present(self)
