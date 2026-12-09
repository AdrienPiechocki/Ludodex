"""wishlist.py — page « Souhaits » : les listes de souhaits des magasins, regroupées par jeu."""
import threading
from concurrent.futures import ThreadPoolExecutor

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk

import picker as P
from core import live as LIVE
from core import wishlist_web as W
from i18n import tr

SORTS = [("name", "Name"), ("discount", "Discount"), ("price", "Price"), ("added", "Date added"), ("release", "Release date")]


class WishlistMixin:

    def _build_wishlist_page(self):
        self.wl_sort = P.get_setting(self.con, "wishlist_sort")
        if self.wl_sort not in dict(SORTS):
            self.wl_sort = "name"
        self._wl_syncing = False
        self.wl_tags = set()          # tags choisis : un jeu doit les porter TOUS
        self.wl_demo_only = False     # n'afficher que les jeux dont une démo existe
        self._wl_tex = {}             # fichier de jaquette → texture déjà décodée
        self._wl_covering = False

        self.wl_search = Gtk.SearchEntry(placeholder_text=tr("Search games…"))
        self.wl_search.connect("search-changed", lambda *_: self._fill_wishlist())
        self.wl_sort_dd = Gtk.DropDown.new_from_strings([tr(label) for _k, label in SORTS])
        self.wl_sort_dd.set_selected([k for k, _l in SORTS].index(self.wl_sort))
        self.wl_sort_dd.set_tooltip_text(tr("Sort"))
        self.wl_sort_dd.connect("notify::selected", self._on_wl_sort)
        self.wl_store = None          # magasin choisi (None = tous)
        self.wl_store_dd = Gtk.DropDown.new_from_strings(
            [tr("All stores")] + [tr(label) for _k, label in P.WISHLIST_STORES])
        self.wl_store_dd.set_tooltip_text(tr("Filter by store"))
        self.wl_store_dd.connect("notify::selected", self._on_wl_store)
        self.wl_demo_btn = Gtk.ToggleButton(label=tr("Demo"), tooltip_text=tr("Only games with a demo"))
        self.wl_demo_btn.connect("toggled", self._on_wl_demo_toggled)
        self.wl_spinner = Gtk.Spinner(visible=False)
        sync = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=tr("Update the wishlists"),
                          css_classes=["flat"])
        sync.connect("clicked", lambda *_: self._sync_wishlist_bg(force=True))
        itch = Gtk.Button(icon_name="list-add-symbolic", css_classes=["flat"],
                          tooltip_text=tr("itch.io collection"))
        itch.connect("clicked", self._on_wl_itch)
        export = self._build_wl_export_button()
        # recherche centrée et de largeur bornée ; filtres et boutons dessous, centrés eux aussi
        tools = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        for w in (self.wl_sort_dd, self.wl_store_dd, self._build_wl_tags_button(), self.wl_demo_btn, self.wl_spinner, sync, itch, export):
            tools.append(w)
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_top=8, margin_bottom=6, margin_start=12, margin_end=12)
        bar.append(Adw.Clamp(maximum_size=360, tightening_threshold=360, child=self.wl_search))
        bar.append(tools)
        self.wl_count = Gtk.Label(css_classes=["dim-label", "caption"])
        bar.append(self.wl_count)

        self.wl_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        clamp = Adw.Clamp(maximum_size=900, child=self.wl_list, margin_top=6, margin_bottom=12,
                          margin_start=12, margin_end=12)
        scroll = Gtk.ScrolledWindow(child=clamp, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        empty = Adw.StatusPage(icon_name="emblem-favorite-symbolic", title=tr("No wishlist yet"),
                               description=tr("Steam, GOG and Epic Games wishlists are fetched automatically "
                                              "(Steam ID and GOG login are in the settings, Epic uses Heroic's "
                                              "session). For itch.io, pick a public collection with +."))
        self.wl_stack = Gtk.Stack()
        self.wl_stack.add_named(scroll, "list")
        self.wl_stack.add_named(empty, "empty")
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(bar)
        page.append(self.wl_stack)
        self.wl_status = Gtk.Label(xalign=0, margin_start=12, margin_bottom=6, css_classes=["dim-label", "caption"],
                                   visible=False)
        page.append(self.wl_status)
        self._fill_wishlist()
        return page

    # ---------- affichage ----------
    # ---------- filtre par tags ----------
    def _build_wl_tags_button(self):
        self.wl_tags_btn = Gtk.MenuButton(label=tr("Tags"), tooltip_text=tr("Filter by tags"))
        pop = Gtk.Popover()
        self.wl_tag_search = Gtk.SearchEntry(placeholder_text=tr("Search tags…"))
        self.wl_tag_search.connect("search-changed", lambda *_: self._fill_wl_tag_list())
        self.wl_tag_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        scroll = Gtk.ScrolledWindow(child=self.wl_tag_list, min_content_height=260, min_content_width=260,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        clear = Gtk.Button(label=tr("Clear"), css_classes=["flat"])
        clear.connect("clicked", self._on_wl_tags_clear)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8,
                      margin_start=8, margin_end=8)
        for w in (self.wl_tag_search, scroll, clear):
            box.append(w)
        pop.set_child(box)
        pop.connect("show", lambda *_: self._fill_wl_tag_list())
        self.wl_tags_btn.set_popover(pop)
        return self.wl_tags_btn

    def _refresh_wl_tags_label(self):
        n = len(self.wl_tags)
        self.wl_tags_btn.set_label(f"{tr('Tags')} ({n})" if n else tr("Tags"))

    def _fill_wl_tag_list(self):
        """Les tags de la liste, du plus fréquent au moins fréquent, avec leur nombre de jeux ; les
        tags déjà choisis restent en tête, même si la recherche les écarte."""
        self.wl_tag_list.remove_all()
        q = self.wl_tag_search.get_text().strip().casefold()
        counts = P.tag_counts(P.wishlist_groups(self.con))
        chosen = [(t, n) for t, n in counts if t in self.wl_tags]
        rest = [(t, n) for t, n in counts if t not in self.wl_tags and (not q or q in t.casefold())]
        for t, n in (chosen + rest)[:80]:
            chk = Gtk.CheckButton(label=f"{t}  ({n})", active=t in self.wl_tags)
            chk.connect("toggled", self._on_wl_tag_toggled, t)
            self.wl_tag_list.append(chk)

    def _on_wl_tag_toggled(self, chk, tag):
        (self.wl_tags.add if chk.get_active() else self.wl_tags.discard)(tag)
        self._fill_wishlist()

    def _on_wl_tags_clear(self, _b):
        self.wl_tags.clear()
        self._fill_wl_tag_list()
        self._fill_wishlist()

    def _on_wl_store(self, dd, _p):
        i = dd.get_selected()
        self.wl_store = P.WISHLIST_STORES[i - 1][0] if i > 0 else None
        self._fill_wishlist()

    def _on_wl_demo_toggled(self, btn):
        self.wl_demo_only = btn.get_active()
        self._fill_wishlist()

    def _on_wl_sort(self, dd, _p):
        self.wl_sort = SORTS[dd.get_selected()][0]
        P.set_setting(self.con, "wishlist_sort", self.wl_sort)
        self._fill_wishlist()

    def _fill_wishlist(self):
        self.wl_list.remove_all()
        groups = P.wishlist_groups(self.con)
        self.wl_stack.set_visible_child_name("list" if groups else "empty")
        self.wl_tags &= {t for t, _n in P.tag_counts(groups)}    # un tag disparu de la liste ne filtre plus
        self._refresh_wl_tags_label()
        cur = P.currency(self.con)
        self._wl_owned_demos = P.owned_demo_keys(self.con)
        self._wl_library = {}     # nom normalisé → jeu de la bibliothèque (repli quand la jaquette du magasin manque)
        for r in self.con.execute("SELECT * FROM games"):
            self._wl_library.setdefault(P.norm_name(P.steamgrid_name(r["name"]) or r["name"]), r)
        shown = P.filter_groups(groups, self.wl_search.get_text(), self.wl_tags, self.wl_demo_only, self.wl_store)
        for g in P.sort_groups(shown, self.wl_sort):
            self.wl_list.append(self._wl_row(g, cur))
        # « 844 jeux », ou « 120 sur 844 jeux » quand un filtre est actif
        self.wl_count.set_label(tr("{n} game(s)", n=len(groups)) if len(shown) == len(groups) else
                                tr("{shown} of {total} game(s)", shown=len(shown), total=len(groups)))

    def _wl_shown(self):
        """Jeux affichés, dans l'ordre de l'écran : mêmes filtres et même tri que la liste."""
        shown = P.filter_groups(P.wishlist_groups(self.con), self.wl_search.get_text(), self.wl_tags,
                                self.wl_demo_only, self.wl_store)
        return P.sort_groups(shown, self.wl_sort)

    def _build_wl_export_button(self):
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=4, margin_bottom=4,
                      margin_start=4, margin_end=4)
        for label, cb in ((tr("Markdown"), self._on_wl_export_md), (tr("Web page"), self._on_wl_export_web),
                          ("PDF", self._on_wl_export_pdf)):
            b = Gtk.Button(label=label, css_classes=["flat"])
            b.connect("clicked", lambda _b, f=cb: (pop.popdown(), f()))
            box.append(b)
        pop.set_child(box)
        return Gtk.MenuButton(icon_name="document-save-symbolic", popover=pop, css_classes=["flat"],
                              tooltip_text=tr("Export the list"))

    def _on_wl_export_md(self):
        """Exporte en Markdown les jeux affichés (filtres et tri compris)."""
        self._wl_save_file(P.wishlist_markdown(self._wl_shown()), "md")

    def _on_wl_export_pdf(self):
        """PDF A4 des jeux affichés ; dessiné hors du fil principal (une jaquette par jeu à décoder)."""
        groups = self._wl_shown()
        dlg = Gtk.FileDialog(title=tr("Export"), initial_name=f"{tr('Wishlist').lower()}.pdf")

        def chosen(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                                   # annulé
            self.toasts.add_toast(Adw.Toast.new(tr("Exporting…")))

            def work():
                try:
                    from core import wishlist_pdf    # Cairo : chargé seulement pour cet export
                    wishlist_pdf.write_pdf(groups, path)
                    msg = tr("Exported: {path}", path=path)
                except Exception as e:
                    msg = tr("Failed: {e}", e=e)
                GLib.idle_add(lambda: self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg))) and False)
            threading.Thread(target=work, daemon=True).start()
        dlg.save(self, None, chosen)

    def _on_wl_export_web(self):
        """Page Web autonome, facultativement « en direct » via un Worker : Ludodex y publie la liste après chaque
        synchronisation. Le proxy (facultatif) sert au bouton « Actualiser les prix » de la page : Steam et GOG
        refusent les requêtes d'une autre page Web ; avec un Worker, c'est lui le proxy si le champ reste vide."""
        proxy = Gtk.Entry(text=P.get_setting(self.con, "wishlist_web_proxy"), hexpand=True,
                          placeholder_text=tr("Price proxy: https://….workers.dev/?url={url}"))

        def ready(live_url=""):
            px = proxy.get_text().strip()
            if not px and live_url:
                px = live_url + "/?url={url}"
            P.set_setting(self.con, "wishlist_web_proxy", proxy.get_text().strip())
            self._wl_export_web_file(px, live_url)
        self._ask_worker_export("wishlist", tr(
            "Optional: with the address and token of a Cloudflare Worker, the page refreshes itself, as "
            "Ludodex publishes your wishlist to it after each synchronisation. The Worker also refreshes "
            "Steam and GOG prices (stores block other websites); without a Worker, a price proxy can be "
            "given instead. Anyone with the Worker address can read what is published. Leave empty for a "
            "static page. A ready-made Worker can be downloaded below."), ready, extra_widgets=(proxy,))

    def _wl_export_web_file(self, proxy, live_url):
        html = W.wishlist_html(self._wl_shown(), country=P.country(self.con), currency=P.currency(self.con),
                               proxy=proxy, live_url=live_url)
        self._wl_save_file(html, "html", live=bool(live_url))

    def _wl_save_file(self, text, ext, live=False):
        dlg = Gtk.FileDialog(title=tr("Export"), initial_name=f"{tr('Wishlist').lower()}.{ext}")

        def chosen(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                                   # annulé
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                msg = tr("Exported: {path}", path=path)
            except OSError as e:
                msg = tr("Failed: {e}", e=e)
            else:
                if live:                 # la page relit tout de suite la liste à jour
                    def publish():
                        try:
                            con = P.db()
                            try:
                                LIVE.push(con, channel="wishlist")
                            finally:
                                con.close()
                            err = ""
                        except Exception as e:
                            err = tr("publishing failed: {e}", e=e)
                        if err:
                            GLib.idle_add(lambda: self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(err))) and False)
                    threading.Thread(target=publish, daemon=True).start()
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))
        dlg.save(self, None, chosen)

    def _wl_row(self, g, cur):
        win = P.strictly_best(g)
        subtitle = tr("In your library") if g["owned"] else ""
        row = Adw.ActionRow(title=GLib.markup_escape_text(g["name"]), subtitle=subtitle,
                            title_lines=1, subtitle_lines=1)
        if g["owned"]:
            row.add_css_class("dim-tile")
        suffix = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        for e in g["entries"]:
            price = P.price_label(e)
            if e["discount"] > 0:
                price += f"  −{e['discount']} %"
            label = P.STORE_LABEL.get(e["source"], e["source"]) + (f" · {price}" if price else "")
            tip = tr("Open the store page") if e["url"] else tr("No link")
            if not e["listed"]:      # prix relevé pour comparer : le jeu n'est pas souhaité dans ce magasin
                tip += " — " + tr("not in your wishlist there")
            btn = Gtk.Button(label=label, css_classes=["flat"], sensitive=bool(e["url"]), tooltip_text=tip)
            if not e["listed"]:
                btn.add_css_class("dim-label")
            if win is not None and e["id"] == win["id"]:
                btn.add_css_class("success")   # le meilleur prix, seulement s'il bat nettement les autres
            btn.connect("clicked", self._on_wl_open, e["url"])
            suffix.append(btn)
        demo = P.group_demo(g)
        if demo:     # une démo existe : un bouton dédié, à côté des fiches des magasins
            have = P.demo_in_library(demo, self._wl_owned_demos)
            inner = Gtk.Box(spacing=4)
            inner.append(Gtk.Label(label=tr("Demo")))
            if have:     # déjà possédée : une coche après le libellé
                inner.append(Gtk.Image(icon_name="object-select-symbolic"))
            dbtn = Gtk.Button(child=inner, css_classes=["flat", "accent"],
                              tooltip_text=tr("Demo already in your library") if have else tr("Open the demo page"))
            dbtn.connect("clicked", self._on_wl_open, demo)
            suffix.append(dbtn)
        row.add_suffix(suffix)
        row.add_prefix(self._wl_cover(P.group_image(g), g["name"]))
        return row

    def _wl_cover(self, image, name):
        """Petite jaquette (40×56) : fond coloré tant que l'image n'est pas téléchargée."""
        hue = sum(map(ord, name)) % 6
        ph = Gtk.Box(css_classes=["game-placeholder", f"ph-{hue}"])
        cover = Gtk.Overlay(child=ph, width_request=40, height_request=56, valign=Gtk.Align.CENTER,
                            css_classes=["card"])
        cover.set_overflow(Gtk.Overflow.HIDDEN)
        f = P.wishlist_cover_file(image) if image else None
        if f is not None and f.exists():
            tex = self._wl_tex.get(f)
            if tex is None:
                try:
                    tex = self._wl_tex[f] = Gdk.Texture.new_from_filename(str(f))
                except GLib.Error:
                    tex = None
            if tex is not None:
                cover.add_overlay(Gtk.Picture(paintable=tex, content_fit=Gtk.ContentFit.COVER, can_shrink=True))
                return cover
        # pas de jaquette du magasin : celle de la bibliothèque (le jeu, ou sa démo, y est parfois déjà)
        lib = self._wl_library.get(P.norm_name(P.steamgrid_name(name) or name))
        tex = self._cover_texture(lib) if lib is not None else None
        if tex is not None:
            cover.add_overlay(Gtk.Picture(paintable=tex, content_fit=Gtk.ContentFit.COVER, can_shrink=True))
        return cover

    def _on_wl_open(self, _b, url):
        if url:
            Gtk.UriLauncher.new(url).launch(self, None, None)

    # ---------- collection itch.io ----------
    def _on_wl_itch(self, _b):
        dlg = Adw.AlertDialog(
            heading=tr("itch.io collection"),
            body=tr("itch.io has no wishlist to read: choose a public collection (for example one named "
                    "“Wishlist”) and its games are listed here. Leave empty to stop."))
        entry = Adw.EntryRow(title=tr("Collection link"))
        entry.set_text("" if not P.get_itch_collection(self.con) else
                       f"https://itch.io/c/{P.get_itch_collection(self.con)}")
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        box.append(entry)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("save", tr("Save"))
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")

        def done(_d, resp):
            if resp != "save":
                return
            try:
                P.set_itch_collection(self.con, entry.get_text())
            except P.WishlistError as e:
                self.toasts.add_toast(Adw.Toast.new(str(e)))
                return
            self._fill_wishlist()
            self._sync_wishlist_bg(force=True)
        dlg.connect("response", done)
        dlg.present(self)

    # ---------- synchronisation ----------
    def _sync_wishlist_bg(self, force=False):
        if self._wl_syncing or not P.module_enabled(self.con, "wishlist"):
            return
        if not force and not P.sync_due(self.con):
            return
        self._wl_syncing = True
        self.wl_spinner.set_visible(True)
        self.wl_spinner.start()

        def work():
            res = {}
            try:
                con = P.db()
                res = P.wishlist_sync_all(con)
                con.close()
            finally:
                GLib.idle_add(self._after_wishlist, res)
        threading.Thread(target=work, daemon=True).start()

    def _fetch_wl_covers_bg(self):
        """Télécharge les jaquettes manquantes (réduites à 120×180) ; la liste se rafraîchit par paquets."""
        if self._wl_covering or not P.module_enabled(self.con, "wishlist"):
            return
        self._wl_covering = True

        def grab(image):
            f = P.wishlist_cover_file(image)
            data = P.download_cover(image)
            f.parent.mkdir(parents=True, exist_ok=True)
            try:
                if data is None:
                    raise ValueError("no image")
                loader = GdkPixbuf.PixbufLoader()
                loader.write(data)
                loader.close()
                pb = loader.get_pixbuf()
                w, h = pb.get_width(), pb.get_height()
                k = min(120 / w, 180 / h, 1)
                if k < 1:
                    pb = pb.scale_simple(max(1, int(w * k)), max(1, int(h * k)), GdkPixbuf.InterpType.BILINEAR)
                pb.savev(str(f), "jpeg", ["quality"], ["85"])
                return True
            except (ValueError, GLib.Error):
                f.with_suffix(".none").touch()    # introuvable : on ne réessaie pas à chaque lancement
                return False

        def work():
            done = 0
            try:
                con = P.db()
                todo = P.wishlist_covers_todo(con)
                con.close()
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for ok in pool.map(grab, todo):
                        done += 1
                        if ok and done % 40 == 0:
                            GLib.idle_add(self._fill_wishlist)
            finally:
                self._wl_covering = False
                GLib.idle_add(self._fill_wishlist)
        threading.Thread(target=work, daemon=True).start()

    def _after_wishlist(self, res):
        self._wl_syncing = False
        self.wl_spinner.stop()
        self.wl_spinner.set_visible(False)
        errs = [f"{P.STORE_LABEL.get(k, k)}: {v}" for k, v in res.items() if isinstance(v, str)]
        self.wl_status.set_label(" · ".join(errs))
        self.wl_status.set_visible(bool(errs))
        self._fill_wishlist()
        self._fetch_wl_covers_bg()
        return False
