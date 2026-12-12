"""saves.py — sauvegardes de parties : groupe de la fiche du jeu et copie en fin de session."""
import datetime
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

import picker as P
from core import saves as S
from core import saves_archive as A
from i18n import tr


def _size_text(n):
    return GLib.format_size(n)


class SavesMixin:

    def _saves_toast(self, text, sticky=False):
        toast = Adw.Toast.new(GLib.markup_escape_text(text))
        if sticky:
            toast.set_timeout(0)    # une sauvegarde en danger ne doit pas passer inaperçue
        self.toasts.add_toast(toast)
        return False

    def _saves_job(self, work, done):
        """`work(con)` hors du fil principal, puis `done(résultat, erreur)` sur celui-ci. Le fil n'est pas
        « daemon » : fermer Ludodex laisse finir la copie en cours."""
        def run():
            result = error = None
            try:
                con = P.db()
                try:
                    result = work(con)
                finally:
                    con.close()
            except Exception as e:
                error = str(e)
            GLib.idle_add(lambda: done(result, error) and False)
        threading.Thread(target=run, daemon=False).start()

    def _backup_after_session(self, sid):
        def done(res, error):
            if error:
                self._saves_toast(error)
            elif res:
                g, result = res
                if result in ("new", "shrunk", "missing"):
                    self._saves_toast(f"{g['name']}: {S.message(result)}", sticky=result != "new")
        self._saves_job(lambda con: S.after_session(con, sid), done)

    # ---------- archive .zip (réglages) ----------

    def _on_saves_export(self, *_):
        dlg = Gtk.FileDialog(title=tr("Export saves (.zip)"),
                             initial_name=f"{tr('Saves').lower()}-{datetime.date.today().isoformat()}.zip")

        def chosen(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                                   # annulé

            def done(result, error):
                if error:
                    self._toast_settings(tr("Failed: {e}", e=error))
                elif not result[1]:
                    self._toast_settings(tr("No saves to export"))
                else:
                    self._toast_settings(tr("Exported {versions} version(s) from {games} game(s)",
                                            games=result[0], versions=result[1]))
            self._saves_job(lambda _con: A.export(path), done)
        dlg.save(self, None, chosen)

    def _on_saves_import(self, *_):
        zips = Gtk.FileFilter(name="ZIP")
        zips.add_pattern("*.zip")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(zips)
        dlg = Gtk.FileDialog(title=tr("Import saves (.zip)"), filters=filters)

        def chosen(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return                                   # annulé

            def done(r, error):
                if error:
                    return self._toast_settings(tr("Failed: {e}", e=error))
                msg = tr("Imported {added} version(s) for {games} game(s)", added=r["added"], games=r["games"])
                if r["present"]:
                    msg += ", " + tr("{n} already present", n=r["present"])
                if r["ignored"]:
                    msg += ", " + tr("{n} ignored", n=r["ignored"])
                self._toast_settings(msg)
            self._saves_job(lambda _con: A.restore_archive(path), done)
        dlg.open(self, None, chosen)

    def _saves_group(self, gid):
        """Groupe « Sauvegardes » de la fiche."""
        current = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        retro = S.is_retro(current)
        group = Adw.PreferencesGroup(title=tr("Saves"), margin_top=6)
        now_row = Adw.ActionRow(title=tr("Back up now"), subtitle_lines=3)
        now_btn = Gtk.Button(icon_name="document-save-symbolic", valign=Gtk.Align.CENTER,
                             css_classes=["flat"], tooltip_text=tr("Back up now"))
        now_row.add_suffix(now_btn)
        group.add(now_row)
        listing = Adw.ExpanderRow(title=tr("Versions"), subtitle=tr("Loading…"))
        group.add(listing)
        name = Adw.EntryRow(title=tr("Name in Ludusavi (empty: automatic)"),
                            text=S.custom_name(self.con, gid), show_apply_button=True)
        name.set_visible(False)          # montré par `fill`, seulement s'il sert
        if not retro:
            group.add(name)
        where = Adw.EntryRow(title=tr("Save folder (empty: automatic)"),
                             text=S.custom_dir(self.con, gid), show_apply_button=True)
        browse = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat"], tooltip_text=tr("Choose a folder…"))
        where.add_suffix(browse)
        group.add(where)
        rows = []

        def game(con):
            return con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()

        def fill(res, error):
            for row in rows:
                listing.remove(row)
            rows.clear()
            if error:
                listing.set_subtitle(GLib.markup_escape_text(error))
                return
            known, versions = res
            # utile quand Ludusavi ne connaît pas le jeu ; gardé si un nom est saisi, pour pouvoir le retirer
            name.set_visible(not S.custom_dir(self.con, gid)
                             and (not known or bool(S.custom_name(self.con, gid))))
            listing.set_subtitle(tr("Unknown to Ludusavi") if not known
                                 else tr("{n} version(s)", n=len(versions)))
            for v in versions:
                when = datetime.datetime.fromtimestamp(v["when"]).strftime("%Y-%m-%d %H:%M")
                row = Adw.ActionRow(title=when, subtitle=_size_text(v["size"]))
                btn = Gtk.Button(label=tr("Restore"), valign=Gtk.Align.CENTER, css_classes=["flat"])
                btn.connect("clicked", confirm, v["id"], when)
                row.add_suffix(btn)
                listing.add_row(row)
                rows.append(row)

        def load():
            def work(con):
                g = game(con)
                by_files = retro or bool(S.custom_dir(con, gid))
                return by_files or S.game_name(con, g) is not None, S.versions(con, g)
            self._saves_job(work, fill)

        def on_backup(_b):
            now_btn.set_sensitive(False)
            now_row.set_subtitle(tr("Backing up…"))

            def done(result, error):
                now_btn.set_sensitive(True)
                now_row.set_subtitle(GLib.markup_escape_text(error or S.message(result)))
                load()
            self._saves_job(lambda con: S.backup(con, game(con)), done)

        def confirm(btn, version, when):
            dlg = Adw.AlertDialog(heading=tr("Restore the save of {when}?", when=when),
                                  body=tr("The current save is backed up first. "
                                          "Files created since that version are left in place."))
            dlg.add_response("cancel", tr("Cancel"))
            dlg.add_response("restore", tr("Restore"))
            dlg.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.set_default_response("cancel")
            dlg.set_close_response("cancel")

            def on_resp(_d, resp):
                if resp != "restore":
                    return

                def done(_r, error):
                    # dans la fiche aussi : une notification passerait derrière elle
                    now_row.set_subtitle(GLib.markup_escape_text(error or tr("Save restored")))
                    self._saves_toast(error or tr("Save restored"))
                    load()
                self._saves_job(lambda con: S.restore(con, game(con), version), done)
            dlg.connect("response", on_resp)
            dlg.present(btn)

        def on_name(row):
            S.set_custom_name(self.con, gid, row.get_text())
            load()

        def on_folder(row):
            try:
                S.set_custom_dir(self.con, gid, row.get_text())
            except S.SaveError as e:
                now_row.set_subtitle(GLib.markup_escape_text(str(e)))
                return
            row.set_text(S.custom_dir(self.con, gid))
            now_row.set_subtitle("")
            name.set_visible(False)
            load()

        def on_browse(_b):
            dlg = Gtk.FileDialog(title=tr("Save folder"))

            def chosen(d, res):
                try:
                    path = d.select_folder_finish(res).get_path()
                except GLib.Error:
                    return                               # annulé
                where.set_text(path)
                on_folder(where)
            dlg.select_folder(self, None, chosen)

        where.connect("apply", on_folder)
        browse.connect("clicked", on_browse)
        now_btn.connect("clicked", on_backup)
        name.connect("apply", on_name)
        load()
        return group
