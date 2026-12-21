"""main.py — fenêtre principale (Win) et application (App)."""
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

import picker as P
from i18n import available, get_lang, tr
from .theme import _install_css, assurer_icones
from .pickview import PickViewMixin
from .library import LibraryMixin
from .retrospec import RetroMixin
from .notes import NotesMixin
from .achievements import AchievementsMixin
from .wishlist import WishlistMixin
from .speedrun import ICON as SPEEDRUN_ICON, SpeedrunMixin
from .settingsui import SettingsMixin
from .libshare import LibShareMixin
from .saves import SavesMixin

MODULES = ("pick", "retro", "notes", "achievements", "speedrun", "wishlist")  # ordre CANONIQUE de la barre de navigation


class Win(PickViewMixin, LibraryMixin, RetroMixin, NotesMixin, AchievementsMixin, WishlistMixin, SpeedrunMixin,
          SettingsMixin, LibShareMixin, SavesMixin,
          Adw.ApplicationWindow):

    def __init__(self, app, do_import=True):
        super().__init__(application=app, title="Ludodex", default_width=1000, default_height=720)
        self.set_icon_name("io.github.AdrienPiechocki.Ludodex")  # le logo (manette) : fenêtre, alt-tab, barre des tâches
        _install_css()
        assurer_icones()
        self.con = P.db()
        moved = P.import_all(self.con) if do_import else []  # met aussi à jour temps de jeu, sessions et rangement
        self.pool, self.current, self._tires = [], None, set()
        self.mood_selected, self._mood_opts = set(), None
        self.show_hidden = P.get_setting(self.con, "show_hidden") == "1"  # réglage mémorisé
        self.show_not_installed = P.shows_not_installed(self.con)  # jeux possédés non installés
        self.pick_owned = P.pick_owned(self.con)  # tirage : prendre en compte les non installés
        self.hide_short_min = P.hide_short_min(self.con)  # frise : seuil (min) sous lequel une session est masquée
        self.mood_mode = P.get_setting(self.con, "mood_match") or "any"  # tags : « any » (OU) ou « all » (ET)
        self.exclude_selected = P.excluded_tags(self.con)  # tags écartés du tirage (réglage mémorisé)

        stack = Adw.ViewStack()
        self.stack = stack
        self._page_meta = {"pick": (tr("Pick"), "media-playlist-shuffle-symbolic"),
                           "lib": (tr("Library"), "view-grid-symbolic"),
                           "retro": (tr("Retrospective"), "document-open-recent-symbolic"),
                           "notes": (tr("Notes"), "document-edit-symbolic"),
                           "achievements": (tr("Achievements"), "starred-symbolic"),
                           "speedrun": (tr("Speedrun"), SPEEDRUN_ICON),
                           "wishlist": (tr("Wishlist"), "emblem-favorite-symbolic")}
        self.lib_sort = P.get_setting(self.con, "lib_sort")
        if self.lib_sort not in ("name", "recent", "played"):
            self.lib_sort = "name"
        self.lib_filter = "all"
        # regroupement en trois paliers (installés > non installés > masqués) :
        # coché par défaut — seule une valeur explicite « 0 » le désactive
        self.lib_group = P.get_setting(self.con, "lib_group") != "0"
        # bandeaux de pochette (DEMO, EARLY ACCESS) : affichés par défaut
        self.ribbon_demo = P.get_setting(self.con, "ribbon_demo") != "0"
        self.ribbon_ea = P.get_setting(self.con, "ribbon_ea") != "0"
        self.col_selected, self.col_game_ids, self._building_cols = set(), set(), False
        self.col_excluded, self.col_excluded_ids = set(), set()
        self._tiles, self._cover_queue, self._tex_cache, self._lib_gen = [], [], {}, 0
        # toutes les pages sont construites (leur état sert ailleurs) ; seuls les modules
        # activés sont ajoutés à la barre
        self._pages = {"pick": self._build_pick(), "lib": self._build_library_page(),
                       "retro": self._build_retro_page(), "notes": self._build_notes_page(),
                       "achievements": self._build_achievements_page(),
                       "speedrun": self._build_speedrun_page(),
                       "wishlist": self._build_wishlist_page()}
        # le sélecteur doit exister avant _sync_modules : il se détache et se rebranche
        # à chaque reconstruction de la barre
        self._switcher = Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        self._sync_modules()
        stack.connect("notify::visible-child-name", self._on_page_changed)
        self._build_lib()

        # L'en-tête ne garde que l'import, les onglets et les réglages : les
        # commandes de la bibliothèque (recherche, tri, filtre, non-installés,
        # ajout) vivent dans la barre au-dessus des tuiles, sur la page elle-même
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=tr("Import games"))
        refresh.connect("clicked", self._on_import)
        header = Adw.HeaderBar(title_widget=self._switcher)
        header.pack_start(refresh)
        settings = Gtk.Button(icon_name="preferences-system-symbolic", tooltip_text=tr("Settings"))
        settings.connect("clicked", self._open_settings)
        header.pack_end(settings)
        self._on_page_changed()
        self._settings_win = None

        self.toasts = Adw.ToastOverlay(child=stack)
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        self.set_content(view)
        shortcuts = Gtk.ShortcutController()
        shortcuts.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>f"),
                                                Gtk.CallbackAction.new(self._toggle_search)))
        self.add_controller(shortcuts)
        self._fetch_tags_bg()
        self._fetch_covers_bg()
        self._sync_wishlist_bg()
        self._fetch_wl_covers_bg()
        self.connect("notify::is-active", lambda w, _p: w.is_active() and self._refresh_stats())
        self.connect("notify::is-active", lambda w, _p: w.is_active()
                     and self.stack.get_visible_child_name() == "speedrun" and self._refresh_speedrun())
        self.connect("close-request", self._on_close)
        if moved:
            self.toasts.add_toast(Adw.Toast.new(tr("{n} inactive game(s) set to paused", n=len(moved))))

    def _add_page(self, name):
        title, icon = self._page_meta[name]
        self.stack.add_titled_with_icon(self._pages[name], name, title, icon)

    def _sync_modules(self):
        """N'affiche que les modules activés, TOUJOURS dans l'ordre canonique
        (bibliothèque en tête, puis choix, rétrospective, notes, succès), en
        conservant la page courante si elle est toujours disponible.

        Un `Adw.ViewStack` ne sait qu'APPENDRE ses pages : sans reconstruction,
        un module ré-activé revient systématiquement en DERNIER de la barre de
        navigation, et chaque aller-retour le fait glisser d'un cran de plus.
        Insérer à une position n'est pas possible ici : PyGObject n'expose pas
        `adw_view_stack_insert_before` (écrasée par `GtkWidget.insert_before`,
        qui ne fait rien de tel) et `AdwViewStackPage:visible` n'est pas
        honoré par le sélecteur. D'où la reconstruction complète — MAIS en
        détachant d'abord le `Adw.ViewSwitcher` : laisser un sélecteur branché
        pendant que son modèle de pages se vide plante libadwaita (SIGSEGV)
        dans environ six cas sur dix, d'où l'implémentation incrémentale de
        départ."""
        want = ["lib"] + [n for n in MODULES if P.module_enabled(self.con, n)]
        pages = self.stack.get_pages()
        actuel = [pages.get_item(i).get_name() for i in range(pages.get_n_items())]
        if actuel == want:
            return                      # rien n'a bougé : pas de reconstruction inutile
        keep = self.stack.get_visible_child_name()
        self._switcher.set_stack(None)  # le sélecteur lâche le stack pendant la reconstruction
        for name in actuel:
            self.stack.remove(self.stack.get_child_by_name(name))
        for name in want:
            self._add_page(name)
        self.stack.set_visible_child_name(keep if keep in want else "lib")
        self._switcher.set_stack(self.stack)
        self._on_page_changed()

    def _on_close(self, *_):
        P.close_open_sessions(self.con)  # fin de session = durée enregistrée
        self._flush_note()               # une note en cours d'édition est enregistrée
        return False

    def _on_game_exit(self, sid):
        """Le processus d'un jeu que nous avons lancé vient de se terminer : sa
        session se clôt ici, sur le FIL PRINCIPAL — le fil d'attente (un autre
        fil) ne touche jamais à la connexion, et la session a pu être fermée
        entre-temps (fermeture de l'application, lancement suivant) : le cœur
        s'en charge, `close_session` est sans effet dans ce cas."""
        def cloture():
            P.close_session(self.con, sid)
            self._maj_session_bar()  # « Jeu en cours » disparaît avec la session
            self._backup_after_session(sid)
            return False
        GLib.idle_add(cloture)

    def _present(self):
        """Présente la fenêtre — maximisée. Démarrage comme reconstruction après
        changement de langue : deux chemins, une seule façon d'ouvrir."""
        self.present()
        self.maximize()


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="io.github.AdrienPiechocki.Ludodex",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("launch", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             tr("Launch this installed game"), tr("GAME"))

    def do_activate(self):
        if (ancienne := self.props.active_window) is None:
            Win(self)._present()   # démarrage : ouverture maximisée
        else:
            ancienne.present()     # réactivation d'une instance déjà ouverte : on ne rebascule pas

    def do_command_line(self, cl):
        """`--launch "Nom"` : lance le jeu par le même chemin que le bouton « Jouer » (session,
        overlay). Si Ludodex tourne déjà, la demande arrive à cette instance."""
        self.activate()
        nom = cl.get_options_dict().lookup_value("launch", GLib.VariantType.new("s"))
        if nom is not None:
            self.props.active_window.launch_named(nom.get_string())
        return 0


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
