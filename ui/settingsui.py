"""settingsui.py — fenêtre de réglages et récupération des couvertures (SteamGridDB, Steam, IGDB)."""
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango

import picker as P
from core import saves as S
from core import hltb as H
from core import live as LIVE
from core.owner import MAX_LEN, owner, set_owner
from i18n import available, get_lang, tr


class SettingsMixin:

    def _open_settings(self, *_):
        # Trois onglets fixes — Général / Modules / Connexions : le contenu ne dépend
        # plus de la page principale active, chaque réglage vit à son onglet.
        if self._settings_win:
            return self._settings_win.present(self)
        self._module_sw = self._import_sw = self._auto_rows = None
        self._hide_short_scale = self._hide_short_row = None
        self._retro_enable_sw = None
        self._lib_group = self._auto_group = self._retro_group = None
        self._show_hidden_chk = self._group_games_chk = None
        self._ach_show_hidden_chk = self._ach_show_hidden_row = None
        self._ra_user_row = self._ra_key_row = None
        self._ra_sync_row = self._ra_enabled_sw = None   # groupes réouvrables à l'identique
        self._steam_key_row = self._steam_id_row = None
        self._steam_sync_row = self._steam_enabled_sw = self._steam_sync_btn = None
        self._gog_account_row = self._gog_code_row = self._gog_sync_row = None
        self._gog_enabled_sw = self._gog_sync_btn = self._gog_login_btn = None
        self._notes_group = self._notes_font_spin = None   # curseur réaffiché à l'identique
        self._settings_stack = self._settings_switcher = self._settings_overlay = None

        # L'ossature : trois pages empilées sous un sélecteur d'onglets porté par
        # l'en-tête (le même motif que la fenêtre principale), les toasts DANS le
        # dialogue — une notification qui se perdrait derrière ne dirait rien.
        stack = Adw.ViewStack(vexpand=True, hexpand=True)
        pages = {}
        for name, cle, icone in (("general", "General", "preferences-system-symbolic"),
                                 ("modules", "Modules", "view-grid-symbolic"),
                                 ("connections", "Connections", "network-workgroup-symbolic")):
            pg = Adw.PreferencesPage()
            stack.add_titled_with_icon(pg, name, tr(cle), icone)
            pages[name] = pg
        switcher = Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        overlay = Adw.ToastOverlay(child=stack)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar(title_widget=switcher))
        toolbar.set_content(overlay)
        self._settings_stack, self._settings_switcher, self._settings_overlay = stack, switcher, overlay

        # --- onglet Général : langue, puis plateformes à importer ---
        page = pages["general"]
        lang_group = Adw.PreferencesGroup()
        langs = available()  # une entrée par fichier lang/*.json, nommée dans sa propre langue
        lang_row = Adw.ComboRow(title=tr("Language"), model=Gtk.StringList.new([n for _, n in langs]),
                                selected=[c for c, _ in langs].index(get_lang()))
        lang_row.connect("notify::selected", self._on_lang)  # connecté après le choix initial : pas de faux déclenchement
        lang_group.add(lang_row)
        page.add(lang_group)

        imp_group = Adw.PreferencesGroup(
            title=tr("Platforms to import"),
            description=tr("Uncheck a platform to hide its games everywhere; nothing is deleted."))
        self._import_sw = {}
        for src, label in P.IMPORT_SOURCES:
            sw = Adw.SwitchRow(title=tr(label), active=P.source_enabled(self.con, src))
            sw.connect("notify::active", self._on_import_source, src)
            imp_group.add(sw)
            self._import_sw[src] = sw
        page.add(imp_group)

        # --- onglet Modules : quels écrans existent, puis le réglage de chacun ---
        page = pages["modules"]
        mod_group = Adw.PreferencesGroup(
            title=tr("Modules"),
            description=tr("Hide a screen from the main window. Nothing is deleted."))
        self._module_sw = {}
        for name, label in (("pick", "Pick"), ("retro", "Retrospective"), ("notes", "Notes"),
                            ("achievements", "Achievements"), ("speedrun", "Speedrun"),
                            ("wishlist", "Wishlist")):
            sw = Adw.SwitchRow(title=tr(label), active=P.module_enabled(self.con, name))
            sw.connect("notify::active", self._on_module, name)
            mod_group.add(sw)
            self._module_sw[name] = sw
        page.add(mod_group)

        # Bibliothèque : le masquage des jeux. Les non-installés, eux, ont leur œil
        # dans la barre d'outils — un seul pilote, plus deux cases à tenir d'accord.
        self._lib_group = lib_group = Adw.PreferencesGroup(title=tr("Library"))
        chk = Gtk.CheckButton(active=self.show_hidden, valign=Gtk.Align.CENTER)
        chk.connect("toggled", self._on_show_hidden)
        chk_row = Adw.ActionRow(title=tr("Show hidden games"), activatable_widget=chk)
        chk_row.add_prefix(chk)
        lib_group.add(chk_row)
        self._show_hidden_chk = chk  # référence pour les tests
        # ordre de la grille : trois paliers — coché par défaut
        gchk = Gtk.CheckButton(active=self.lib_group, valign=Gtk.Align.CENTER)
        gchk.connect("toggled", self._on_group_games)
        grow = Adw.ActionRow(title=tr("Group games"),
                             subtitle=tr("Installed, then not installed, then hidden"),
                             activatable_widget=gchk)
        grow.add_prefix(gchk)
        lib_group.add(grow)
        self._group_games_chk = gchk  # référence pour les tests
        for key, label, attr in (("ribbon_demo", "“Demo” banner on covers", "ribbon_demo"),
                                 ("ribbon_ea", "“Early Access” banner on covers", "ribbon_ea")):
            sw = Adw.SwitchRow(title=tr(label), active=getattr(self, attr))
            sw.connect("notify::active", self._on_ribbon, key, attr)
            lib_group.add(sw)
            setattr(self, f"_{attr}_sw", sw)  # références pour les tests
        page.add(lib_group)

        saves_group = Adw.PreferencesGroup(title=tr("Saves"))
        sw = Adw.SwitchRow(title=tr("Back up saves after each session"),
                           subtitle=tr("Needs Ludusavi, except for RetroArch games") if S.command() is None else "",
                           active=S.auto_enabled(self.con))
        sw.connect("notify::active",
                   lambda r, _p: P.set_setting(self.con, "saves_auto", "1" if r.get_active() else "0"))
        saves_group.add(sw)
        kept = Adw.SpinRow.new_with_range(S.KEEP_MIN, S.KEEP_MAX, 1)
        kept.set_title(tr("Versions kept per game"))
        kept.set_subtitle(tr("Older ones are removed at the game's next backup"))
        kept.set_value(S.kept_limit(self.con))
        kept.connect("notify::value", lambda r, _p: P.set_setting(self.con, "saves_keep", str(int(r.get_value()))))
        saves_group.add(kept)
        archive = Adw.ActionRow(title=tr("All saved versions (.zip)"),
                                subtitle=tr("Importing adds versions, nothing is overwritten"))
        for label, action in ((tr("Export"), self._on_saves_export), (tr("Import"), self._on_saves_import)):
            btn = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
            btn.connect("clicked", action)
            archive.add_suffix(btn)
        saves_group.add(archive)
        page.add(saves_group)

        self._auto_group = auto_group = Adw.PreferencesGroup(title=tr("Collections"))
        self._auto_rows = {}
        for src, label in sorted(P.AUTO_SOURCES + P.AUTO_FEATURES, key=lambda sl: sl[0] != "favorite"):   # Favoris en tête
            sw = Adw.SwitchRow(title=tr(label), active=P.auto_collection_enabled(self.con, src))
            sw.connect("notify::active", self._on_auto_collection, src)
            auto_group.add(sw)
            self._auto_rows[src] = sw
            if src != "custom" and not P.source_enabled(self.con, src):
                sw.set_visible(False)  # plateforme désactivée → sa collection auto disparaît aussi
        page.add(auto_group)

        # Rétrospective : le seuil des sessions courtes, puis les frises visibles
        self._retro_group = retro_group = Adw.PreferencesGroup(title=tr("Retrospective"))
        rscale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, digits=0, draw_value=True,
                           value_pos=Gtk.PositionType.RIGHT, valign=Gtk.Align.CENTER, width_request=180)
        rscale.set_round_digits(0)
        rscale.set_adjustment(Gtk.Adjustment(lower=0, upper=15, step_increment=1, page_increment=1))
        rscale.set_value(self.hide_short_min)
        rrow = Adw.ActionRow(title=self._hide_short_label(self.hide_short_min),
                             subtitle=tr("In the timelines"))
        rrow.add_suffix(rscale)

        def _on_scale(scale, row=rrow):
            v = int(scale.get_value())
            row.set_title(self._hide_short_label(v))
            self._on_hide_short(v)

        rscale.connect("value-changed", _on_scale)
        retro_group.add(rrow)
        top_spin = Adw.SpinRow.new_with_range(P.RETRO_TOP_MIN, P.RETRO_TOP_MAX, 1)
        top_spin.set_title(tr("Games in the top"))
        top_spin.set_subtitle(tr("In “What — time breakdown”"))
        top_spin.set_value(P.retro_top(self.con))
        top_spin.connect("notify::value", self._on_retro_top)   # connecté après la valeur initiale
        retro_group.add(top_spin)
        self._retro_top_spin = top_spin   # référence pour les tests
        page.add(retro_group)
        self._hide_short_scale = rscale  # références pour les tests
        self._hide_short_row = rrow

        timelines = Adw.PreferencesGroup(title=tr("Timelines"))
        self._retro_enable_sw = {}
        for kind, label in (("week", "This week"), ("month", "This month"), ("year", "This year")):
            sw = Adw.SwitchRow(title=tr(label), active=P.retro_enabled(self.con, kind))
            sw.connect("notify::active", self._on_retro_enable, kind)
            timelines.add(sw)
            self._retro_enable_sw[kind] = sw
        page.add(timelines)

        # Notes : la taille du texte
        notes_group = Adw.PreferencesGroup(title=tr("Notes"))
        spin = Adw.SpinRow.new_with_range(8, 40, 1)
        spin.set_title(tr("Text size"))
        spin.set_subtitle(tr("In points"))
        spin.set_value(self.notes_font_size)
        spin.connect("notify::value", self._on_notes_font)  # connecté après la valeur initiale
        notes_group.add(spin)
        page.add(notes_group)
        self._notes_group = notes_group   # référence pour les tests
        self._notes_font_spin = spin

        # Overlay en jeu : le réglage maître (le détail se règle dans l'overlay lui-même, via ⚙)
        ov_group = Adw.PreferencesGroup(
            title=tr("Overlay"),
            description=tr("Clock, achievement pop-ups, notes and Rewind drawn over the game by a separate "
                           "process — nothing is injected into the game. Open it with Shift+Tab, or "
                           "bind a key to «ludodex-overlay --toggle» (see the README)."))
        ov_row = Adw.SwitchRow(title=tr("Show the overlay when a game starts"),
                               active=P.overlay.enabled(self.con))
        ov_row.connect("notify::active", self._on_overlay_enabled)
        ov_group.add(ov_row)
        # Widgets de l'overlay (overlay.json) : pris en compte au prochain lancement de l'overlay.
        from overlay import config as ov_config
        widgets = Adw.ExpanderRow(title=tr("Overlay widgets"),
                                  subtitle=tr("Taken into account the next time the overlay starts"))
        ov_cfg = ov_config.load()
        self._overlay_widget_rows = {}
        for key, title, sub in (
                ("clock", tr("Clock"), tr("Time, session, stopwatch, countdown, break reminders")),
                ("achievements", tr("Achievements"), tr("Unlock pop-ups and the achievement list")),
                ("tracked", tr("Tracked achievements"), tr("Pinned achievements and their progress")),
                ("notes", tr("Notes"), tr("The game's notes, editable")),
                ("rewind", tr("Rewind"), tr("Replay buffer, clips and screenshots (gpu-screen-recorder)")),
                ("speedrun", tr("Speedrun"), tr("Timer, splits and auto-splitter"))):
            row = Adw.SwitchRow(title=title, subtitle=sub, active=ov_cfg["widgets"][key]["enabled"])
            row.connect("notify::active", self._on_overlay_widget, key)
            widgets.add_row(row)
            self._overlay_widget_rows[key] = row
        self._sync_overlay_widget_rows()
        ov_group.add(widgets)
        ov_group.add(self._build_shortcut_rows())
        page.add(ov_group)
        self._overlay_row = ov_row   # référence pour les tests

        # Succès : le masquage des succès secrets
        ach_group = Adw.PreferencesGroup(title=tr("Achievements"))
        chk = Gtk.CheckButton(active=P.show_hidden(self.con), valign=Gtk.Align.CENTER)
        chk.connect("toggled", self._on_ach_show_hidden)
        chk_row = Adw.ActionRow(title=tr("Reveal hidden achievements"),
                                subtitle=tr("Names and descriptions shown, even while locked"),
                                activatable_widget=chk)
        chk_row.add_prefix(chk)
        ach_group.add(chk_row)
        self._ach_show_hidden_chk = chk  # référence pour les tests
        self._ach_show_hidden_row = chk_row  # référence pour les tests
        page.add(ach_group)

        # --- onglet Connexions : SteamGridDB, puis RetroAchievements et Steam ---
        page = pages["connections"]
        group = Adw.PreferencesGroup(
            title=tr("Covers (SteamGridDB)"),
            description=tr("Generate the API key in your account preferences on steamgriddb.com."))
        self.key_row = Adw.PasswordEntryRow(title=tr("API key"), text=P.sgdb_key(), show_apply_button=True)
        self.key_row.connect("apply", self._on_key)
        group.add(self.key_row)
        self.cover_row = Adw.ActionRow(title=tr("Covers"), subtitle=self._covers_summary())
        self.cover_btn = Gtk.Button(label=tr("Fetch"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.cover_btn.connect("clicked", self._on_covers)
        self.cover_btn.set_sensitive(not getattr(self, "_covering", False))   # récupération encore en cours
        self.cover_row.add_suffix(self.cover_btn)
        group.add(self.cover_row)
        page.add(group)

        # IGDB : dernier recours, seulement pour les jeux sans jaquette SteamGridDB ni Steam.
        igdb_group = Adw.PreferencesGroup(
            title=tr("Covers (IGDB, fallback)"),
            description=tr("Only used for games that have no SteamGridDB or Steam cover. "
                           "Free Twitch application credentials: api-docs.igdb.com."))
        cid, secret = P.igdb_credentials()
        self.igdb_id_row = Adw.PasswordEntryRow(title=tr("Client ID"), text=cid, show_apply_button=True)
        self.igdb_secret_row = Adw.PasswordEntryRow(title=tr("Client secret"), text=secret, show_apply_button=True)
        for row in (self.igdb_id_row, self.igdb_secret_row):
            row.connect("apply", self._on_igdb)
            igdb_group.add(row)
        page.add(igdb_group)

        # HowLongToBeat : sans clé ni compte, mais c'est un service tiers — rien n'est
        # récupéré tant que ce bouton (ou la fiche d'un jeu) n'est pas pressé.
        hl_group = Adw.PreferencesGroup(
            title="HowLongToBeat",
            description=tr("Story / extras / 100 % durations, kept locally. Game names are sent to "
                           "howlongtobeat.com only when you press Fetch."))
        self.hltb_row = Adw.ActionRow(title=tr("Durations"), subtitle=self._hltb_summary())
        self.hltb_btn = Gtk.Button(label=tr("Fetch"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.hltb_btn.connect("clicked", self._on_hltb)
        self.hltb_btn.set_sensitive(not getattr(self, "_hltbing", False))
        self.hltb_row.add_suffix(self.hltb_btn)
        hl_group.add(self.hltb_row)
        page.add(hl_group)

        # Le compte RetroAchievements (source unique avec le dialogue de la page).
        ra_group = Adw.PreferencesGroup(
            title="RetroAchievements",
            description=tr("The key is on your account's control panel page "
                           "(retroachievements.org/controlpanel.php)."))
        # Coupé : plus aucun succès RA affiché nulle part, les jeux RA-seuls
        # quittent la liste de gauche, aucun appel réseau — et le groupe
        # s'éteint sous les yeux plutôt que de rester cliquable pour rien.
        enabled = P.ra_enabled(self.con)
        sw = Adw.SwitchRow(title=tr("Use RetroAchievements"),
                           subtitle=tr("Show and sync achievements from retroachievements.org"),
                           active=enabled)
        sw.connect("notify::active", self._on_ra_enabled)
        ra_group.add(sw)
        self._ra_enabled_sw = sw  # référence pour les tests
        user_row = Adw.EntryRow(title=tr("Username"), text=P.ra_user(self.con),
                                show_apply_button=True)
        user_row.connect("apply", self._on_ra_credentials)
        ra_group.add(user_row)
        key_row = Adw.PasswordEntryRow(title=tr("Web API key"), text=P.ra_key(self.con),
                                       show_apply_button=True)
        key_row.connect("apply", self._on_ra_credentials)
        ra_group.add(key_row)
        sync_row = Adw.ActionRow(title=tr("Link my games"),
                                 subtitle=tr("Match your played games and download "
                                             "their achievements"))
        sync_btn = Gtk.Button(label=tr("Sync account"), valign=Gtk.Align.CENTER,
                              css_classes=["suggested-action"])
        sync_btn.connect("clicked", self._on_ra_sync)
        sync_row.add_suffix(sync_btn)
        ra_group.add(sync_row)
        for w in (user_row, key_row, sync_row):
            w.set_sensitive(enabled)
        self._ra_user_row, self._ra_key_row, self._ra_sync_row = user_row, key_row, sync_row
        page.add(ra_group)

        # Même chose pour Steam : une troisième source de succès, coupable
        # d'un trait. « Steam » est une marque : comme « RetroAchievements »,
        # le titre de groupe n'est pas traduit.
        st_group = Adw.PreferencesGroup(
            title="Steam",
            description=tr("The key can be generated on steamcommunity.com/dev/apikey."))
        st_enabled = P.steam_enabled(self.con)
        st_sw = Adw.SwitchRow(title=tr("Use Steam achievements"),
                              subtitle=tr("Show and sync achievements from your Steam account"),
                              active=st_enabled)
        st_sw.connect("notify::active", self._on_steam_enabled)
        st_group.add(st_sw)
        self._steam_enabled_sw = st_sw  # référence pour les tests
        # Pas de `subtitle` sur une Adw.EntryRow : l'indication sur l'ID va
        # donc dans le titre de la ligne — une seule ligne, une seule lecture.
        st_key_row = Adw.PasswordEntryRow(title=tr("Web API key"),
                                          text=P.steam_api_key(self.con),
                                          show_apply_button=True)
        st_key_row.connect("apply", self._on_steam_credentials)
        st_group.add(st_key_row)
        st_id_row = Adw.EntryRow(title=tr("Steam ID (in your profile URL)"),
                                 text=P.steam_id64(self.con), show_apply_button=True)
        st_id_row.connect("apply", self._on_steam_credentials)
        st_group.add(st_id_row)
        st_sync_row = Adw.ActionRow(title=tr("Sync my games"),
                                    subtitle=tr("Download the achievements of your games "
                                                "on Steam"))
        st_sync_btn = Gtk.Button(label=tr("Sync account"), valign=Gtk.Align.CENTER,
                                 css_classes=["suggested-action"])
        st_sync_btn.connect("clicked", self._on_steam_sync)
        st_sync_row.add_suffix(st_sync_btn)
        st_group.add(st_sync_row)
        for w in (st_key_row, st_id_row, st_sync_row):
            w.set_sensitive(st_enabled)
        self._steam_key_row, self._steam_id_row, self._steam_sync_row, \
            self._steam_sync_btn = st_key_row, st_id_row, st_sync_row, st_sync_btn
        page.add(st_group)

        # GOG : jeux importés par Heroic. Ludodex a sa propre session (connexion
        # sur la page officielle, puis on colle l'adresse de retour) — celle de
        # Heroic n'est jamais touchée.
        gog_group = Adw.PreferencesGroup(
            title="GOG",
            description=tr("For GOG games imported from Heroic. Log in on gog.com, then "
                           "paste the address of the blank page you land on."))
        gog_on = P.gog_enabled(self.con)
        gog_sw = Adw.SwitchRow(title=tr("Use GOG achievements"),
                               subtitle=tr("Show and sync achievements from your GOG account"),
                               active=gog_on)
        gog_sw.connect("notify::active", self._on_gog_enabled)
        gog_group.add(gog_sw)
        self._gog_enabled_sw = gog_sw
        acc_row = Adw.ActionRow(title=tr("GOG account"))
        login_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        login_btn.connect("clicked", self._on_gog_login_btn)
        acc_row.add_suffix(login_btn)
        gog_group.add(acc_row)
        code_row = Adw.EntryRow(title=tr("Address after logging in"), show_apply_button=True)
        code_row.connect("apply", self._on_gog_code)
        gog_group.add(code_row)
        gog_sync_row = Adw.ActionRow(title=tr("Sync my games"),
                                     subtitle=tr("Download the achievements of your games on GOG"))
        gog_sync_btn = Gtk.Button(label=tr("Sync account"), valign=Gtk.Align.CENTER,
                                  css_classes=["suggested-action"])
        gog_sync_btn.connect("clicked", self._on_gog_sync)
        gog_sync_row.add_suffix(gog_sync_btn)
        gog_group.add(gog_sync_row)
        self._gog_account_row, self._gog_code_row, self._gog_sync_row = acc_row, code_row, gog_sync_row
        self._gog_sync_btn, self._gog_login_btn = gog_sync_btn, login_btn
        self._gog_refresh_rows()
        page.add(gog_group)

        win = Adw.Dialog(content_width=560, content_height=560)
        win.set_child(toolbar)
        win.connect("closed", self._on_settings_closed)
        self._settings_win = win
        win.present(self)

    def _on_lang(self, row, _p):
        code = available()[row.get_selected()][0]
        if code == get_lang():
            return
        P.save_lang(self.con, code)
        GLib.idle_add(self._rebuild)

    def _on_module(self, sw, _p, name):
        P.set_setting(self.con, f"module_{name}", "1" if sw.get_active() else "0")
        self._sync_modules()
        self._sync_overlay_widget_rows()
        if name == "wishlist" and sw.get_active():
            self._sync_wishlist_bg()

    def _on_notes_font(self, spin, _p):
        v = int(spin.get_value())
        # Mémoriser AVANT d'écrire : `notes_font_size` est la valeur que les réglages
        # réaffichent en rouvrant. Tant qu'elle ne suit pas, on rouvre les réglages
        # sur l'ancien chiffre — et une notification tardive du curseur réécrit même
        # l'ancienne valeur par-dessus celle qu'on vient de choisir.
        self.notes_font_size = v
        P.set_setting(self.con, "notes_font_size", str(v))
        self._apply_note_font(v)

    def _on_ribbon(self, sw, _p, key, attr):
        setattr(self, attr, sw.get_active())
        P.set_setting(self.con, key, "1" if sw.get_active() else "0")
        self._build_lib()

    def _on_retro_top(self, spin, _p):
        P.set_setting(self.con, "retro_top", str(int(spin.get_value())))
        self._refresh_retro()

    def _on_retro_enable(self, sw, _p, kind):
        P.set_setting(self.con, f"retro_enable_{kind}", "1" if sw.get_active() else "0")
        self._refresh_retro()

    def _rebuild(self):
        """Les textes sont posés à la construction : on rouvre la fenêtre dans la nouvelle langue."""
        from .main import Win  # import tardif : évite le cycle main <-> settingsui
        app = self.get_application()
        if self._settings_win:
            self._settings_win.close()
        new = Win(app, do_import=False)  # pas de nouvel import : rien n'a changé dans la bibliothèque
        new._present()
        new._open_settings()
        self.close()
        return False

    def _on_settings_closed(self, *_):
        self._settings_win = None
        return False

    def _toast_settings(self, msg):
        """Toast DANS le dialogue ouvert — celui de la fenêtre se perdrait derrière."""
        cible = self._settings_overlay if self._settings_win is not None else None
        (cible if cible is not None else self.toasts).add_toast(
            Adw.Toast.new(GLib.markup_escape_text(msg)))

    def _on_key(self, row):
        P.save_sgdb_key(row.get_text())
        self._toast_settings(tr("Key saved") if row.get_text().strip() else tr("Key cleared"))

    def _hltb_summary(self):
        have, total = self.con.execute(
            f"SELECT COALESCE(SUM(hltb_main > 0 OR hltb_extra > 0 OR hltb_complete > 0), 0), COUNT(*) "
            f"FROM games {self._fetch_where()}").fetchone()
        if getattr(self, "_hltbing", False):
            return tr("Fetching…") + getattr(self, "_hltb_step", "")
        return tr("{have}/{total} games have durations", have=have, total=total)

    def _fetch_where(self):
        """Les jeux visés par les récupérations (jaquettes, durées) : TOUTE la bibliothèque, installée ou non,
        masquée ou non — pas le filtre d'affichage de la grille. Seules les plateformes désactivées sont exclues."""
        cond = P.source_cond(self.con)
        return "WHERE removed=0" + (f" AND {cond}" if cond else "")

    def _on_hltb(self, _btn):
        if getattr(self, "_hltbing", False):
            return self._toast_settings(tr("Already fetching"))
        self._hltbing = True
        self._hltb_step = ""
        self.hltb_btn.set_sensitive(False)
        self.hltb_row.set_subtitle(tr("Fetching…"))
        errors = []

        def step(i, total):
            self._hltb_step = f" ({i + 1}/{total})"
            GLib.idle_add(lambda: self.hltb_row.set_subtitle(self._hltb_summary()) and False)

        def work():
            n = 0
            try:
                con = P.db()
                # TOUS les jeux d'une traite (comme les jaquettes) : 60 par clic laissait l'essentiel de la
                # bibliothèque sans durées. Une requête toutes les 1,5 s, l'avancement s'affiche dans la ligne.
                n = H.fetch_missing(con, limit=-1, retry=True, on_step=step,
                                    progress=lambda m: errors.append(m.lstrip("! ")) if m.startswith("!") else None)
                con.close()
            except Exception as e:
                errors.append(str(e))
            GLib.idle_add(done, n)

        def done(n):
            self._hltbing = False
            self.hltb_btn.set_sensitive(True)
            self.hltb_row.set_subtitle(self._hltb_summary())
            self._toast_settings(errors[0] if errors else tr("{n} game(s) matched", n=n))
            return False
        threading.Thread(target=work, daemon=True).start()

    def _on_igdb(self, _row):
        cid, secret = self.igdb_id_row.get_text(), self.igdb_secret_row.get_text()
        P.save_igdb_credentials(cid, secret)
        self._toast_settings(tr("Credentials saved") if cid.strip() and secret.strip()
                             else tr("Credentials cleared"))

    def _on_overlay_enabled(self, row, _p):
        P.set_setting(self.con, "overlay_enabled", "1" if row.get_active() else "0")

    # ---------- raccourcis de l'overlay ----------
    def _build_shortcut_rows(self):
        from overlay import config as ov_config
        expander = Adw.ExpanderRow(title=tr("Overlay shortcuts"),
                                   subtitle=tr("Taken into account the next time the overlay starts"))
        self._shortcut_buttons = {}
        for action, label in self._shortcut_names():
            row = Adw.ActionRow(title=label)
            button = Gtk.Button(valign=Gtk.Align.CENTER, tooltip_text=tr("Change the shortcut"))
            button.connect("clicked", lambda _b, a=action: self._capture_shortcut(a))
            reset = Gtk.Button(icon_name="edit-undo-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                               tooltip_text=tr("Back to the default"))
            reset.connect("clicked", lambda _b, a=action: self._set_shortcut(a, ov_config.SHORTCUTS[a][0]))
            row.add_suffix(button)
            row.add_suffix(reset)
            expander.add_row(row)
            self._shortcut_buttons[action] = button
        self._refresh_shortcut_buttons()
        return expander

    @staticmethod
    def _shortcut_names():
        return (("toggle", tr("Open / close the overlay")), ("screenshot", tr("Screenshot")),
                ("save_replay", tr("Save the replay")), ("split", tr("Speedrun: start / split")),
                ("pause", tr("Speedrun: pause")), ("reset", tr("Speedrun: reset")),
                ("undo", tr("Speedrun: undo the last split")), ("skip", tr("Speedrun: skip the split")))

    def _refresh_shortcut_buttons(self):
        from overlay import config as ov_config
        shortcuts = ov_config.load()["shortcuts"]
        for action, button in self._shortcut_buttons.items():
            button.set_label(ov_config.trigger_label(shortcuts[action]) or tr("None"))

    def _set_shortcut(self, action, trigger):
        """Enregistre le raccourci ; renvoie le nom de l'action qui l'utilise déjà, sinon None."""
        from overlay import config as ov_config
        cfg = ov_config.load()
        if trigger:
            for other, used in cfg["shortcuts"].items():
                if other != action and used == trigger:
                    name = dict(self._shortcut_names())[other]
                    self._toast_settings(tr("Already used by “{name}”", name=name))
                    return name
        cfg["shortcuts"][action] = trigger
        ov_config.save(cfg)
        self._refresh_shortcut_buttons()
        return None

    def _capture_shortcut(self, action):
        """Petit dialogue : la prochaine combinaison pressée devient le raccourci."""
        from overlay import config as ov_config
        dlg = Adw.Dialog(content_width=360, title=dict(self._shortcut_names())[action])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18, margin_bottom=18,
                      margin_start=18, margin_end=18)
        box.append(Gtk.Label(label=tr("Press the new shortcut"), css_classes=["title-3"]))
        hint = tr("A function key, or a combination with Ctrl, Alt or Super. Escape cancels.")
        if action != "toggle":
            hint += " " + tr("Backspace removes the shortcut.")
        note = Gtk.Label(label=hint, wrap=True, justify=Gtk.Justification.CENTER, css_classes=["dim-label"])
        box.append(note)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        dlg.set_child(view)

        def pressed(_c, keyval, _code, state):
            from overlay.app_keys import pressed_trigger
            if keyval == Gdk.KEY_Escape:
                dlg.close()
                return True
            if keyval == Gdk.KEY_BackSpace and not state & Gdk.ModifierType.CONTROL_MASK and action != "toggle":
                self._set_shortcut(action, "")
                dlg.close()
                return True
            trigger = pressed_trigger(keyval, state)
            if trigger:                    # un modificateur seul ou une touche refusée : on attend la suite
                taken = self._set_shortcut(action, trigger)
                if taken is None:
                    dlg.close()
                else:
                    note.set_label(tr("Already used by “{name}”", name=taken))
            return True
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", pressed)
        dlg.add_controller(keys)
        dlg.present(self._settings_win or self)

    def _sync_overlay_widget_rows(self):
        """Grise les widgets d'overlay dont le module est désactivé (leur réglage est conservé)."""
        from overlay import config as ov_config
        for key, module in ov_config.WIDGET_MODULES.items():
            self._overlay_widget_rows[key].set_sensitive(P.module_enabled(self.con, module))

    def _on_overlay_widget(self, row, _p, key):
        from overlay import config as ov_config
        cfg = ov_config.load()
        cfg["widgets"][key]["enabled"] = row.get_active()
        ov_config.save(cfg)

    def _on_ach_show_hidden(self, chk):
        """Affiche/masque les succès secrets (verrouillés) partout dans l'app."""
        P.set_setting(self.con, "ach_show_hidden", "1" if chk.get_active() else "0")
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()   # le volet droit est sur la même page

    def _on_ra_enabled(self, row, _p):
        """Couche/ramène RetroAchievements depuis les réglages des succès.

        À OFF, les succès RA ne s'affichent plus nulle part, les jeux qui n'ont
        que ce lien quittent la liste de gauche, et plus aucun appel réseau n'est
        lancé (synchro manuelle ou actualisation automatique). Le scan YAML, lui,
        ne dépend pas de ce réglage et continue de tourner."""
        on = row.get_active()
        P.set_ra_enabled(self.con, on)
        for w in (self._ra_user_row, self._ra_key_row, self._ra_sync_row):
            if w is not None:
                w.set_sensitive(on)
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()

    def _on_ra_credentials(self, *_row):
        """Enregistre identifiant + clé (chaque ligne confirme la sienne ; on lit
        les deux pour ne jamais écraser la valeur de l'autre par une chaîne vide)."""
        P.set_ra_credentials(self.con, self._ra_user_row.get_text(),
                             self._ra_key_row.get_text())
        self._toast_settings(tr("RetroAchievements account saved: {user}",
                                user=self._ra_user_row.get_text().strip()))

    def _on_ra_sync(self, *_btn):
        self._on_ra_credentials()   # on enregistre d'abord ce qui est saisi
        try:
            n = P.sync_account(self.con)
        except (P.RaError, OSError) as e:
            return self._toast_settings(str(e))
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()
        self._toast_settings(tr("{n} game(s) linked to RetroAchievements", n=n))

    def _on_steam_enabled(self, row, _p):
        """Couche/ramène les succès Steam depuis les réglages des succès.

        À OFF, aucun succès Steam ne s'affiche plus nulle part, les jeux qui
        n'ont que cette source quittent la liste de gauche, et plus aucun appel
        réseau n'est lancé (synchro manuelle ou actualisation à la partie). Le
        scan YAML, lui, ne dépend pas de ce réglage et continue de tourner."""
        on = row.get_active()
        P.set_steam_enabled(self.con, on)
        for w in (self._steam_key_row, self._steam_id_row, self._steam_sync_row):
            if w is not None:
                w.set_sensitive(on)
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()

    def _ask_worker_export(self, channel, body, on_ready):
        """Fenêtre du Worker Cloudflare, facultatif, commune aux exports Web « en direct » (rétrospective,
        bibliothèque, succès, souhaits). Adresse et jeton, communs à tous, sont retenus ; adresse vide : page
        statique, et ce canal-là ne publie plus. `on_ready(live_url)` : l'export proprement dit
        (`live_url` vaut '' pour une page statique)."""
        toast = lambda m: self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(m)))
        name = Gtk.Entry(text=owner(self.con), max_length=MAX_LEN,
                         placeholder_text=tr("Name shown on the page (optional)"))
        url = Gtk.Entry(text=LIVE.live_url(self.con), hexpand=True, placeholder_text="https://….workers.dev")
        token = Gtk.PasswordEntry(text=LIVE.keystore.read(LIVE.TOKEN), show_peek_icon=True,
                                  placeholder_text="LIVE_TOKEN")
        tpl = Gtk.Button(label=tr("Download the Worker template"), halign=Gtk.Align.START, css_classes=["flat"])
        tpl.connect("clicked", lambda *_: self._save_worker_template(toast))
        extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for w in (name, url, token, tpl):
            extra.append(w)
        dlg = Adw.AlertDialog(heading=tr("Export as a web page"), body=body)
        dlg.set_extra_child(extra)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("export", tr("Export"))
        dlg.set_response_appearance("export", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("export")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp != "export":
                return
            address = url.get_text().strip()
            if address and not token.get_text().strip():
                return toast(tr("Set the Worker address and token first"))
            try:
                LIVE.set_channel(self.con, channel, address, token.get_text() if address else None)
            except ValueError:
                return toast(tr("The Worker address must start with https://"))
            set_owner(self.con, name.get_text())
            on_ready(LIVE.live_url(self.con) if address else "")
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _save_worker_template(self, toast):
        """Enregistre le modèle de Worker Cloudflare (proxy des prix + page en direct) où l'on veut.
        `toast` affiche le résultat là où le bouton a été cliqué (fenêtre ou dialogue de réglages)."""
        src = LIVE.worker_template()
        if src is None:
            return toast(tr("Worker template not found"))
        dlg = Gtk.FileDialog(title=tr("Save the Worker template"), initial_name=src.name)

        def chosen(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                                   # annulé
            try:
                with open(path, "wb") as f:
                    f.write(src.read_bytes())
                toast(tr("Saved: {path}", path=path))
            except OSError as e:
                toast(tr("Failed: {e}", e=e))
        dlg.save(self, None, chosen)    # la fenêtre : FileDialog refuse un Adw.Dialog comme parent

    def _on_steam_credentials(self, *_row):
        """Enregistre clé Web API + SteamID64 (chaque ligne confirme la sienne ;
        on lit les deux pour ne jamais écraser la valeur de l'autre par vide)."""
        P.set_steam_credentials(self.con, self._steam_key_row.get_text(),
                                self._steam_id_row.get_text())
        self._toast_settings(tr("Steam settings saved"))

    def _on_steam_sync(self, *_btn):
        """Télécharge les succès des jeux du compte, SANS figer l'interface.

        Le travail part dans un fil de fond doté de sa propre connexion (le
        motif exact de la récupération des couvertures) : la Steam Web API
        répond en ~0,3 s par appel et le compte compte des centaines de jeux
        — deux appels par jeu, soit l'application gelée une quarantaine de
        secondes sur le fil GTK principal. Le retour se fait donc par
        `GLib.idle_add`, avec le bouton grisé et la ligne en « Fetching… »."""
        self._on_steam_credentials()   # on enregistre d'abord ce qui est saisi
        if getattr(self, "_steam_syncing", False):
            return self._toast_settings(tr("Already fetching"))
        self._steam_syncing = True
        if self._steam_sync_btn is not None:
            self._steam_sync_btn.set_sensitive(False)
        if self._steam_sync_row is not None:
            self._steam_sync_row.set_subtitle(tr("Fetching…"))

        def work():
            n, err = 0, None
            try:
                con = P.db()          # connexion du fil : `self.con` lui est interdit
                try:
                    # Une minute d'attente sur un vrai compte : on affiche où
                    # en est la synchro plutôt qu'un « Fetching… » figé.
                    def progress(i, total):
                        GLib.idle_add(self._steam_sync_progress, i, total)
                    n = P.sync_steam_games(con, progress=progress)
                finally:
                    con.close()
            except Exception as e:    # rien ne doit laisser le bouton bloqué
                err = str(e) or type(e).__name__
            finally:
                self._steam_syncing = False
            GLib.idle_add(self._steam_sync_done, n, err)

        threading.Thread(target=work, daemon=True).start()

    def _steam_sync_progress(self, i, total):
        """Retour du fil de fond : « Fetching… (42/122) » en cours de route."""
        if self._steam_sync_row is not None:
            self._steam_sync_row.set_subtitle(f"{tr('Fetching…')} ({i}/{total})")
        return False

    def _steam_sync_done(self, n, err):
        """Retour du fil de fond : le réglage a pu être fermé entre-temps."""
        if self._steam_sync_btn is not None:
            self._steam_sync_btn.set_sensitive(True)
        if self._steam_sync_row is not None:
            self._steam_sync_row.set_subtitle(
                tr("Download the achievements of your games on Steam"))
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()
        self._toast_settings(err or tr("{n} game(s) synced", n=n))
        return False

    # ---------- GOG ----------
    def _gog_refresh_rows(self):
        """État du compte GOG : connecté → « Se déconnecter », sinon « Se connecter »
        et le champ où coller l'adresse de retour."""
        on = P.gog_enabled(self.con)
        logged = P.gog_logged_in(self.con)
        if self._gog_account_row is not None:
            self._gog_account_row.set_subtitle(
                tr("Connected (user {uid})", uid=P.gog_user_id(self.con)) if logged
                else tr("Not connected"))
            self._gog_account_row.set_sensitive(on)
        if self._gog_login_btn is not None:
            self._gog_login_btn.set_label(tr("Log out") if logged else tr("Log in"))
            self._gog_login_btn.set_css_classes([] if logged else ["suggested-action"])
        if self._gog_code_row is not None:
            self._gog_code_row.set_visible(not logged)
            self._gog_code_row.set_sensitive(on)
        if self._gog_sync_row is not None:
            self._gog_sync_row.set_sensitive(on and logged)

    def _on_gog_enabled(self, row, _p):
        P.set_gog_enabled(self.con, row.get_active())
        self._gog_refresh_rows()
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()

    def _on_gog_login_btn(self, *_btn):
        if P.gog_logged_in(self.con):
            P.gog_logout(self.con)
            self._gog_refresh_rows()
            return self._toast_settings(tr("Logged out of GOG"))
        Gtk.UriLauncher.new(P.gog_login_url()).launch(self, None, None)
        if self._gog_code_row is not None:
            self._gog_code_row.grab_focus()

    def _on_gog_code(self, row):
        """Adresse (ou code) collée après la connexion : échange en fond."""
        text = row.get_text()

        def work():
            err = None
            try:
                con = P.db()
                try:
                    P.gog_login(con, text)
                finally:
                    con.close()
            except Exception as e:
                err = str(e) or type(e).__name__
            GLib.idle_add(self._gog_login_done, err)

        threading.Thread(target=work, daemon=True).start()

    def _gog_login_done(self, err):
        if self._gog_code_row is not None and not err:
            self._gog_code_row.set_text("")
        self._gog_refresh_rows()
        self._toast_settings(err or tr("Connected to GOG"))
        return False

    def _on_gog_sync(self, *_btn):
        """Même motif que la synchro Steam : fil de fond, bouton grisé, progression."""
        if getattr(self, "_gog_syncing", False):
            return self._toast_settings(tr("Already fetching"))
        self._gog_syncing = True
        if self._gog_sync_btn is not None:
            self._gog_sync_btn.set_sensitive(False)
        if self._gog_sync_row is not None:
            self._gog_sync_row.set_subtitle(tr("Fetching…"))

        def work():
            n, err = 0, None
            try:
                con = P.db()
                try:
                    def progress(i, total):
                        GLib.idle_add(self._gog_sync_progress, i, total)
                    n = P.sync_gog_games(con, progress=progress)
                finally:
                    con.close()
            except Exception as e:
                err = str(e) or type(e).__name__
            finally:
                self._gog_syncing = False
            GLib.idle_add(self._gog_sync_done, n, err)

        threading.Thread(target=work, daemon=True).start()

    def _gog_sync_progress(self, i, total):
        if self._gog_sync_row is not None:
            self._gog_sync_row.set_subtitle(f"{tr('Fetching…')} ({i}/{total})")
        return False

    def _gog_sync_done(self, n, err):
        if self._gog_sync_btn is not None:
            self._gog_sync_btn.set_sensitive(True)
        if self._gog_sync_row is not None:
            self._gog_sync_row.set_subtitle(tr("Download the achievements of your games on GOG"))
        self._gog_refresh_rows()
        if hasattr(self, "_refresh_achievements"):
            self._refresh_achievements()
        self._toast_settings(err or tr("{n} game(s) synced", n=n))
        return False

    def _on_covers(self, *_):
        # Pas de garde sur la clé : le CDN de Steam fournit sans clé, les jeux Steam
        # sont donc couverts même quand SteamGridDB est hors d'atteinte.
        if getattr(self, "_covering", False):
            return self._toast_settings(tr("Already fetching"))
        self._covering = True
        self.cover_btn.set_sensitive(False)
        self.cover_row.set_subtitle(tr("Fetching…"))
        errors = []

        def progress(msg):
            if msg.startswith("!"):
                errors.append(msg.lstrip("! "))

        def work():
            n = 0
            try:
                con = P.db()
                # relance manuelle : on retente tout — avec une clé, y compris les
                # couvertures d'origine CDN, que SGDB remplace
                con.execute("UPDATE games SET cover_fetched=0 WHERE cover_path=''"
                            + (" OR cover_src != 'sgdb'" if P.sgdb_key() else ""))
                con.commit()
                # Tous les jeux (installés ou non, masqués ou non), comme la récupération de fond.
                n = P.fetch_missing_covers(con, limit=500, progress=progress)
                con.close()
            except Exception as e:
                errors.append(str(e))
            finally:
                self._covering = False
            GLib.idle_add(self._covers_done, n, errors)
        threading.Thread(target=work, daemon=True).start()

    def _covers_done(self, n, errors):
        if self._settings_win:
            self.cover_btn.set_sensitive(True)
            self.cover_row.set_subtitle(self._covers_summary())
        self._toast_settings(tr("{n} cover(s) fetched", n=n) + (f" · {errors[0]}" if errors else ""))
        if n:
            self._build_lib()
        self._refresh_current_cover()
        return False

    # ---------- réglages : SteamGridDB ----------
    def _covers_summary(self):
        # Toute la bibliothèque, comme la récupération (voir `_fetch_where`) : le compte ne dépend pas des
        # filtres « non installés / masqués » de la grille.
        have, total = self.con.execute(
            f"SELECT COALESCE(SUM(cover_path != '' OR custom_cover != ''), 0), COUNT(*) "
            f"FROM games {self._fetch_where()}").fetchone()
        if getattr(self, "_covering", False):
            return tr("Fetching…")
        return tr("{have}/{total} games have a cover", have=have, total=total)

    def _refresh_covers_summary(self):
        """Le compteur suit les jeux affichés : on le rafraîchit quand un filtre d'affichage change."""
        if self._settings_win and getattr(self, "cover_row", None):
            self.cover_row.set_subtitle(self._covers_summary())

    def _on_sgdb_id(self, gid, row):
        txt = row.get_text().strip()
        if not txt.isdigit():
            return self.toasts.add_toast(Adw.Toast.new(tr("Invalid ID: a number, visible in the game's URL on steamgriddb.com")))
        if not P.sgdb_key():
            return self.toasts.add_toast(Adw.Toast.new(tr("Enter the API key first (⚙ at the top)")))
        self._upd(gid, "sgdb_id", int(txt))

        def work():
            try:
                con = P.db()
                ok = P.fetch_cover(con, con.execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone())
                con.close()
                msg = tr("Cover fetched") if ok else tr("No cover for this ID")
            except Exception as e:
                msg = tr("Failed: {e}", e=e)
            GLib.idle_add(self._cover_one_done, msg)
        threading.Thread(target=work, daemon=True).start()

    def _cover_one_done(self, msg):
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(msg)))
        self._refresh_current_cover()
        return False

    def _fetch_covers_bg(self):
        if getattr(self, "_covering", False):
            self._covers_again = True     # demandé pendant une récupération (import…) : on repasse ensuite
            return
        self._covering = True
        self._covers_again = False

        errors = []

        dernier = [0.0]

        def trouvee(_k):   # reconstruire la grille coûte : au plus une fois toutes les 3 s
            if time.monotonic() - dernier[0] >= 3:
                dernier[0] = time.monotonic()
                GLib.idle_add(self._after_covers)

        def work():
            n = 0
            try:
                con = P.db()
                # TOUS les jeux, d'une traite (sinon, après une réinstallation, 50 jaquettes par
                # lancement) ; la grille se rafraîchit au fil des trouvailles.
                n = P.fetch_missing_covers(con, limit=-1,
                                           progress=lambda m: errors.append(m.lstrip("! ")) if m.startswith("!") else None,
                                           on_found=trouvee)
                con.close()
            finally:
                self._covering = False
            if n:
                GLib.idle_add(self._after_covers)
            if getattr(self, "_covers_again", False):
                GLib.idle_add(lambda: self._fetch_covers_bg() and False)
                return
            if errors:   # clé SteamGridDB refusée, réseau coupé… : sinon seules les jaquettes Steam arrivent, sans un mot
                GLib.idle_add(lambda: self.toasts.add_toast(Adw.Toast.new(
                    GLib.markup_escape_text(errors[0][:200]))) and False)
        threading.Thread(target=work, daemon=True).start()

    def _after_covers(self):
        self._build_lib()
        self._refresh_current_cover()
        return False
