"""library.py — page « Bibliothèque » : grille, tri, filtres et collections."""
import json
import math
import os
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gtk, Pango

import cairo

import picker as P
from core import live as LIVE
from core import covers as _covers
from core import hltb as H
from i18n import available, get_lang, tr
from .speedrun import ICON as SPEEDRUN_ICON
from .theme import STATUTS, TILE_W, TILE_H, COVER_PX


def _est_croix(b):
    """Ce bouton porte-t-il l'icône « fermer » d'Adw ?

    La croix automatique d'`Adw.Dialog` est un bouton SANS propriété
    `icon-name` : l'icône est portée par son enfant `Image` — d'où la
    recherche sur le bouton puis sur ses enfants directs."""
    if b.get_icon_name() == "window-close-symbolic":
        return True
    c = b.get_first_child()
    while c is not None:
        if isinstance(c, Gtk.Image) and c.get_icon_name() == "window-close-symbolic":
            return True
        c = c.get_next_sibling()
    return False


def _decoder_couverture(f, mtime_ns):
    """Texture réduite de l'image `f`, ou None si elle est illisible.

    La réduction est gardée sur le disque : décoder un original (souvent plusieurs
    centaines de Ko) coûte près de dix fois plus que relire sa miniature. Appelable
    depuis n'importe quel fil."""
    dossier = _covers.covers_dir().parent / "thumbs"
    base = f"{f.stem}-{mtime_ns}-{COVER_PX}"
    for ext in (".jpg", ".png"):
        mini = dossier / (base + ext)
        if mini.exists():
            try:
                return Gdk.Texture.new_for_pixbuf(GdkPixbuf.Pixbuf.new_from_file(str(mini)))
            except GLib.Error:
                mini.unlink(missing_ok=True)   # miniature abîmée : on la refait
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(f), -1, COVER_PX, True)
    except GLib.Error:
        return None
    ext, fmt, cles, valeurs = ((".png", "png", ["compression"], ["1"]) if pixbuf.get_has_alpha()
                               else (".jpg", "jpeg", ["quality"], ["92"]))
    tmp = dossier / f"{base}.{threading.get_ident()}.tmp"
    try:
        dossier.mkdir(parents=True, exist_ok=True)
        pixbuf.savev(str(tmp), fmt, cles, valeurs)
        os.replace(tmp, dossier / (base + ext))   # jamais de miniature à moitié écrite
    except (OSError, GLib.Error):
        tmp.unlink(missing_ok=True)               # disque plein, lecture seule : sans cache
    return Gdk.Texture.new_for_pixbuf(pixbuf)


class LibraryMixin:

    # ---------- page « Bibliothèque » : grille de pochettes ----------
    def _build_library_page(self):
        self.search = Gtk.SearchEntry(hexpand=True)
        if hasattr(self.search, "set_placeholder_text"):  # GTK >= 4.10
            self.search.set_placeholder_text(tr("Search games…"))
        self.search.connect("search-changed", self._apply_filter)
        self.search_bar = Gtk.SearchBar(child=Adw.Clamp(maximum_size=420, child=self.search))
        self.search_bar.connect_entry(self.search)

        # La barre d'outils de la liste : les commandes de la bibliothèque vivent
        # AU-DESSUS des tuiles, dans le volet qui les porte, et non plus dans
        # l'en-tête de la fenêtre (qui ne garde qu'Importer, les onglets et les
        # Réglages). Trier et Filtrer y sont deux menus distincts.
        # Tous les boutons sont ICÔNES SEULES : les libellés sont portés par les
        # info-bulles, sinon la rangée déborde la barre centrée de peu de largeur.
        self.search_btn = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text=tr("Search"))
        self.search_btn.bind_property("active", self.search_bar, "search-mode-enabled",
                                      GObject.BindingFlags.BIDIRECTIONAL)
        self.sort_btn = Gtk.MenuButton(icon_name="view-sort-descending-symbolic", tooltip_text=tr("Sort"),
                                       menu_model=self._build_sort_menu())
        self.filter_btn = Gtk.MenuButton(icon_name="view-filter-symbolic", tooltip_text=tr("Filter"),
                                         menu_model=self._build_filter_menu())
        # Sans libellé, une CheckButton ne montrerait que la coche, muette sur son
        # objet : un ToggleButton à icône porte l'état dans son symbole actif/inactif.
        self.not_installed_chk = Gtk.ToggleButton(icon_name="view-reveal-symbolic",
                                                  tooltip_text=tr("Show not installed games"),
                                                  active=self.show_not_installed)
        self.not_installed_chk.connect("toggled", self._on_show_not_installed)
        # Mode sélection : cocher plusieurs tuiles (clic, ou rectangle tracé à la
        # souris) pour agir sur elles d'un geste — la bascule est dans la barre,
        # la barre du bas porte le compte et les actions.
        self.select_btn = Gtk.ToggleButton(icon_name="edit-select-all-symbolic",
                                           tooltip_text=tr("Select games"))
        self.select_btn.connect("toggled", self._on_select_mode)
        self.add_btn = Gtk.Button(icon_name="list-add-symbolic", tooltip_text=tr("Add a game"))
        self.add_btn.connect("clicked", self._open_add_game)
        lib_bar = Gtk.Box(spacing=6, margin_top=8, margin_bottom=4, margin_start=12, margin_end=12,
                          halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["toolbar"])
        for w in (self.search_btn, self.sort_btn, self.filter_btn, self.not_installed_chk,
                  self.select_btn, self.add_btn, self._build_share_button()):
            lib_bar.append(w)

        # Hors mode sélection, le clic ouvre la fiche. En mode sélection, le FlowBox
        # ne voit plus aucun clic : c'est le geste de l'Overlay (`_on_band_*`) qui
        # traite clics (simple = cette tuile seule, Ctrl bascule, Maj plage) et rectangle au glisser.
        self.lib_flow = Gtk.FlowBox(valign=Gtk.Align.START, homogeneous=True, selection_mode=Gtk.SelectionMode.NONE,
                                    activate_on_single_click=True, min_children_per_line=2, max_children_per_line=12,
                                    column_spacing=14, row_spacing=14,
                                    margin_top=14, margin_bottom=18, margin_start=18, margin_end=18)
        self.lib_flow.set_filter_func(self._match)
        self.lib_flow.set_sort_func(self._sort_func)
        self.lib_flow.connect("child-activated", self._on_tile_activated)
        self.lib_flow.connect("selected-children-changed", lambda *_: self._update_sel_bar())
        # Échap / Ctrl+A : sur la FENÊTRE, pas la grille — en mode sélection les clics
        # ne passent plus par le FlowBox, qui n'a donc jamais le focus clavier. En
        # phase BUBBLE, un champ de saisie (recherche) ou un dialogue garde la main.
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_lib_key)
        self.add_controller(keys)
        # Le rectangle : un calque au-dessus de la grille, transparent aux clics. Le
        # calque couvre toute la vue (la grille, en START, s'arrête à sa dernière
        # rangée) : le rectangle peut partir du vide sous les tuiles. Le geste est
        # en CAPTURE, pour passer avant le FlowBox ; hors mode sélection il se retire.
        self._band = None            # état du glisser en cours, voir `_on_band_begin`
        self._sel_anchor = None      # dernière tuile cliquée : origine d'un Maj+clic
        self._last_click = None      # (tuile, instant) du dernier clic simple : double-clic
        self.band_area = Gtk.DrawingArea(can_target=False)
        self.band_area.set_draw_func(self._draw_band)
        self.lib_overlay = Gtk.Overlay(child=self.lib_flow)
        self.lib_overlay.add_overlay(self.band_area)
        drag = Gtk.GestureDrag(button=1)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect("drag-begin", self._on_band_begin)
        drag.connect("drag-update", self._on_band_update)
        drag.connect("drag-end", self._on_band_end)
        self.lib_overlay.add_controller(drag)
        self.lib_scroll = Gtk.ScrolledWindow(child=self.lib_overlay, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.lib_empty = Adw.StatusPage(icon_name="view-grid-symbolic", vexpand=True)
        self.lib_stack = Gtk.Stack()
        self.lib_stack.add_named(self.lib_scroll, "grid")
        self.lib_stack.add_named(self.lib_empty, "empty")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(lib_bar)
        content.append(self.search_bar)
        content.append(self.lib_stack)

        # « Jeu en cours » : la frontière d'une session n'est pas observable
        # partout — un jeu web chez itch tourne dans la fenêtre du client, sans
        # aucun processus à suivre. La bibliothèque porte alors la frontière :
        # le nom du jeu et « Terminer la session », en bas de la liste. La barre
        # ne se montre que si une session est ouverte.
        self.session_bar = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER,
                                   margin_top=2, margin_bottom=10, visible=False)
        self.session_lbl = Gtk.Label(css_classes=["dim-label"])
        fin_box = Gtk.Box(spacing=6)
        fin_box.append(Gtk.Image(icon_name="media-playback-stop-symbolic"))
        fin_box.append(Gtk.Label(label=tr("End session")))
        self.session_fin = Gtk.Button(child=fin_box, css_classes=["pill"])
        self.session_fin.connect("clicked", self._on_end_session)
        self.session_bar.append(self.session_lbl)
        self.session_bar.append(self.session_fin)
        self.session_sid = None
        self._maj_session_bar()  # session héritée d'une exécution précédente : visible
        LIVE.notify(self.con)    # page « en direct » : la période a pu changer depuis la dernière publication

        # « Sélection » : mode multi-choix des tuiles → barre en bas de la liste,
        # au-dessus de « Jeu en cours », avec le compte en toutes lettres
        # (« {n} jeu(s) sélectionné(s) ») et trois actions en bloc : « Collections »
        # (popover à COCHES : cocher y ajoute la sélection entière, décocher
        # l'en retire — la sélection reste en place pour enchaîner — + « Nouvelle
        # collection… »), masquage / démasquage (pilule à libellé DYNAMIQUE :
        # « Démasquer » quand toute la sélection est déjà masquée) et statut
        # (popover des cinq statuts de la fiche). Comme la barre de session, elle
        # ne se montre que dans son état.
        self.sel_bar = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER, margin_top=2,
                               margin_bottom=10, visible=False)
        self.sel_lbl = Gtk.Label(css_classes=["dim-label"])
        self.sel_menu = Gtk.MenuButton(label=tr("Collections"), css_classes=["pill"])
        self.sel_pop = Gtk.Popover()
        self.sel_menu.set_popover(self.sel_pop)
        self.sel_pop.connect("map", lambda *_: self._rebuild_sel_pop())  # ouvert : liste fraîche
        self.sel_hide_btn = Gtk.Button(label=tr("Hide"), css_classes=["pill"])
        self.sel_hide_btn.connect("clicked", self._on_hide_selection)
        self.sel_status_menu = Gtk.MenuButton(label=tr("Status"), css_classes=["pill"])
        self.sel_status_pop = Gtk.Popover()
        self.sel_status_menu.set_popover(self.sel_status_pop)
        self.sel_status_pop.connect("map", lambda *_: self._rebuild_status_pop())
        self.sel_cancel = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat"],
                                     tooltip_text=tr("Cancel selection"))
        self.sel_cancel.connect("clicked", lambda *_: self.select_btn.set_active(False))
        self.sel_bar.append(self.sel_lbl)
        self.sel_bar.append(self.sel_menu)
        self.sel_bar.append(self.sel_hide_btn)
        self.sel_bar.append(self.sel_status_menu)
        self.sel_bar.append(self.sel_cancel)
        content.append(self.sel_bar)
        content.append(self.session_bar)

        # barre latérale : « Tous les jeux » + une ligne par collection
        self.col_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
        self.col_list.set_activate_on_single_click(False)  # row-activated = double-clic (ou Entrée) = isoler
        self.col_list.connect("row-activated", self._on_col_activated)
        col_scroll = Gtk.ScrolledWindow(child=self.col_list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        head = Gtk.Box(spacing=6, margin_top=8, margin_bottom=6, margin_start=12, margin_end=6)
        title_lbl = Gtk.Label(label=tr("Collections"), xalign=0, hexpand=True, css_classes=["heading"])
        add_col = Gtk.Button(icon_name="list-add-symbolic", css_classes=["flat"], tooltip_text=tr("New collection"))
        add_col.connect("clicked", self._on_new_collection)
        head.append(title_lbl)
        head.append(add_col)
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sidebar.append(head)
        sidebar.append(col_scroll)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_start_child(sidebar)
        paned.set_end_child(content)
        paned.set_resize_start_child(False)
        paned.set_shrink_start_child(False)
        paned.set_position(200)
        return paned

    def _build_sort_menu(self):
        """Menus « Trier » et « Filtrer » de la barre de la liste — leurs deux
        actions d'état sont créées ici (les deux menus les partagent), le
        premier appel venant du bouton « Trier »."""
        for name, initial, callback in (("lib-sort", self.lib_sort, self._on_sort),
                                        ("lib-filter", self.lib_filter, self._on_filter)):
            act = Gio.SimpleAction.new_stateful(name, GLib.VariantType.new("s"), GLib.Variant.new_string(initial))
            act.connect("activate", callback)
            self.add_action(act)
        menu, sort_sec = Gio.Menu(), Gio.Menu()
        for key, label in (("name", tr("Name")), ("recent", tr("Last played")), ("played", tr("Most played"))):
            sort_sec.append(label, f"win.lib-sort::{key}")
        menu.append_section(tr("Sort by"), sort_sec)
        return menu

    def _build_filter_menu(self):
        menu, filter_sec = Gio.Menu(), Gio.Menu()
        filter_sec.append(tr("All"), "win.lib-filter::all")
        for s in STATUTS:
            filter_sec.append(P.status_label(s), f"win.lib-filter::{s}")
        menu.append_section(tr("Status"), filter_sec)
        return menu

    def _on_sort(self, action, param):
        action.set_state(param)
        self.lib_sort = param.get_string()
        P.set_setting(self.con, "lib_sort", self.lib_sort)
        self.lib_flow.invalidate_sort()

    def _on_filter(self, action, param):
        action.set_state(param)
        self.lib_filter = param.get_string()
        self._apply_filter()

    def _on_page_changed(self, *_):
        page = self.stack.get_visible_child_name()
        if page == "retro":
            self._refresh_retro()
        if page == "notes":
            self._refresh_notes()  # la liste suit les jeux ajoutés / renommés ailleurs
        else:
            self._flush_note()     # quitter l'onglet enregistre la note en cours
        if page == "achievements":
            self._refresh_achievements()  # les logs du module succès sont relus à l'ouverture
        if page == "speedrun":
            self._refresh_speedrun()      # des runs ont pu être faits en jeu
        self._refresh_moods()
        self._refresh_pick_collections()
        if page == "wishlist":
            # Le fondu Bibliothèque → Souhaits laisse des pixels de l'ancienne page : GTK calcule mal la zone à
            # redessiner devant cette longue liste (GSK_DEBUG=full-redraw règle le problème). Une fois le fondu fini,
            # on force un redessin complet.
            GLib.timeout_add(450, self._force_full_redraw)

    def _force_full_redraw(self):
        """GTK ne redessine que ce qui a changé dans l'arbre de rendu : on le change en entier pour deux frames
        (opacité 0,99 de la fenêtre, puis retour à 1), ce qui invalide toute la surface."""
        if self.stack.get_visible_child_name() != "wishlist" or not self.get_mapped():
            return False
        self.set_opacity(0.99)
        frames = [0]

        def tick(*_):
            frames[0] += 1
            if frames[0] < 2:
                return GLib.SOURCE_CONTINUE
            self.set_opacity(1.0)
            return GLib.SOURCE_REMOVE
        self.add_tick_callback(tick)
        return False

    def _toggle_search(self, *_):
        if self.stack.get_visible_child_name() == "lib":
            self.search_btn.set_active(not self.search_btn.get_active())
        return True

    def _match(self, child):
        g = child._game
        if self.lib_filter != "all" and g["status"] != self.lib_filter:
            return False
        if self.col_selected and g["id"] not in self.col_game_ids:
            return False
        if g["id"] in self.col_excluded_ids:  # l'exclusion l'emporte sur l'inclusion
            return False
        return self.search.get_text().strip().casefold() in child._hay

    def _sort_key(self, g):
        by = {"name": g["name"].casefold(), "recent": -g["last_played"], "played": -g["playtime_min"]}[self.lib_sort]
        if self.lib_group:
            # « Regrouper les jeux » : installés, puis non installés, puis masqués
            # — le masqué l'emporte, même installé
            return (2 if g["hidden"] else (0 if g["installed"] else 1), by, g["name"].casefold())
        return (by, g["name"].casefold())  # décoché : le tri choisi seul, AUCUN palier

    def _sort_func(self, a, b):
        ka, kb = self._sort_key(a._game), self._sort_key(b._game)
        return (ka > kb) - (ka < kb)

    def _apply_filter(self, *_):
        self.lib_flow.invalidate_filter()
        self._update_sel_bar()  # une tuile sélectionnée que le filtre cache sort du compte
        if any(self._match(c) for c in self._tiles):
            self.lib_stack.set_visible_child_name("grid")
            return
        empty = not self._tiles
        self.lib_empty.set_title(tr("Your library is empty") if empty else tr("No games found"))
        self.lib_empty.set_description(tr("Import your games, or add one by hand with +.") if empty
                                       else tr("Try another search or filter."))
        self.lib_stack.set_visible_child_name("empty")

    def _make_cover(self, g, w, h, big=False):
        """Pochette : fond coloré avec le nom du jeu ; l'image se pose dessus quand elle est chargée."""
        hue = sum(map(ord, g["name"])) % 6
        label = Gtk.Label(label=g["name"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=5,
                          ellipsize=Pango.EllipsizeMode.END, max_width_chars=12, justify=Gtk.Justification.CENTER,
                          margin_start=10, margin_end=10, vexpand=True, valign=Gtk.Align.CENTER,
                          css_classes=["title-3" if big else "title-4"])
        placeholder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["game-placeholder", f"ph-{hue}"])
        placeholder.append(label)
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True, visible=False)
        cover = Gtk.Overlay(child=placeholder, width_request=w, height_request=h, css_classes=["card"])
        cover.set_overflow(Gtk.Overflow.HIDDEN)
        cover.add_overlay(pic)
        if self.ribbon_demo and _covers.is_demo(g["name"]):
            cover.add_overlay(self._corner_ribbon("DEMO", (0.18, 0.62, 0.28)))
        elif self.ribbon_ea and g["early_access"]:
            cover.add_overlay(self._corner_ribbon("EARLY ACCESS", (0.85, 0.5, 0.1)))
        return cover, pic

    @staticmethod
    def _corner_ribbon(text, rgb):
        """Bandeau coloré en diagonale dans le coin inférieur droit de la pochette."""
        def draw(_area, cr, w, h):
            long = len(text) > 4
            t, c = w * (0.13 if long else 0.15), w * (0.27 if long else 0.19)  # épaisseur, distance au coin
            cr.rectangle(0, 0, w, h)
            cr.clip()
            cr.translate(w, h)
            cr.rotate(-math.pi / 4)
            cr.rectangle(-w, -c - t / 2, 2 * w, t)
            cr.set_source_rgb(*rgb)
            cr.fill()
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(t * (0.42 if long else 0.62))
            ext = cr.text_extents(text)
            cr.move_to(-ext.width / 2 - ext.x_bearing, -c + ext.height / 2)
            cr.set_source_rgb(1, 1, 1)
            cr.show_text(text)
        area = Gtk.DrawingArea(can_target=False, hexpand=True, vexpand=True)
        area.set_draw_func(draw)
        return area

    def _cover_texture(self, g):
        """Texture réduite de la couverture (gardée en cache tant que le fichier ne change pas)."""
        f = P.cover_file(g)
        if not f:
            return None
        try:
            key = (str(f), f.stat().st_mtime_ns)
        except OSError:
            return None
        if key not in self._tex_cache:
            self._tex_cache[key] = _decoder_couverture(f, key[1])
        return self._tex_cache[key]

    def _cached_cover(self, g):
        """Texture de couverture DÉJÀ décodée, ou None — sans jamais décoder ici :
        le premier décodage asynchrone reste l'affaire de la file, mais une grille
        reconstruite repose les anciennes images au lieu de les faire réapparaître."""
        f = P.cover_file(g)
        if not f:
            return None
        try:
            return self._tex_cache.get((str(f), f.stat().st_mtime_ns))
        except OSError:
            return None

    @staticmethod
    def _image_ok(path):
        """Le fichier est-il une image que GdkPixbuf sait réellement décoder ?"""
        try:
            GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 32, 32, True)
            return True
        except Exception:
            return False

    def _cover_row(self, g, pic):
        """Ligne « Couverture » du dialogue d'édition : choisir une image / retirer la couverture perso.
        La couverture au fond de la fiche (``pic``) suit en direct."""
        row = Adw.ActionRow(title=tr("Cover image"), subtitle=tr("Custom") if g["custom_cover"] else "")
        remove = Gtk.Button(icon_name="edit-delete-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                            tooltip_text=tr("Remove custom cover"), sensitive=bool(g["custom_cover"]))

        def refresh():
            fresh = self.con.execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
            custom = bool(fresh and fresh["custom_cover"])
            row.set_subtitle(tr("Custom") if custom else "")
            remove.set_sensitive(custom)
            tex = self._cover_texture(fresh) if fresh else None
            if tex:
                pic.set_paintable(tex)
                pic.set_visible(True)
            else:
                pic.set_visible(False)
            self._build_lib()              # la tuile de la bibliothèque reflète le changement
            self._refresh_current_cover()  # et l'onglet « Choisir » s'il montre ce jeu

        choose = Gtk.Button(label=tr("Choose…"), valign=Gtk.Align.CENTER, css_classes=["flat"])
        choose.connect("clicked", lambda _b: self._pick_cover(g["id"], refresh))
        remove.connect("clicked", lambda _b: self._clear_cover(g["id"], refresh))
        row.add_suffix(choose)
        row.add_suffix(remove)
        return row

    def _pick_cover(self, gid, on_done=None):
        """Sélecteur de fichier filtré sur les images."""
        dlg = Gtk.FileDialog(title=tr("Choose a cover image"))
        filt = Gtk.FileFilter()
        filt.set_name(tr("Images"))
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.gif"):
            filt.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dlg.set_filters(filters)
        dlg.set_default_filter(filt)

        def done(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            if self._apply_cover(gid, f.get_path()) and on_done:
                on_done()
        dlg.open(self, None, done)

    def _apply_cover(self, gid, path):
        """Enregistre l'image choisie comme couverture perso (refuse un fichier illisible)."""
        if not self._image_ok(path):
            self.toasts.add_toast(Adw.Toast.new(tr("Unsupported image file")))
            return False
        try:
            P.set_custom_cover(self.con, gid, path)
        except OSError as e:
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(tr("Failed: {e}", e=e))))
            return False
        self.toasts.add_toast(Adw.Toast.new(tr("Custom cover saved")))
        return True

    def _clear_cover(self, gid, on_done=None):
        P.clear_custom_cover(self.con, gid)
        self.toasts.add_toast(Adw.Toast.new(tr("Custom cover removed")))
        if on_done:
            on_done()

    def _load_covers(self, gen):
        """Décode les couvertures en arrière-plan, dans l'ordre d'affichage de la grille."""
        file = sorted(self._cover_queue, key=lambda e: self._sort_key(e[1]))
        self._cover_queue = []
        reste = iter(file)
        verrou = threading.Lock()

        def poser(pic, tex):
            if gen == self._lib_gen:
                pic.set_paintable(tex)
                pic.set_visible(True)
            return False

        def work():
            while gen == self._lib_gen:   # grille reconstruite entre-temps : on s'arrête
                with verrou:
                    suivant = next(reste, None)
                if suivant is None:
                    return
                pic, g = suivant
                tex = self._cover_texture(g)
                if tex:
                    GLib.idle_add(poser, pic, tex)

        for _ in range(min(len(file), os.cpu_count() or 2, 4)):
            threading.Thread(target=work, daemon=True).start()

    def _make_tile(self, g):
        gid = g["id"]
        cover, pic = self._make_cover(g, TILE_W, TILE_H)
        tex = self._cached_cover(g)
        if tex:
            pic.set_paintable(tex)
            pic.set_visible(True)   # déjà décodée : posée tout de suite, sans vague de chargement
        elif P.cover_file(g):
            self._cover_queue.append((pic, g))
        bar = Gtk.Label(label=g["name"], ellipsize=Pango.EllipsizeMode.END, valign=Gtk.Align.END,
                        css_classes=["game-title-bar"], visible=False)
        play = Gtk.Button(icon_name="media-playback-start-symbolic", halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                          css_classes=["osd", "circular"], width_request=48, height_request=48,
                          tooltip_text=tr("Play"), visible=False)
        play.connect("clicked", lambda _b, gid=gid: self._quick_launch(gid))
        star = Gtk.Button(halign=Gtk.Align.START, valign=Gtk.Align.START, margin_top=6, margin_start=6,
                          css_classes=["osd", "circular", "fav-star"], visible=False)

        def paint_star():
            on = bool(g["favorite"])
            star.set_icon_name("starred-symbolic" if on else "non-starred-symbolic")
            star.set_tooltip_text(tr("Remove from favorites") if on else tr("Add to favorites"))
            star.remove_css_class("fav-on") if not on else star.add_css_class("fav-on")

        def toggle_fav(_b):
            g["favorite"] = 0 if g["favorite"] else 1
            P.set_favorite(self.con, gid, g["favorite"])
            paint_star()
            self._refresh_collections()   # le compte de « Favoris » et le filtre actif suivent
        paint_star()
        star.connect("clicked", toggle_fav)
        cover.add_overlay(bar)
        cover.add_overlay(play)
        cover.add_overlay(star)
        if g["hidden"]:
            cover.add_css_class("hid-tile")  # masqué : un cran plus grisé que le non installé
        elif not g["installed"]:
            cover.add_css_class("dim-tile")

        fav_on = P.auto_collection_enabled(self.con, "favorite")   # désactivée : pas d'étoile

        def on_hover(ctrl, _p):
            hovered = ctrl.get_property("contains-pointer")
            bar.set_visible(hovered and pic.get_visible())  # le nom n'est utile que sur une vraie couverture
            play.set_visible(hovered and bool(g["installed"]))
            star.set_visible(hovered and fav_on)
        motion = Gtk.EventControllerMotion()
        motion.connect("notify::contains-pointer", on_hover)
        cover.add_controller(motion)

        child = Gtk.FlowBoxChild(child=cover, tooltip_text=g["name"])
        child._game = g
        child._hay = " ".join((g["name"], g["tags"], g["store_tags"])).casefold()
        return child

    def _lib_where(self, trailing=False, sans_installe=False):
        """Filtre SQL de la grille : masqués et non-installés ne comptent/apparaissent que s'ils sont affichés.

        `sans_installe` : la page Notes garde les jeux non installés quel que soit le
        réglage de la bibliothèque — une note ne se perd pas à cause d'un désinstall.
        Les MASQUÉS restent filtrés partout : cachés volontairement, cas différent."""
        conds = ["removed=0"]   # supprimé = hors bibliothèque, mais gardé pour la rétro et les succès
        if not self.show_hidden:
            conds.append("hidden=0")
        if not sans_installe and not self.show_not_installed:
            conds.append("installed=1")
        sc = P.source_cond(self.con)
        if sc:
            conds.append(sc)
        return "WHERE " + " AND ".join(conds) + (" " if trailing else "")

    def _build_lib(self):
        """(Re)construit la grille ; recherche, tri et filtre agissent ensuite sans rien reconstruire."""
        self._lib_gen += 1
        self._cover_queue = []
        adj = self.lib_scroll.get_vadjustment()
        pos = adj.get_value()
        # En mode sélection, la sélection survit à la reconstruction (une action en bloc
        # la déclenche) : les tuiles qui reviennent sont recochées, par id de jeu ; celles
        # qui ne reviennent pas (masquées, filtrées) en sortent d'elles-mêmes.
        garder = set(self._sel_gids()) if getattr(self, "select_btn", None) and self.select_btn.get_active() else set()
        while (child := self.lib_flow.get_first_child()):
            self.lib_flow.remove(child)
        self._tiles = []
        where = self._lib_where(trailing=True)
        # Temps de jeu affichable : provider s'il en donne un, sinon la somme des sessions
        # (une seule requête pour toute la grille → sert aussi au tri « Le plus joué »).
        pts = P.playtimes(self.con)
        for row in self.con.execute(f"SELECT * FROM games {where}"):
            g = dict(row)
            g["playtime_min"] = pts.get(g["id"], g["playtime_min"])
            tile = self._make_tile(g)
            self.lib_flow.append(tile)
            self._tiles.append(tile)
            if g["id"] in garder:
                self.lib_flow.select_child(tile)
        self._apply_filter()
        self._refresh_collections()
        LIVE.notify(self.con, "library")     # page Web « en direct » : import, installation, masquage… (sans effet si rien n'a changé)
        for canal in ("achievements", "speedrun", "live"):  # idem : une jaquette a pu arriver ou changer
            LIVE.notify(self.con, canal)
        self._load_covers(self._lib_gen)

        def restore():
            adj.set_value(pos)
            return False
        if pos:
            GLib.timeout_add(80, restore)

    # ---------- collections ----------
    def _recompute_col_ids(self):
        def union(cids):
            return set().union(*(P.collection_game_ids(self.con, cid) for cid in cids))
        self.col_game_ids = union(self.col_selected)
        self.col_excluded_ids = union(self.col_excluded)

    def _refresh_collections(self):
        cols = P.list_collections(self.con, include_hidden=self.show_hidden,
                                  include_not_installed=self.show_not_installed)
        ids = {c["id"] for c in cols}
        self.col_selected &= ids
        self.col_excluded &= ids
        self._build_collections(cols)
        self._recompute_col_ids()
        self._refresh_pick_collections()
        self._apply_filter()

    def _build_collections(self, cols):
        self._building_cols = True
        while (child := self.col_list.get_first_child()):
            self.col_list.remove(child)
        all_row = Adw.ActionRow(title=tr("All games"), activatable=True)
        all_row._cid = None
        self._add_row_click(all_row)
        where = self._lib_where()
        n_all = self.con.execute(f"SELECT COUNT(*) FROM games {where}").fetchone()[0]
        all_row.add_suffix(Gtk.Label(label=str(n_all), css_classes=["dim-label"], valign=Gtk.Align.CENTER))
        self.col_list.append(all_row)
        for c in cols:   # « Favoris » : juste sous « Tous les jeux »
            if c["auto_source"] == "favorite":
                self.col_list.append(self._make_collection_row(c))
        manual = [c for c in cols if c["kind"] == "manual"]
        auto = [c for c in cols if c["kind"] == "auto" and c["auto_source"] != "favorite"]
        if manual or auto:
            self.col_list.append(self._make_separator_row())
        for c in manual:
            self.col_list.append(self._make_collection_row(c))
        if manual and auto:
            self.col_list.append(self._make_separator_row())
        for c in auto:
            self.col_list.append(self._make_collection_row(c))
        self._update_col_highlight()
        self._building_cols = False

    def _col_label(self, c):
        return tr(c["name"]) if c["kind"] == "auto" else c["name"]

    def _make_collection_row(self, c):
        row = Adw.ActionRow(title=GLib.markup_escape_text(self._col_label(c)), activatable=True)
        row._cid = c["id"]
        self._add_row_click(row)
        row.add_suffix(Gtk.Label(label=str(c["n"]), css_classes=["dim-label"], valign=Gtk.Align.CENTER))
        if c["kind"] == "auto":  # collection automatique : ni renommable ni supprimable
            if P.launcher_command(c["auto_source"]):  # à droite du compte : ouvrir le client
                play = Gtk.Button(icon_name="media-playback-start-symbolic", css_classes=["flat"],
                                  valign=Gtk.Align.CENTER,
                                  tooltip_text=tr("Open {name}", name=self._col_label(c)))
                play.connect("clicked", lambda _b, src=c["auto_source"]: self._on_open_launcher(src))
                row.add_suffix(play)
            return row
        pop = Gtk.Popover()
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                       margin_top=4, margin_bottom=4, margin_start=4, margin_end=4)
        rename = Gtk.Button(label=tr("Rename"), css_classes=["flat"])
        delete = Gtk.Button(label=tr("Delete"), css_classes=["flat"])
        menu.append(rename)
        menu.append(delete)
        pop.set_child(menu)
        rename.connect("clicked", lambda *_: (pop.popdown(), self._on_rename_collection(c)))
        delete.connect("clicked", lambda *_: (pop.popdown(), self._on_delete_collection(c)))
        row.add_suffix(Gtk.MenuButton(icon_name="view-more-symbolic", css_classes=["flat"],
                                      valign=Gtk.Align.CENTER, popover=pop))
        return row

    def _make_separator_row(self):
        row = Gtk.ListBoxRow(selectable=False, activatable=False, css_classes=["col-sep"])
        row.set_child(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        return row

    def _add_row_click(self, row):
        for button, handler in ((1, self._on_row_primary), (3, self._on_row_secondary)):
            g = Gtk.GestureClick(button=button)
            g.connect("pressed", handler, row)
            row.add_controller(g)
            for c in row.observe_controllers():      # le geste interne de la ligne « claim » le clic :
                if isinstance(c, Gtk.GestureClick) and c is not g:
                    g.group(c)                       # on les groupe pour recevoir aussi l'evenement
                    break

    @staticmethod
    def _on_row_button(row, x, y):
        """Vrai si le clic vise un bouton de la ligne (lanceur, menu ⋮) : le geste
        de la ligne le reçoit aussi, mais la collection ne doit pas bouger."""
        w = row.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None and w is not row:
            if isinstance(w, (Gtk.Button, Gtk.MenuButton)):
                return True
            w = w.get_parent()
        return False

    def _on_row_primary(self, gesture, _n_press, x, y, row):
        """Clic gauche : n'isoler que cette collection. Maj + clic : l'exclure."""
        if self._building_cols or self._on_row_button(row, x, y):
            return
        if gesture.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK:
            # « claim » : sinon un double Maj+clic atteindrait la liste, qui isolerait
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._exclude_col(row)
        else:
            self._isolate_col(row)

    def _on_row_secondary(self, _gesture, _n_press, x, y, row):
        """Clic droit : ajouter / retirer cette collection de la sélection."""
        if self._building_cols or self._on_row_button(row, x, y):
            return
        self._toggle_col(row)

    def _on_col_activated(self, _lb, row):
        """Entrée clavier (ou double-clic géré par la liste) : n'isole que cette collection."""
        if self._building_cols or row is None:
            return
        self._isolate_col(row)

    def _isolate_col(self, row):
        cid = getattr(row, "_cid", None)
        self.col_selected = set() if cid is None else {cid}
        self.col_excluded = set()
        self._col_filter_changed()

    def _toggle_col(self, row):
        cid = getattr(row, "_cid", None)
        if cid is None:                 # « Tous les jeux » : reinitialise la selection
            self.col_selected, self.col_excluded = set(), set()
        elif cid in self.col_selected:  # recliquer une collection la deselectionne
            self.col_selected.discard(cid)
        else:
            self.col_selected.add(cid)
            self.col_excluded.discard(cid)
        self._col_filter_changed()

    def _exclude_col(self, row):
        """Exclure les jeux de cette collection ; recommencer annule l'exclusion."""
        cid = getattr(row, "_cid", None)
        if cid is None:                 # « Tous les jeux » : reinitialise tout
            self.col_selected, self.col_excluded = set(), set()
        elif cid in self.col_excluded:
            self.col_excluded.discard(cid)
        else:
            self.col_excluded.add(cid)
            self.col_selected.discard(cid)
        self._col_filter_changed()

    def _col_filter_changed(self):
        self._recompute_col_ids()
        self._apply_filter()
        self._update_col_highlight()

    def _update_col_highlight(self):
        child = self.col_list.get_first_child()
        while child:
            cid = getattr(child, "_cid", None)
            if hasattr(child, "_cid"):  # ligne « Tous les jeux » (None) ou collection
                on = (not self.col_selected and not self.col_excluded) if cid is None \
                    else cid in self.col_selected
                child.remove_css_class("col-on") if not on else child.add_css_class("col-on")
                off = cid in self.col_excluded
                child.add_css_class("col-off") if off else child.remove_css_class("col-off")
            child = child.get_next_sibling()

    # ---------- sélection : mode à bascule, clic et rectangle ----------
    def _on_select_mode(self, btn):
        """La bascule pilote le mode de la grille : en sélection, clic et rectangle
        cochent (l'ouverture des fiches est neutralisée) ; à la sortie, tout se
        désélectionne et la barre du bas disparaît."""
        on = btn.get_active()
        self.lib_flow.set_selection_mode(Gtk.SelectionMode.MULTIPLE if on else Gtk.SelectionMode.NONE)
        self._sel_anchor = None
        if on:
            self._rebuild_sel_pop()
        else:
            self.lib_flow.unselect_all()
        self._update_sel_bar()

    def _sel_children(self):
        """Tuiles sélectionnées ET visibles : une recherche ou un filtre qui cache une
        tuile sélectionnée la sort des actions — on n'agit jamais sur ce qu'on ne voit pas."""
        if not self.select_btn.get_active():
            return []
        return [c for c in self.lib_flow.get_selected_children() if c.get_child_visible()]

    def _update_sel_bar(self):
        sel = self._sel_children()
        n = len(sel)
        self.sel_lbl.set_text(tr("{n} game(s) selected", n=n))
        self.sel_bar.set_visible(n > 0)
        if n:
            # pilule dynamique : toute la sélection déjà masquée → « Démasquer »
            self.sel_hide_btn.set_label(tr("Unhide") if all(c._game["hidden"] for c in sel)
                                         else tr("Hide"))

    def _on_lib_key(self, _ctrl, keyval, _keycode, state):
        """Mode sélection, bibliothèque affichée, aucun dialogue ouvert : Échap
        vide la sélection (le mode reste ouvert), Ctrl+A coche toutes les tuiles visibles."""
        if not self.select_btn.get_active() or self.stack.get_visible_child_name() != "lib":
            return False
        if getattr(self, "get_visible_dialog", None) and self.get_visible_dialog() is not None:
            return False
        if keyval == Gdk.KEY_Escape:
            self.lib_flow.unselect_all()
            self._sel_anchor = None
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_a, Gdk.KEY_A):
            self._set_selection({c for c, *_r in self._tile_rects()})
            return True
        return False

    def _on_tile_activated(self, _f, child):
        """Clic (hors mode sélection) ou Entrée : la fiche du jeu. En mode
        sélection, Entrée coche la tuile (le FlowBox) sans ouvrir la fiche."""
        if not self.select_btn.get_active():
            self._open_game(child._game["id"])

    def _tile_rects(self):
        """(tuile, x, y, largeur, hauteur) des tuiles visibles, en coordonnées du calque."""
        out = []
        child = self.lib_flow.get_first_child()
        while child is not None:
            if child.get_child_visible() and child.get_mapped():
                ok, r = child.compute_bounds(self.lib_overlay)
                if ok:
                    out.append((child, r.get_x(), r.get_y(), r.get_width(), r.get_height()))
            child = child.get_next_sibling()
        return out

    def _tile_at(self, x, y):
        return next((c for c, tx, ty, w, h in self._tile_rects()
                     if tx <= x < tx + w and ty <= y < ty + h), None)

    def _on_band_begin(self, gesture, x, y):
        """Appui en mode sélection : le geste prend la main (le FlowBox ne voit
        rien). Sans glisser, c'est un clic, traité au relâché ; au-delà du seuil,
        le rectangle naît. Hors mode sélection, le geste se retire."""
        self._band = None
        if not self.select_btn.get_active():
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        st = gesture.get_current_event_state()
        vadj = self.lib_scroll.get_vadjustment()
        self._band = {"x0": x, "y0": y, "x": x, "vy": y - vadj.get_value(),
                      "ctrl": bool(st & Gdk.ModifierType.CONTROL_MASK),
                      "shift": bool(st & Gdk.ModifierType.SHIFT_MASK),
                      "base": set(self.lib_flow.get_selected_children()),
                      "time": gesture.get_current_event_time(),
                      "drawn": False, "timer": 0}

    def _band_y(self):
        """Ordonnée courante du pointeur en coordonnées du calque : gardée en
        coordonnées de la VUE, elle suit le défilement automatique sans mouvement."""
        return self._band["vy"] + self.lib_scroll.get_vadjustment().get_value()

    def _on_band_update(self, _gesture, dx, dy):
        b = self._band
        if b is None:
            return
        if not b["drawn"]:
            if abs(dx) < 6 and abs(dy) < 6:
                return
            b["drawn"] = True
            b["timer"] = GLib.timeout_add(30, self._band_autoscroll)
        b["x"] = b["x0"] + dx
        b["vy"] = b["y0"] + dy - self.lib_scroll.get_vadjustment().get_value()
        self._band_apply()

    def _band_autoscroll(self):
        """Pointeur près d'un bord (ou au-delà) : la vue défile, le rectangle suit."""
        b = self._band
        if b is None:
            return False
        vadj = self.lib_scroll.get_vadjustment()
        page, marge = vadj.get_page_size(), 40
        pas = (b["vy"] - marge) / 3 if b["vy"] < marge else \
            (b["vy"] - (page - marge)) / 3 if b["vy"] > page - marge else 0
        if pas:
            v0 = vadj.get_value()
            vadj.set_value(min(max(v0 + pas, vadj.get_lower()), vadj.get_upper() - page))
            if vadj.get_value() != v0:
                self._band_apply()
        return True

    def _band_rect(self):
        b = self._band
        y = self._band_y()
        return min(b["x0"], b["x"]), min(b["y0"], y), abs(b["x"] - b["x0"]), abs(y - b["y0"])

    def _set_selection(self, voulu):
        actuel = set(self.lib_flow.get_selected_children())
        for c in actuel - voulu:
            self.lib_flow.unselect_child(c)
        for c in voulu - actuel:
            self.lib_flow.select_child(c)

    def _band_apply(self):
        """Comme dans un explorateur : le rectangle seul REMPLACE la sélection par
        les tuiles qu'il touche ; avec Maj elles s'y ajoutent, avec Ctrl elles y basculent."""
        b = self._band
        rx, ry, rw, rh = self._band_rect()
        dedans = {c for c, x, y, w, h in self._tile_rects()
                  if x < rx + rw and rx < x + w and y < ry + rh and ry < y + h}
        self._set_selection(b["base"] ^ dedans if b["ctrl"] else
                            b["base"] | dedans if b["shift"] else dedans)
        self.band_area.queue_draw()

    def _on_band_end(self, _gesture, _dx, _dy):
        b, self._band = self._band, None
        # seul un clic SIMPLE prépare un double-clic : un rectangle ou un clic
        # modifié entre les deux l'annule
        prev, self._last_click = self._last_click, None
        if b is None:
            return
        if b["timer"]:
            GLib.source_remove(b["timer"])
        self.band_area.queue_draw()
        if b["drawn"]:
            return
        # Un clic, comme dans un explorateur : Ctrl+clic bascule la tuile visée ;
        # Maj+clic coche toute la plage depuis la dernière tuile cliquée (dans
        # l'ordre affiché) ; un clic simple sélectionne la tuile seule, et dans le
        # vide il vide la sélection — le mode, lui, reste ouvert.
        child = self._tile_at(b["x0"], b["y0"])
        if b["ctrl"]:
            if child is not None:
                (self.lib_flow.unselect_child if child in b["base"] else self.lib_flow.select_child)(child)
                self._sel_anchor = child
            return
        if b["shift"] and child is not None:
            anchor = self._sel_anchor
            vis = [c for c, *_r in self._tile_rects()]
            if anchor is not None and anchor in vis:
                i, j = sorted((vis.index(anchor), vis.index(child)))
                self._set_selection(b["base"] | set(vis[i:j + 1]))
            else:
                self.lib_flow.select_child(child)
                self._sel_anchor = child
            return
        # Double-clic sur une tuile (deux clics simples sur la même, dans le délai
        # du bureau) : la fiche du jeu s'ouvre, le mode et la sélection restent.
        # Le geste de glisser ne compte pas les clics : on mesure nous-mêmes.
        delai = Gtk.Settings.get_default().get_property("gtk-double-click-time")
        if child is not None and prev and prev[0] is child and 0 <= b["time"] - prev[1] <= delai:
            self._open_game(child._game["id"])  # _last_click reste vide : un triple clic n'ouvre pas deux fois
            return
        self._last_click = (child, b["time"])
        self._set_selection({child} if child is not None else set())
        self._sel_anchor = child

    def _draw_band(self, area, cr, _w, _h):
        if not (self._band and self._band["drawn"]):
            return
        sm = Adw.StyleManager.get_default()
        c = sm.get_accent_color_rgba() if hasattr(sm, "get_accent_color_rgba") else Gdk.RGBA(red=.21, green=.52, blue=.89)
        x, y, w, h = self._band_rect()
        cr.rectangle(x + .5, y + .5, w, h)
        cr.set_source_rgba(c.red, c.green, c.blue, .18)
        cr.fill_preserve()
        cr.set_source_rgba(c.red, c.green, c.blue, .8)
        cr.set_line_width(1)
        cr.stroke()

    def _sel_gids(self):
        return [c._game["id"] for c in self._sel_children()]

    def _rebuild_sel_pop(self):
        """Le popover « Collections » : une COCHE par collection MANUELLE (les
        automatiques sont en lecture seule) — cocher y ajoute la sélection
        entière, décocher la retire, et la sélection reste en place pour cocher
        plusieurs collections d'affilée, « Nouvelle collection… » compris.
        Reconstruit à l'ouverture (`set_child` remplace l'ancien contenu d'un bloc)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                      margin_top=4, margin_bottom=4, margin_start=4, margin_end=4)
        cols = [c for c in P.list_collections(self.con) if c["kind"] == "manual"]
        if not cols:
            box.append(Gtk.Label(label=tr("no collections"), css_classes=["dim-label"],
                                 margin_top=4, margin_bottom=4))
        gids = self._sel_gids()
        membres = {c["id"]: P.collection_game_ids(self.con, c["id"]) for c in cols}
        for c in cols:
            # coche = TOUTE la sélection déjà dans la collection (partielle → non
            # cochée : cliquer alors l'y achève, décocher en sort toute la sélection)
            b = Gtk.CheckButton(label=c["name"],
                                active=bool(gids) and all(g in membres[c["id"]] for g in gids),
                                css_classes=["flat"])
            b._cid = c["id"]
            b.connect("toggled", lambda b, cid=c["id"], name=c["name"]:
                      self._on_toggle_collection(cid, name, b))
            box.append(b)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        nouveau = Gtk.Button(label=tr("New collection…"), css_classes=["flat"])
        nouveau._new_col = True
        nouveau.connect("clicked", self._on_new_collection_selection)
        box.append(nouveau)
        self.sel_pop.set_child(box)

    def _toast_ajout(self, n, name):
        self.toasts.add_toast(Adw.Toast.new(tr("{n} game(s) added to “{name}”", n=n, name=name) if n
                                            else tr("Already in this collection")))

    def _on_toggle_collection(self, cid, name, btn):
        """Coche = la sélection ENTIERE rejoint la collection (le manquant est
        ajouté) ; décoche = elle ENTIERE en sort. Ni popdown ni fin de
        sélection : on coche plusieurs collections d'affilée."""
        gids = self._sel_gids()
        if btn.get_active():
            n = P.add_games_to_collection(self.con, cid, gids)
            msg = tr("{n} game(s) added to “{name}”", n=n, name=name) if n \
                else tr("Already in this collection")
        else:
            n = P.remove_games_from_collection(self.con, cid, gids)
            msg = tr("{n} game(s) removed from “{name}”", n=n, name=name) if n \
                else tr("Already out of this collection")
        self.toasts.add_toast(Adw.Toast.new(msg))
        self._refresh_collections()

    def _on_new_collection_selection(self, *_):
        self.sel_pop.popdown()

        def on_ok(name):
            try:
                cid = P.add_collection(self.con, name)
            except ValueError:
                if not name.strip():
                    raise                   # nom vide : le message revient au dialogue
                # nom déjà pris : comme dans la fiche, on ajoute à l'existant
                key = name.strip().casefold()
                cid = next(r["id"] for r in self.con.execute("SELECT id, name FROM collections")
                           if r["name"].strip().casefold() == key)
            n = P.add_games_to_collection(self.con, cid, self._sel_gids())
            self._toast_ajout(n, name)
            self._refresh_collections()   # la sélection reste en place : on peut enchaîner

        self._prompt_collection(tr("New collection"), "", on_ok)

    def _rebuild_status_pop(self):
        """Le popover des statuts : une ligne par statut de la fiche, dans l'ordre
        de `STATUTS` (le même modèle que le sélecteur de la fiche). Reconstruit à
        l'ouverture (`set_child` remplace l'ancien contenu d'un bloc)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                      margin_top=4, margin_bottom=4, margin_start=4, margin_end=4)
        for s in STATUTS:
            b = Gtk.Button(label=P.status_label(s), css_classes=["flat"])
            b.connect("clicked", lambda _b, st=s: self._on_status_selection(st))
            box.append(b)
        self.sel_status_pop.set_child(box)

    def _on_status_selection(self, status):
        self.sel_status_pop.popdown()
        label = P.status_label(status)
        n = P.set_status_many(self.con, self._sel_gids(), status)
        self.toasts.add_toast(Adw.Toast.new(tr("{n} game(s) set to “{status}”", n=n, status=label) if n
                                            else tr("Already set to this status")))
        self._build_lib()                   # le mode et la sélection restent : `_build_lib` les garde

    def _on_hide_selection(self, *_):
        """Masquer / démasquer la sélection d'un geste — la pilule devient
        « Démasquer » quand toute la sélection est déjà masquée (libellé tenu par
        `_update_sel_bar`). Masquer retire les tuiles de la grille : les masqués ne
        reviennent que si le réglage « afficher les masqués » est ouvert."""
        sel = self._sel_children()
        masquage = not all(c._game["hidden"] for c in sel)
        # ceux qui changent VRAIMENT d'état : seuls eux reviennent en arrière à « Annuler »
        changes = [c._game["id"] for c in sel if bool(c._game["hidden"]) != masquage]
        n = P.set_hidden_many(self.con, changes, 1 if masquage else 0)
        if n:
            msg = tr("{n} game(s) hidden", n=n) if masquage else tr("{n} game(s) unhidden", n=n)
        else:
            msg = tr("Already hidden") if masquage else tr("Already unhidden")
        toast = Adw.Toast.new(msg)
        if n:
            toast.set_button_label(tr("Undo"))
            toast.connect("button-clicked", lambda _t: self._undo_hide(changes, masquage))
        self.toasts.add_toast(toast)
        self._build_lib()                   # le mode reste ; les tuiles masquées quittent la sélection
        self._refresh_collections()         # les comptes de la barre latérale suivent

    def _undo_hide(self, gids, masquage):
        """« Annuler » du toast : les jeux que le masquage (ou démasquage) a
        réellement changés reprennent leur état d'avant."""
        P.set_hidden_many(self.con, gids, 0 if masquage else 1)
        self._build_lib()
        self._refresh_collections()

    def _prompt_collection(self, title, initial, on_ok):
        win = Adw.Dialog(content_width=380, title=title)
        group = Adw.PreferencesGroup(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        entry = Adw.EntryRow(title=tr("Name"), text=initial or "")
        group.add(entry)
        err = Gtk.Label(css_classes=["error"], wrap=True, visible=False, margin_start=12, margin_end=12)
        save = Gtk.Button(label=tr("Save"), halign=Gtk.Align.CENTER,
                          css_classes=["suggested-action", "pill"], margin_bottom=18)

        def do(*_):
            try:
                on_ok(entry.get_text())
            except ValueError as e:
                err.set_text(str(e))
                err.set_visible(True)
                return
            win.close()
        save.connect("clicked", do)
        entry.connect("entry-activated", do)

        def on_key(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                win.close()
                return True
            return False
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", on_key)
        win.add_controller(key)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (group, err, save):
            box.append(w)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        win.set_child(view)
        win.present(self)

    def _on_new_collection(self, *_):
        self._prompt_collection(tr("New collection"), "", lambda n: (P.add_collection(self.con, n),
                                                                     self._refresh_collections()))

    def _on_rename_collection(self, c):
        self._prompt_collection(tr("Rename collection"), c["name"],
                                lambda n: (P.rename_collection(self.con, c["id"], n), self._refresh_collections()))

    def _on_delete_collection(self, c):
        dlg = Adw.AlertDialog(heading=tr("Delete “{name}”?", name=c["name"]),
                              body=tr("The collection is removed, but its games are kept."))
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("delete", tr("Delete"))
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp == "delete":
                P.delete_collection(self.con, c["id"])
                self.col_selected.discard(c["id"])
                self._refresh_collections()
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _on_open_launcher(self, source):
        """Le play des collections automatiques : ouvrir le client de la plateforme
        (Steam, Lutris…), lui-même et pas un jeu. Rien à dire quand ça réussit —
        la fenêtre du client EST le retour. Toast seulement si le spawn a cassé."""
        url = P.launcher_url(source)
        if url:                                   # flathub.org : navigateur par défaut, via le portail
            def done(launcher, res):
                try:
                    launcher.launch_finish(res)
                except GLib.Error as e:
                    if not P.open_launcher(source):   # repli : xdg-open
                        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(
                            tr("Couldn't open {url}: {e}", url=url, e=e.message))))
            Gtk.UriLauncher.new(url).launch(self, None, done)
            return
        if not P.open_launcher(source):
            self.toasts.add_toast(Adw.Toast.new(tr("Couldn't open the launcher")))

    def _on_show_hidden(self, chk):
        self.show_hidden = chk.get_active()
        P.set_setting(self.con, "show_hidden", "1" if self.show_hidden else "0")
        self._build_lib()
        self._refresh_covers_summary()  # le compte des couvertures suit les jeux affichés

    def _on_show_not_installed(self, chk):
        act = chk.get_active()
        self.show_not_installed = act
        P.set_setting(self.con, "show_not_installed", "1" if act else "0")
        # L'œil de la barre est SEUL pilote : la case a quitté les Réglages pour
        # ne plus y être dupliquée — plus rien à tenir d'accord.
        self._build_lib()
        self._reset_pick()  # filtre du tirage : la proposition en cours est caduque
        self._refresh_covers_summary()  # le compte des couvertures suit les jeux affichés
        if self.show_not_installed:  # couvertures récupérées à la demande
            self._fetch_covers_bg()

    def _on_group_games(self, chk):
        """« Regrouper les jeux » : la grille passe à trois paliers — installés,
        puis non installés, puis masqués — ou reste mélangée selon le tri choisi.
        Le contenu ne change pas : seul l'ordre bouge, d'où un simple recalage."""
        self.lib_group = chk.get_active()
        P.set_setting(self.con, "lib_group", "1" if self.lib_group else "0")
        self.lib_flow.invalidate_sort()

    def _lib_subtitle(self, gid, status):
        inst, hid = self.con.execute("SELECT installed, hidden FROM games WHERE id=?", (gid,)).fetchone()
        pt = P.playtime_min(self.con, gid)   # provider si > 0, sinon temps des sessions
        extra = [P.fmt_minutes(pt)] if pt else []
        return " · ".join([P.status_label(status)] + extra + ([] if inst else [tr("not installed")])
                          + ([tr("hidden")] if hid else []))

    # ---------- page « Bibliothèque » ----------
    def _upd(self, gid, col, val):
        self.con.execute(f"UPDATE games SET {col}=? WHERE id=?", (val, gid))
        self.con.commit()

    def _on_rename(self, gid, row, on_title):
        new = row.get_text().strip()
        if new:
            self.con.execute("UPDATE games SET name=?, name_locked=1 WHERE id=?", (new, gid))
            on_title(new)
            msg = tr("Name saved")
        else:
            self.con.execute("UPDATE games SET name_locked=0 WHERE id=?", (gid,))
            msg = tr("Original name restored on next import")
        self.con.commit()
        self.toasts.add_toast(Adw.Toast.new(msg))

    def _launch_text(self, g, use_override=True):
        try:
            return P.launch_text(g, use_override)
        except Exception:
            return ""

    def _on_exe(self, gid, row):
        g = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        text, default = row.get_text().strip(), self._launch_text(g, use_override=False)
        if not text and g["ext_id"].startswith("custom:"):
            return self.toasts.add_toast(Adw.Toast.new(tr("A manually added game needs a command")))
        if not text or text == default:
            P.set_launch_override(self.con, gid, "")
            row.set_text(default)
            msg = tr("Default launch restored")
        else:
            try:
                missing = P.check_command(text)
            except ValueError:
                return self.toasts.add_toast(Adw.Toast.new(tr("Invalid command (unclosed quotes?)")))
            P.set_launch_override(self.con, gid, text)
            msg = tr("Launch command saved") + (
                " · " + tr("warning, not found: {cmd}", cmd=missing) if missing else "")
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))

    def _pick_exe(self, row):
        dlg = Gtk.FileDialog(title=tr("Choose the executable"))

        def done(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:  # annulé
                return
            row.set_text(P.join_command([f.get_path()]))
            row.emit("apply")
        dlg.open(self, None, done)

    def _open_add_game(self, *_):
        win = Adw.Dialog(content_width=440, title=tr("Add a game"))
        group = Adw.PreferencesGroup(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        name = Adw.EntryRow(title=tr("Name"))
        cmd = Adw.EntryRow(title=tr("Executable or launch command"))
        browse = Gtk.Button(icon_name="document-open-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat"], tooltip_text=tr("Choose a file…"))
        cmd.add_suffix(browse)
        group.add(name)
        group.add(cmd)
        err = Gtk.Label(css_classes=["error"], wrap=True, visible=False, margin_start=12, margin_end=12)
        add = Gtk.Button(label=tr("Add"), halign=Gtk.Align.CENTER, sensitive=False,
                         css_classes=["suggested-action", "pill"], margin_bottom=18)

        def on_change(*_):
            add.set_sensitive(bool(name.get_text().strip() and cmd.get_text().strip()))
        name.connect("changed", on_change)
        cmd.connect("changed", on_change)

        def on_browse(*_):
            dlg = Gtk.FileDialog(title=tr("Choose the executable or AppImage"))

            def done(d, res):
                try:
                    f = d.open_finish(res)
                except GLib.Error:  # annulé
                    return
                path = f.get_path()
                cmd.set_text(P.join_command([path]))
                if not name.get_text().strip():  # nom proposé d'après le fichier
                    base = path.replace("\\", "/").rsplit("/", 1)[-1]
                    name.set_text(base[:-9] if base.lower().endswith(".appimage") else base)
            dlg.open(self, None, done)  # parent = la fenêtre : FileDialog.open() refuse un Adw.Dialog
        browse.connect("clicked", on_browse)

        def on_add(*_):
            if not add.get_sensitive():
                return
            title = name.get_text().strip()
            try:
                _, missing = P.add_custom(self.con, title, cmd.get_text())
            except ValueError as e:
                err.set_text(tr("Invalid command: {e}", e=e))
                err.set_visible(True)
                return
            win.close()
            self._build_lib()
            self._refresh_moods()
            msg = tr("“{title}” added", title=title) + (
                " · " + tr("warning, not found: {cmd}", cmd=missing) if missing else "")
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))
        add.connect("clicked", on_add)
        cmd.connect("entry-activated", on_add)

        def on_key(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                win.close()
                return True
            return False
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", on_key)
        win.add_controller(key)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (group, err, add):
            box.append(w)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        win.set_child(view)
        win.present(self)

    def _on_game_closed(self, *_):
        self._build_lib()  # reflète les modifications faites dans la fenêtre de détail
        self._refresh_moods()
        return False

    def _open_game(self, gid):
        g = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        if not g:
            return
        win = Adw.Dialog(content_width=440, content_height=700, title=g["name"])

        cover, pic = self._make_cover(dict(g), 200, 300, big=True)
        cover.set_halign(Gtk.Align.CENTER)
        tex = self._cover_texture(g)
        if tex:
            pic.set_paintable(tex)
            pic.set_visible(True)
        title = Gtk.Label(label=g["name"], wrap=True, justify=Gtk.Justification.CENTER, css_classes=["title-1"])
        subtitle = Gtk.Label(label=self._lib_subtitle(gid, g["status"]), wrap=True, css_classes=["dim-label"])
        # « Installer » remplace le « Lancer » inactif, mais SEULEMENT là où la source
        # sait installer : ailleurs, un bouton muet ne servirait à rien. C'est
        # `install_command` qui tranche, pour Steam, Lutris, Flatpak, Heroic et itch.
        installer = not g["installed"] and P.install_command(g) is not None
        play = Gtk.Button(label=tr("Install") if installer else tr("Play"), halign=Gtk.Align.CENTER,
                          sensitive=installer or bool(g["installed"]),
                          css_classes=["suggested-action", "pill"])

        def on_primary(_b):
            (self._install if installer else self._quick_launch)(gid)
            win.close()
        play.connect("clicked", on_primary)

        # Rangée d'actions : petites icônes, pas de texte. Chaque bouton ne
        # s'affiche QUE si sa commande est avérée — un lien mort ne servirait à
        # rien : le magasin exige une fiche magasin, les trois pages exigent
        # leur module activé, et la page Succès exige EN PLUS des succès pour
        # CE jeu (sinon elle s'ouvrirait sur rien).
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, halign=Gtk.Align.CENTER)

        def icon(icon_name, tooltip, cb, destructive=False):
            b = Gtk.Button(icon_name=icon_name, tooltip_text=tooltip, valign=Gtk.Align.CENTER,
                           css_classes=["flat"] + (["destructive-action"] if destructive else []))
            b.connect("clicked", cb)
            actions.append(b)

        if P.store_page(g):
            icon("insert-link-symbolic", tr("View in store"), lambda *_: self._open_store(g))
        if P.module_enabled(self.con, "retro"):
            icon("document-open-recent-symbolic", tr("Retrospective"), lambda *_: self._goto_retro_game(g, win))
        if P.module_enabled(self.con, "notes"):
            icon("document-edit-symbolic", tr("Notes"), lambda *_: self._goto_note_game(gid, win))
        if P.module_enabled(self.con, "speedrun"):
            icon(SPEEDRUN_ICON, tr("Speedrun"), lambda *_: self._goto_speedrun_game(gid, win))
        if P.module_enabled(self.con, "achievements"):
            if P.has_achievements(self.con, g):
                icon("starred-symbolic", tr("Achievements"), lambda *_: self._goto_ach_game(gid, win))
            elif P.remote_achievement_source(self.con, g):
                # Jeu Steam/GOG que la synchro globale a laissé de côté (ni installé,
                # ni joué) : ses succès se téléchargent ici, à la demande.
                icon("starred-symbolic", tr("Fetch achievements"),
                     lambda b: self._fetch_ach_game(gid, win, b))
        # Un seul bouton destructeur à l'emplacement, jamais les deux. La source
        # qui sait RETIRER LES FICHIERS l'emporte : « Désinstaller », c'est
        # `uninstall_command` qui tranche, pour Steam, Flatpak, Lutris, Heroic, itch et
        # RetroArch. Partout ailleurs — jeu déjà retiré du disque, mais aussi ajouté à
        # la main (custom) — la même poubelle porte « Supprimer », qui ne retire que la FICHE.
        if g["installed"] and P.uninstall_command(g) is not None:
            icon("user-trash-symbolic", tr("Uninstall"), lambda *_: self._on_uninstall(gid, win), destructive=True)
        else:
            icon("user-trash-symbolic", tr("Delete"), lambda *_: self._on_delete_game(gid, win), destructive=True)

        st = Adw.ComboRow(title=tr("Status"), model=Gtk.StringList.new([P.status_label(s) for s in STATUTS]),
                          selected=STATUTS.index(g["status"]) if g["status"] in STATUTS else 1)

        def on_status(r, _p):
            s = STATUTS[r.get_selected()]
            self._upd(gid, "status", s)
            subtitle.set_text(self._lib_subtitle(gid, s))
        st.connect("notify::selected", on_status)

        tags = Adw.EntryRow(title=tr("Tags (e.g. calm,short)"), text=g["tags"])
        tags.connect("changed", lambda r: self._upd(gid, "tags", r.get_text()))

        mn = Adw.SpinRow.new_with_range(5, 480, 5)
        mn.set_title(tr("Session length (min)"))
        mn.set_value(g["session_length"])
        mn.connect("notify::value", lambda r, _p: self._upd(gid, "session_length", int(r.get_value())))

        sg = Adw.EntryRow(title=tr("SteamGridDB ID (cover)"), text=str(g["sgdb_id"] or ""), show_apply_button=True)
        sg.connect("apply", lambda r: self._on_sgdb_id(gid, r))

        cover_row = self._cover_row(g, pic)  # couverture choisie à la main, prioritaire sur SteamGridDB

        hid = Adw.SwitchRow(title=tr("Hidden"), active=bool(g["hidden"]))

        def on_hide(r, _p):
            self._upd(gid, "hidden", int(r.get_active()))
            subtitle.set_text(self._lib_subtitle(gid, STATUTS[st.get_selected()]))
        hid.connect("notify::active", on_hide)

        ovl = Adw.SwitchRow(title=tr("Overlay in game"), active=not g["overlay_off"],
                            subtitle=tr("Show the in-game overlay when this game starts"))
        ovl.connect("notify::active", lambda r, _p: self._upd(gid, "overlay_off", int(not r.get_active())))

        def on_title(text):
            title.set_text(text)
            win.set_title(text)
        nm = Adw.EntryRow(title=tr("Name"), text=g["name"], show_apply_button=True)
        nm.connect("apply", lambda r: self._on_rename(gid, r, on_title))

        ex = Adw.EntryRow(title=tr("Executable or launch command"), text=self._launch_text(g), show_apply_button=True)
        ex.connect("apply", lambda r: self._on_exe(gid, r))
        browse = Gtk.Button(icon_name="document-open-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat"], tooltip_text=tr("Choose a file…"))
        browse.connect("clicked", lambda _b: self._pick_exe(ex))
        ex.add_suffix(browse)

        # Les lignes de modification ne vivent PLUS dans la fiche : elles
        # composent le dialogue « Édition », rouvrable autant de fois qu'on veut
        # (le groupe est déplacé tel quel dans le dialogue du moment).
        rows = [nm, ex, st, tags, mn, sg, cover_row, hid, ovl]
        if g["store_tags"]:
            rows.append(Adw.ActionRow(title=tr("Store tags"),
                                      subtitle=GLib.markup_escape_text(", ".join(g["store_tags"].split(",")))))
        edit_group = Adw.PreferencesGroup(margin_top=6)
        for row in rows:
            edit_group.add(row)

        def refresh_infos(*_):
            """Fermeture d'« Édition » : la fiche reflète ce qui a changé dedans."""
            row = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
            if not row:
                return
            title.set_text(row["name"])
            win.set_title(row["name"])
            subtitle.set_text(self._lib_subtitle(gid, row["status"]))

        def cacher_croix(w):
            """Adw.Dialog ajoute toujours sa croix « fermer » en haut à droite (aucune
            API publique pour la désactiver) : on ne garde QUE le bouton Retour."""
            c = w.get_first_child()
            while c is not None:
                suivant = c.get_next_sibling()
                if isinstance(c, Gtk.Button) and _est_croix(c):
                    c.set_visible(False)
                else:
                    cacher_croix(c)
                c = suivant

        def on_edit(_b):
            dlg = Adw.Dialog(content_width=440, title=tr("Edit"))
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                           margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
            if (parent := edit_group.get_parent()) is not None:
                parent.remove(edit_group)  # dialogue précédent fermé : le groupe se repositionne
            body.append(edit_group)
            view = Adw.ToolbarView(content=Adw.Clamp(maximum_size=480, child=body))
            back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=tr("Back"),
                              css_classes=["flat"])
            back.connect("clicked", lambda _b2: dlg.close())  # retour à la fiche
            bar = Adw.HeaderBar()
            bar.pack_start(back)
            view.add_top_bar(bar)
            dlg.set_child(view)
            dlg.connect("closed", refresh_infos)
            dlg.connect("map", lambda *_: cacher_croix(dlg))  # la croix revient à chaque présentation
            dlg.present(win)
            cacher_croix(dlg)

        edit = Gtk.Button(halign=Gtk.Align.CENTER, css_classes=["pill"])
        edit_box = Gtk.Box(spacing=6)
        edit_box.append(Gtk.Image(icon_name="document-edit-symbolic"))
        edit_box.append(Gtk.Label(label=tr("Edit")))
        edit.set_child(edit_box)
        edit.connect("clicked", on_edit)

        # Durées HowLongToBeat : affichées depuis la base ; la récupération (réseau) ne part
        # que du bouton, jamais toute seule. Le temps restant tient compte du temps joué.
        hl_group = Adw.PreferencesGroup(margin_top=6)
        hl_row = Adw.ActionRow(title="HowLongToBeat", subtitle_lines=3)
        hl_btn = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat"], tooltip_text=tr("Fetch durations"))
        hl_row.add_suffix(hl_btn)
        hl_group.add(hl_row)

        def refresh_hltb():
            row = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
            text = H.summary(row) if row else ""
            if text:
                rem = H.remaining_minutes(row, P.playtime_min(self.con, gid))
                if rem is not None:
                    text += "\n" + (tr("Story: about {t} left", t=H.fmt_hours(rem)) if rem
                                    else tr("Story length reached"))
            hl_row.set_subtitle(GLib.markup_escape_text(text or tr("No data yet")))

        def on_hltb(_b):
            hl_btn.set_sensitive(False)
            hl_row.set_subtitle(tr("Fetching…"))

            def work():
                try:
                    con = P.db()
                    row = con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
                    msg = "" if H.fetch_hltb(con, row) else tr("Not found on HowLongToBeat")
                    con.close()
                except Exception as e:
                    msg = tr("Failed: {e}", e=e)
                GLib.idle_add(done, msg)

            def done(msg):
                hl_btn.set_sensitive(True)
                refresh_hltb()
                if msg:
                    self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))
                return False
            threading.Thread(target=work, daemon=True).start()
        hl_btn.connect("clicked", on_hltb)
        refresh_hltb()

        col_group = Adw.PreferencesGroup(title=tr("Collections"), margin_top=6)
        col_rows = []

        def fill_collections():
            for w in col_rows:
                col_group.remove(w)
            col_rows.clear()
            member = P.collections_of_game(self.con, gid)
            for c in sorted(P.list_collections(self.con), key=lambda c: c["auto_source"] != "favorite"):   # Favoris en tête
                if c["auto_source"] == "favorite":  # la seule collection automatique modifiable : une coche
                    row = Adw.ActionRow(title=GLib.markup_escape_text(self._col_label(c)))
                    check = Gtk.CheckButton(active=c["id"] in member, valign=Gtk.Align.CENTER)
                    check.connect("toggled", lambda b: (P.set_favorite(self.con, gid, b.get_active()),
                                                        self._build_lib()))   # étoile de la tuile + compteur
                    row.add_prefix(check)
                    row.set_activatable_widget(check)
                elif c["kind"] == "auto":  # lecture seule : simple indicateur, aucune option cliquable
                    if c["id"] not in member:
                        continue
                    row = Adw.ActionRow(title=GLib.markup_escape_text(self._col_label(c)), subtitle=tr("Automatic"))
                    row.add_prefix(Gtk.Image(icon_name="object-select-symbolic", valign=Gtk.Align.CENTER,
                                             css_classes=["success"]))
                else:
                    row = Adw.ActionRow(title=GLib.markup_escape_text(c["name"]))
                    check = Gtk.CheckButton(active=c["id"] in member, valign=Gtk.Align.CENTER)
                    check.connect("toggled", lambda b, cid=c["id"]: (
                        P.add_game_to_collection(self.con, cid, gid) if b.get_active()
                        else P.remove_game_from_collection(self.con, cid, gid)))
                    row.add_prefix(check)
                    row.set_activatable_widget(check)
                col_group.add(row)
                col_rows.append(row)
            entry = Adw.EntryRow(title=tr("New collection…"), show_apply_button=True)

            def on_apply(r):
                t = r.get_text().strip()
                if not t:
                    return
                try:
                    cid = P.add_collection(self.con, t)
                except ValueError:
                    key = t.casefold()
                    cid = next(r["id"] for r in self.con.execute("SELECT id, name FROM collections")
                               if r["name"].strip().casefold() == key)
                P.add_game_to_collection(self.con, cid, gid)
                r.set_text("")
                fill_collections()
            entry.connect("apply", on_apply)
            col_group.add(entry)
            col_rows.append(entry)

        fill_collections()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=6, margin_bottom=24, margin_start=18, margin_end=18)
        sv_group = self._saves_group(gid)
        for w in (cover, title, subtitle, play, edit, actions, hl_group, sv_group, col_group):
            if w is not None:
                box.append(w)
        body = Gtk.ScrolledWindow(child=Adw.Clamp(maximum_size=480, child=box), vexpand=True,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(Adw.HeaderBar(title_widget=Gtk.Label()))
        win.set_child(view)

        def on_key(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                win.close()
                return True
            return False
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", on_key)
        win.add_controller(key)
        win.connect("closed", self._on_game_closed)
        win.present(self)

    # ---------- aller aux pages du jeu depuis sa fiche ----------
    def _goto_retro_game(self, g, win):
        """Rétrospective ciblée sur le jeu : c'est le champ de recherche qui porte le filtre."""
        win.close()
        self._retro_search.set_text(g["name"])
        self._on_retro_search(self._retro_search)  # on ne dépend pas du délai d'émission du SearchEntry
        self.stack.set_visible_child_name("retro")

    def _goto_note_game(self, gid, win):
        """Notes du jeu : la liste est défiltrée pour que la ligne existe, puis sélectionnée."""
        win.close()
        self.notes_search.set_text("")   # un filtre oublié ne doit pas cacher le jeu demandé
        self.notes_only.set_active(False)
        self._fill_notes_list()
        row = self._note_rows.get(gid)
        if row is not None:
            self.notes_list.select_row(row)     # → `_on_note_selected` → `_show_note`
        elif self.notes_game_id != gid:
            self._flush_note()
            self._show_note(gid)  # jeu masqué par la bibliothèque : l'éditeur s'ouvre quand même
        self.stack.set_visible_child_name("notes")

    def _fetch_ach_game(self, gid, win, btn):
        """Télécharge les succès Steam/GOG du jeu puis ouvre sa page Succès."""
        btn.set_sensitive(False)
        self.toasts.add_toast(Adw.Toast.new(tr("Fetching…")))

        def work():
            try:
                con = P.db()
                n = P.fetch_remote_achievements(con, gid)
                con.close()
                msg = "" if n else tr("This game has no achievements")
            except Exception as e:
                n, msg = 0, tr("Failed: {e}", e=e)
            GLib.idle_add(done, n, msg)

        def done(n, msg):
            btn.set_sensitive(True)
            if msg:
                self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))
            if n:
                self._goto_ach_game(gid, win)
            return False
        threading.Thread(target=work, daemon=True).start()

    def _goto_ach_game(self, gid, win):
        """Succès du même acquis : recherche vidée, liste remplie, ligne sélectionnée."""
        win.close()
        self.ach_game_search.set_text("")
        self._fill_ach_list()
        row = self._ach_row_by_gid.get(gid)
        if row is not None:
            self.ach_list.select_row(row)       # → `_on_ach_game_selected` → `_show_ach_game`
        else:
            self._show_ach_game(gid)
        self.stack.set_visible_child_name("achievements")

    def _maj_session_bar(self):
        """La barre « Jeu en cours » reflète la base : visible ssi une session est
        ouverte (la plus récente s'il en reste plusieurs héritées)."""
        r = self.con.execute(
            "SELECT s.id, g.name FROM sessions s JOIN games g ON g.id=s.game_id "
            "WHERE s.ended=0 ORDER BY s.id DESC LIMIT 1").fetchone()
        self.session_sid = r["id"] if r else None
        self.session_bar.set_visible(r is not None)
        if r is not None:
            self.session_lbl.set_text(tr("Playing now: {game}", game=r["name"]))

    def _on_end_session(self, _b):
        """Frontière manuelle : la session se clôt à la main, comme l'aurait fait
        la sortie du jeu si elle était observable (jeu web chez itch, par ex.)."""
        if self.session_sid is not None:
            P.close_session(self.con, self.session_sid)
            self._backup_after_session(self.session_sid)
        self._maj_session_bar()
        self.toasts.add_toast(Adw.Toast.new(tr("Session ended")))

    def _quick_launch(self, gid):
        g = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        ok = P.launch(self.con, g, on_exit=self._on_game_exit, on_fail=self._launch_failed)
        self._maj_session_bar()  # session ouverte par ce lancement, précédente closee par lui
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(
            tr("▶ Launched. Have fun!") if ok else tr("Couldn't launch: is the game still installed?"))))

    def launch_named(self, name):
        """Lancement demandé de l'extérieur (`--launch`), par le nom exact du jeu."""
        r = self.con.execute("SELECT id FROM games WHERE removed=0 AND installed=1 AND name=? COLLATE NOCASE "
                             "ORDER BY hidden, last_played DESC", (name,)).fetchone()
        if r is None:
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(
                tr("No installed game named “{name}”", name=name))))
            return
        self._quick_launch(r["id"])

    def _launch_failed(self, msg):
        """Le lanceur est sorti en erreur juste après le démarrage (appelé depuis un fil)."""
        GLib.idle_add(lambda: self.toasts.add_toast(Adw.Toast.new(
            GLib.markup_escape_text(tr("Launch failed: {e}", e=msg[:200])))) and False)

    def _install(self, gid):
        """Ouvre l'installation chez le lanceur. Ludodex ne peut pas savoir si elle
        aboutit : Steam écrit l'`appmanifest` quand le téléchargement est fini, et c'est
        l'importation suivante qui bascule le jeu en installé — d'où le rappel."""
        g = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        if not g:
            return
        if g["source"] == "retroarch":
            self._reinstall_retroarch(g)
            return
        if not P.install(g):
            msg = tr("Couldn't open the installation")
        elif g["source"] == "heroic":  # Heroic n'ouvre que sa fenêtre : voir `install_command`
            msg = tr("Heroic opened · install “{name}” from there", name=g["name"])
        else:
            msg = tr("Installation opened · the library updates on the next import")
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))

    def _reinstall_retroarch(self, g):
        """RetroArch : rien à télécharger — la ROM retourne dans sa playlist. Encore
        sur le disque, elle y retourne tout de suite ; disparue (déplacée, ou effacée
        par une ancienne version de Ludodex), on demande le fichier à employer."""
        def fait(ok):
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(
                tr("“{name}” is back in RetroArch", name=g["name"]) if ok
                else tr("Couldn't add the game back to RetroArch"))))
            if ok:
                self._build_lib()
                self._refresh_collections()

        try:
            content = json.loads(g["ext_id"])["content"]
        except (ValueError, KeyError, TypeError):
            return fait(False)
        rom = content.split("#")[0]
        if os.path.isfile(rom):
            return fait(P.retroarch_reinstall(self.con, g))
        dlg = Gtk.FileDialog(title=tr("Where is the ROM of “{name}”?", name=g["name"]))
        dossier = os.path.dirname(rom)
        if os.path.isdir(dossier):
            dlg.set_initial_folder(Gio.File.new_for_path(dossier))

        def choisi(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return                          # fenêtre fermée : rien à dire
            fait(P.retroarch_reinstall(self.con, g, f.get_path()))
        dlg.open(self, None, choisi)

    def _on_uninstall(self, gid, win):
        """Confirmation destructrice avant de retirer les fichiers.

        On ne touche à rien en base : Steam réclame sa propre validation et on ne saura
        pas si elle a été donnée — la fiche ne bascule qu'à la prochaine importation,
        quand l'`appmanifest` aura disparu."""
        g = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        if not g:
            return
        body = (tr("It is removed from RetroArch's playlists; its ROM stays on your disk. "
                   "The game stays in Ludodex until the next import.") if g["source"] == "retroarch"
                else tr("Its files leave your computer. The game stays in Ludodex until the next import."))
        dlg = Adw.AlertDialog(heading=tr("Uninstall “{name}”?", name=g["name"]), body=body)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("uninstall", tr("Uninstall"))
        dlg.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp != "uninstall":
                return
            msg = (tr("Uninstallation opened · the library updates on the next import") if P.uninstall(g)
                   else tr("Couldn't open the uninstallation"))
            self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))
            win.close()
        dlg.connect("response", on_resp)
        dlg.present(win)

    def _on_delete_game(self, gid, win):
        """Confirmation destructrice, puis la fiche et tout ce qu'elle porte disparaissent."""
        g = self.con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        if not g:
            return
        dlg = Adw.AlertDialog(heading=tr("Delete “{name}”?", name=g["name"]),
                              body=tr("It is removed from Ludodex with its sessions, notes and achievements. "
                                      "If it is still on a platform, the next import adds it back as a new game."))
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("delete", tr("Delete"))
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp != "delete":
                return
            P.delete_game(self.con, gid)
            win.close()  # → `_on_game_closed` rebâtit la grille et les collections
            self._refresh_covers_summary()  # le dénominateur du « X/Y » vient de bouger
        dlg.connect("response", on_resp)
        dlg.present(win)

    def _on_auto_collection(self, row, _p, source):
        P.set_auto_collection_enabled(self.con, source, row.get_active())
        if source == "favorite":
            self._build_lib()          # les étoiles des tuiles apparaissent / disparaissent
        else:
            self._refresh_collections()

    def _on_import_source(self, row, _p, source):
        """Une plateforme désactivée disparaît partout (rien n'est supprimé) ; réactiver la restaure."""
        P.set_import_off(self.con, source, not row.get_active())
        sw = self._auto_rows.get(source) if self._auto_rows else None
        if sw is not None:
            sw.set_visible(P.source_enabled(self.con, source))
        self._build_lib()
        self._refresh_moods()
        self._refresh_retro()
        self._refresh_collections()
        self._refresh_covers_summary()  # le compte des couvertures suit les plateformes affichées

    def _on_import(self, *_):
        moved = P.import_all(self.con)
        self._build_lib()
        self._refresh_moods()
        self._fetch_tags_bg()  # mots clés des nouveaux jeux itch.io / Steam
        self._fetch_covers_bg()
        msg = tr("Library imported")
        if moved:
            msg += " · " + tr("{n} paused", n=len(moved))
        self.toasts.add_toast(Adw.Toast.new(msg))
