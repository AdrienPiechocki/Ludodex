"""libshare.py — partage de la bibliothèque : export en page Web, code Ludodex, comparaison."""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

import picker as P
from core import library_share as LS
from core import live as LIVE
from i18n import tr


class LibShareMixin:

    def _build_share_button(self):
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=4, margin_bottom=4,
                      margin_start=4, margin_end=4)
        for label, cb in ((tr("Export as a web page"), self._on_lib_export_web),
                          (tr("My Ludodex code"), self._on_lib_code),
                          (tr("Compare with a Ludodex code…"), self._on_lib_compare)):
            b = Gtk.Button(label=label, css_classes=["flat"])
            b.connect("clicked", lambda _b, f=cb: (pop.popdown(), f()))
            box.append(b)
        pop.set_child(box)
        return Gtk.MenuButton(icon_name="emblem-shared-symbolic", popover=pop, tooltip_text=tr("Share"))

    def _share_toast(self, msg):
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))

    # ---------- page Web ----------
    def _on_lib_export_web(self):
        """Page Web autonome de la bibliothèque, facultativement « en direct » via un Worker : Ludodex y
        publie la bibliothèque (jeux installés ou non) après chaque import ou changement."""
        self._ask_worker_export("library", tr(
            "Optional: with the address and token of a Cloudflare Worker, the page shows which games are "
            "installed and refreshes itself, as Ludodex publishes your library to it after each import or "
            "change. Anyone with the Worker address can read what is published. Leave empty for a static "
            "page. A ready-made Worker can be downloaded below."), self._export_lib_web)

    def _export_lib_web(self, live_url=""):
        """Les jaquettes (une vignette par jeu) se préparent hors du fil principal, sur une connexion à part."""
        dlg = Gtk.FileDialog(title=tr("Export"), initial_name=f"{tr('Library').lower()}.html")

        def chosen(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                                   # annulé
            self._share_toast(tr("Exporting…"))

            def work():
                try:
                    con = P.db()
                    try:
                        html = LS.library_html(con, live_url=live_url)
                        with open(path, "w", encoding="utf-8") as f:
                            f.write(html)
                        msg = tr("Exported: {path}", path=path)
                        if live_url:             # la page relit tout de suite des données à jour
                            try:
                                LIVE.push(con, channel="library")
                            except Exception as e:
                                msg += " — " + tr("publishing failed: {e}", e=e)
                    finally:
                        con.close()
                except Exception as e:
                    msg = tr("Failed: {e}", e=e)
                GLib.idle_add(lambda: self._share_toast(msg) and False)
            threading.Thread(target=work, daemon=True).start()
        dlg.save(self, None, chosen)

    # ---------- code Ludodex ----------
    def _code_view(self, text="", editable=False):
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.CHAR, editable=editable, cursor_visible=editable,
                            monospace=True, top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
        view.get_buffer().set_text(text)
        scroll = Gtk.ScrolledWindow(child=view, min_content_height=110, max_content_height=180,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=["card"])
        return view, scroll

    def _on_lib_code(self):
        code = LS.make_code(self.con)
        _view, scroll = self._code_view(code)
        dlg = Adw.AlertDialog(heading=tr("My Ludodex code"),
                              body=tr("Send this code to a friend: in Ludodex, Library → Share → Compare shows "
                                      "the games you both have. It holds a fingerprint of each game name, not "
                                      "the names themselves, but someone with a list of game names could still "
                                      "test which ones it contains."))
        dlg.set_extra_child(scroll)
        dlg.add_response("close", tr("Close"))
        dlg.add_response("copy", tr("Copy"))
        dlg.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("copy")
        dlg.set_close_response("close")

        def on_resp(_d, resp):
            if resp == "copy":
                self.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(code))
                self._share_toast(tr("Ludodex code copied"))
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _on_lib_compare(self):
        view, scroll = self._code_view(editable=True)
        clip = self.get_clipboard()

        def pasted(cb, res):             # code déjà copié : collé d'office
            try:
                text = cb.read_text_finish(res) or ""
            except GLib.Error:
                return
            if text.strip().startswith(LS.PREFIX) and not view.get_buffer().get_char_count():
                view.get_buffer().set_text(text.strip())
        clip.read_text_async(None, pasted)
        dlg = Adw.AlertDialog(heading=tr("Compare with a Ludodex code"),
                              body=tr("Paste the code a friend sent you to see the games you both have."))
        dlg.set_extra_child(scroll)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("compare", tr("Compare"))
        dlg.set_response_appearance("compare", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("compare")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp != "compare":
                return
            buf = view.get_buffer()
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
            try:
                common, total = LS.compare(self.con, text)
            except LS.CodeError as e:
                return self._share_toast(tr("Invalid code: {e}", e=e))
            self._show_common(common, total)
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _show_common(self, common, total):
        """Jeux en commun : une ligne par jeu, qui ouvre sa fiche."""
        mine = len({LS.game_key(g["name"]) for g in LS.library_games(self.con)} - {""})
        title = tr("{n} game(s) in common", n=len(common))
        sub = tr("Your library: {mine} · their code: {theirs}", mine=mine, theirs=total)
        lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        dlg = Adw.Dialog(title=title, content_width=480, content_height=560)
        pending = []                     # (cadre, jeu) : jaquettes chargées après l'affichage
        for g in common:
            meta = " · ".join(x for x in (P.status_label(g["status"]),
                                          P.fmt_minutes(g["playtime_min"]) if g["playtime_min"] else "") if x)
            row = Adw.ActionRow(title=GLib.markup_escape_text(g["name"]), subtitle=GLib.markup_escape_text(meta),
                                activatable=True, title_lines=1)
            frame = Gtk.Box(width_request=32, height_request=45, valign=Gtk.Align.CENTER)
            row.add_prefix(frame)
            pending.append((frame, g))
            row.connect("activated", lambda _r, gid=g["id"]: (dlg.close(), self._open_game(gid)))
            lst.append(row)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12, margin_bottom=12,
                       margin_start=12, margin_end=12)
        body.append(Gtk.Label(label=sub, css_classes=["dim-label"], xalign=0))
        if common:
            body.append(lst)
        else:
            body.append(Adw.StatusPage(icon_name="system-search-symbolic", title=tr("No game in common")))
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=Adw.Clamp(child=body), vexpand=True,
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar())
        dlg.set_child(view)
        dlg.present(self)
        self._load_common_covers(dlg, pending)

    def _load_common_covers(self, dlg, pending, batch=12):
        """Jaquettes de la liste, quelques-unes par passage de la boucle GTK : toute une bibliothèque
        décodée d'un coup gelait la fenêtre plusieurs secondes. S'arrête si la liste est fermée."""
        state = {"open": True, "i": 0}
        dlg.connect("closed", lambda *_: state.update(open=False))

        def step():
            if not state["open"]:
                return False
            for frame, g in pending[state["i"]:state["i"] + batch]:
                tex = self._cover_texture(g)
                if tex is not None:
                    frame.append(Gtk.Picture(paintable=tex, content_fit=Gtk.ContentFit.COVER, can_shrink=True,
                                             width_request=32, height_request=45))
            state["i"] += batch
            return state["i"] < len(pending)
        GLib.idle_add(step)
