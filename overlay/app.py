"""app.py — l'overlay : une surface layer-shell plein écran avec des widgets librement placés.

Deux états :
  * FERMÉ (passif) : seuls les widgets « toujours visibles » sont dessinés, et la
    surface laisse passer toute la souris et tout le clavier — le jeu ne remarque rien ;
  * OUVERT (Maj+Tab) : tous les widgets activés, déplaçables à la souris, réglables
    (⚙), le clavier est pris (notes). Maj+Tab ou Échap referme.
La fenêtre n'a jamais de contenu quand rien n'est à montrer : transparente et traversable."""
import argparse, datetime, os, sys, threading, time
from collections import deque

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Graphene, Gsk, Gtk

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS
except (ValueError, ImportError):
    LS = None

import cairo

from core import speedrun, tracker
from core.db import add_note, db, delete_note, module_enabled, note_label, notes_of, save_note
from i18n import tr
from . import APP_ID, config, data, inputs, rewind, runvideo, windows
from .app_keys import pressed_trigger
from .mdrender import MarkdownRenderer
from .shortcut import GlobalShortcut

POLL_SEC = 2            # session et succès : un SELECT toutes les 2 s
SESSION_WAIT_SEC = 15   # lancé avant que la session n'apparaisse en base : on patiente un peu
ALERT_SEC = 20          # durée d'affichage d'un rappel de pause / de limite de session
TOAST_ANIM_MS = 250     # entrée / sortie de la notification de succès
HINT_SEC = 8            # durée du rappel « Maj+Tab » au lancement

CSS = """
window.ludodex-overlay { background: transparent; }
window.ludodex-overlay.interactive { background: alpha(black, %(dim).2f); }
.ld-card { background: alpha(#0f1115, 0.80); color: #f4f4f5; border-radius: 14px; padding: 8px 14px 10px; }
.ld-card.interactive { border: 1px solid alpha(white, 0.28); }
.ld-hint { background: alpha(#0f1115, 0.85); color: #f4f4f5; border-radius: 14px; padding: 10px 18px; margin-bottom: 48px; font-weight: 700; }
.ld-header { margin-bottom: 4px; }
.ld-settings { background: alpha(white, 0.07); border-radius: 10px; padding: 8px 10px; margin-bottom: 6px; }
.ld-settings label { font-size: 12px; }
.ld-header label { font-size: 11px; font-weight: 700; opacity: 0.7; letter-spacing: 1px; }
.ld-header button { min-height: 22px; min-width: 22px; padding: 0 4px; color: #f4f4f5; }
.ld-clock { font-weight: 800; font-feature-settings: "tnum"; }
.ld-clock.done { color: #ff6b6b; }
.ld-ach-title { font-weight: 700; font-size: 15px; }
.ld-ach-desc { font-size: 12px; opacity: 0.75; }
.ld-ach-icon { font-size: 30px; }
scrolledwindow.ld-list-scroll { background: alpha(white, 0.04); border-radius: 8px; }
.ld-list-summary { font-weight: 700; font-size: 13px; }
.ld-list-row { padding: 6px 8px; border-radius: 8px; }
.ld-list-row:not(.done) { opacity: 0.72; }
.ld-list-row.done .ld-list-date { color: #f5c542; }
.ld-list-icon { font-size: 22px; min-width: 28px; }
.ld-list-title { font-weight: 700; }
.ld-list-toggle { margin-top: 4px; color: #f4f4f5; }
progressbar.ld-bar trough { min-height: 6px; background: alpha(white, 0.15); border-radius: 3px; }
progressbar.ld-bar progress { min-height: 6px; background: #f5c542; border-radius: 3px; }
.ld-notes textview, .ld-notes text { background: transparent; color: #f4f4f5; }
.ld-notes scrolledwindow { background: alpha(white, 0.06); border-radius: 8px; }
.ld-alert { font-weight: 700; font-size: 13px; color: #f5c542; margin-top: 4px; }
.ld-alert.limit { color: #ff6b6b; }
.ld-queue { font-size: 11px; font-weight: 800; color: #0f1115; background: #f5c542; border-radius: 9px; padding: 0 7px; }
.ld-pin, .ld-eye { min-height: 22px; min-width: 22px; padding: 0 3px; color: #f4f4f5; opacity: 0.45; }
.ld-pin:checked { opacity: 1; background: alpha(#f5c542, 0.30); }
.ld-eye:hover, .ld-pin:hover { opacity: 1; }
.ld-chips { margin-bottom: 6px; }
.ld-chips button { font-size: 11px; padding: 0 6px; min-height: 22px; color: #f4f4f5; }
.ld-locked-icon { filter: grayscale(1); opacity: 0.55; }
.ld-tracked-row { padding: 4px 0; }
.ld-tracked-row.done .ld-list-title { color: #f5c542; }
.ld-tabs button { font-size: 11px; padding: 0 8px; min-height: 22px; color: #f4f4f5; }
.ld-rec { color: #ff6b6b; font-weight: 800; }
.ld-rec.off { color: alpha(white, 0.45); }
.ld-status { font-size: 12px; }
.ld-section { font-size: 11px; font-weight: 700; opacity: 0.7; letter-spacing: 1px; margin-top: 8px; }
.ld-thumb { border-radius: 6px; background: alpha(white, 0.06); }
.ld-thumb-btn { padding: 0; border-radius: 6px; }
.ld-recap-title { font-weight: 800; font-size: 15px; }
.ld-recap-memo { font-weight: 700; font-size: 14px; color: #f5c542; margin-top: 4px; }
levelbar.ld-recap-bar block.filled { background: #f5c542; }
levelbar.ld-recap-bar block.empty { background: rgba(255,255,255,0.12); }
.ld-rewind button { color: #f4f4f5; }
picture.ld-preview { border-radius: 8px; }
.ld-run-title { font-weight: 700; font-size: 13px; }
.ld-run-row { padding: 2px 6px; border-radius: 5px; font-size: 13px; font-feature-settings: "tnum"; }
.ld-run-group { padding: 4px 6px 0 6px; font-size: 11px; opacity: 0.8; }
.ld-run-row.current { background: alpha(#3584e4, 0.45); font-weight: 700; }
.ld-run-time { font-weight: 800; font-feature-settings: "tnum"; }
.ld-run-time.paused { color: alpha(white, 0.55); }
.ld-ahead { color: #57e389; }
.ld-behind { color: #ff6b6b; }
.ld-gold { color: #f5c542; font-weight: 800; }
.ld-run button { color: #f4f4f5; background: alpha(white, 0.12); }
.ld-run button:hover { background: alpha(white, 0.22); }
.ld-run button:checked { background: alpha(#3584e4, 0.65); }
.ld-run .ld-header button { background: none; }
"""


def ach_icon(ov, a, px, locked=False):
    """Icône d'un succès : sa vraie image (Steam, RetroAchievements, GOG — en cache local, téléchargée
    en arrière-plan la première fois) si l'option est active, sinon son emoji. `locked` : grisée."""
    url = a.get("icon_url")
    if url and ov.cfg["widgets"]["achievements"]["icons"]:
        path = rewind.cached_icon(url, lambda _p: GLib.idle_add(ov.icons_ready))
        if path is not None:
            try:
                img = Gtk.Image.new_from_paintable(Gdk.Texture.new_from_filename(str(path)))
                img.set_pixel_size(px)
                img.set_valign(Gtk.Align.CENTER)
                if locked:
                    img.add_css_class("ld-locked-icon")
                return img
            except GLib.Error:
                pass
    label = "🔒" if locked else (a.get("icon") or data.TROPHY)
    w = Gtk.Label(label=label, valign=Gtk.Align.CENTER)
    w.set_markup(f'<span size="{int(px * 0.8 * 1024)}">{GLib.markup_escape_text(label)}</span>')
    return w


def scaled_texture(path, w, h):
    """Image `path` réduite pour tenir dans w×h (proportions gardées), ou None si illisible.
    Indispensable : un Gtk.Picture garde comme taille NATURELLE celle de son image (1920×1080 pour
    une capture), et le canevas place chaque carte à sa taille naturelle — la carte exploserait."""
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, w, h, True)
        return Gdk.Texture.new_for_pixbuf(pb)
    except GLib.Error:
        return None


def chips(options, current, on_pick):
    """Rangée de boutons liés à choix unique (pas de menu déroulant : les popups ne s'affichent pas
    partout sous layer-shell). `on_pick(clé)` à chaque nouveau choix."""
    row = Gtk.Box(css_classes=["linked", "ld-chips"])
    first = None
    for key, label in options:
        b = Gtk.ToggleButton(label=label, hexpand=True, active=(key == current))
        if first is None:
            first = b
        else:
            b.set_group(first)

        def picked(btn, k=key):
            if btn.get_active():
                on_pick(k)
        b.connect("toggled", picked)
        row.append(b)
    return row


# ------------------------------------------------------------------ canvas
class Canvas(Gtk.Widget):
    """Conteneur qui place chaque carte à sa fraction (config.place) : le placement suit la
    taille de la surface sans aucun minuteur ni image forcée."""
    __gtype_name__ = "LudodexCanvas"

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True)
        self.cards = []
        self.on_drag_end = None
        self._dragged = None
        # Le geste vit sur le canevas, qui ne bouge pas : sur l'en-tête de la carte (qui se
        # déplace pendant le glisser), les décalages seraient mesurés dans un repère mobile
        # et le widget tremblerait.
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)

    def _drag_begin(self, gesture, x, y):
        hit = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        for c in self.cards:
            if hit is not None and c.gear.get_visible() and (hit is c.gear or hit.is_ancestor(c.gear)):
                break   # le bouton ⚙ garde son clic : on ne le prend pas pour un début de glisser
            if c.header.get_visible() and hit is not None and (hit is c.header or hit.is_ancestor(c.header)):
                self._dragged, self._origin = c, c.disp[:2]
                self.raise_card(c)
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return
        self._dragged = None
        gesture.set_state(Gtk.EventSequenceState.DENIED)

    def _drag_update(self, _g, dx, dy):
        c = self._dragged
        if c is None:
            return
        _x, _y, dw, dh = c.disp          # taille À L'ÉCRAN (échelle comprise)
        W, H = self.get_width(), self.get_height()
        x = min(max(self._origin[0] + dx, 0), max(0, W - dw))
        y = min(max(self._origin[1] + dy, 0), max(0, H - dh))
        c.cfg["x"], c.cfg["y"] = config.fraction(x, y, W, H, dw, dh)
        self.queue_allocate()

    def _drag_end(self, *_):
        if self._dragged is not None and self.on_drag_end:
            self.on_drag_end()
        self._dragged = None

    def add(self, card):
        card.set_parent(self)
        self.cards.append(card)

    def do_measure(self, orientation, for_size):
        return 0, 0, -1, -1

    def raise_card(self, card):
        """Met `card` au premier plan (ses réglages ouverts, ou pendant son déplacement)."""
        if self.cards[-1] is not card:
            self.cards.remove(card)
            self.cards.append(card)
            card.insert_before(self, None)

    def do_size_allocate(self, width, height, baseline):
        for c in self.cards:
            if not c.get_visible():
                continue
            w = max(c.measure(Gtk.Orientation.HORIZONTAL, -1)[1], 1)
            h = max(c.measure(Gtk.Orientation.VERTICAL, w)[1], 1)
            # Mise en page à la taille naturelle ; réduite d'un bloc seulement si elle dépasse l'écran.
            s = min(1.0, width / w, height / h)
            sw, sh = w * s, h * s
            x, y = config.place(c.cfg["x"], c.cfg["y"], width, height, sw, sh)
            c.disp = (x, y, sw, sh)
            t = Gsk.Transform().translate(Graphene.Point().init(x, y)).scale(s, s)
            c.allocate(w, h, -1, t)

    def do_dispose(self):
        for c in self.cards:
            c.unparent()
        self.cards = []


# ------------------------------------------------------------------ cartes
class Card(Gtk.Box):
    """Un widget de l'overlay : en-tête (poignée de déplacement, ⚙, titre) visible seulement
    quand l'overlay est ouvert, puis le corps propre à chaque widget."""
    KEY = ""
    TITLE = ""

    def __init__(self, ov):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ov = ov
        self.cfg = ov.cfg["widgets"][self.KEY]
        self.interactive = False
        self.disp = (0, 0, 0, 0)    # position et taille à l'écran, posées par Canvas
        self.add_css_class("ld-card")
        self.set_halign(Gtk.Align.START)
        self.set_valign(Gtk.Align.START)

        self.header = Gtk.Box(spacing=6, css_classes=["ld-header"])
        self.header.append(Gtk.Label(label=tr(self.TITLE).upper(), xalign=0, hexpand=True,
                                     cursor=Gdk.Cursor.new_from_name("grab")))
        # Réglages EN LIGNE dans la carte (⚙ les déplie) et non dans un popover : un popup est une
        # surface xdg_popup que tous les compositeurs de layer-shell ne savent pas afficher
        # (CyberRealm ne gère pas les popups, et encore moins imbriqués).
        self.gear = Gtk.ToggleButton(icon_name="emblem-system-symbolic", has_frame=False,
                                     tooltip_text=tr("Widget settings"))
        self.header.append(self.gear)
        self.header.set_visible(False)
        self.append(self.header)
        self._pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                                css_classes=["ld-settings"], visible=False)
        self.gear.connect("toggled", lambda *_: self._sync_settings())
        self.append(self._pop_box)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self.body)

        self._setting_row(tr("Always visible"), self._switch("pinned"))
        self._setting_row(tr("Opacity"), self._scale("opacity", 0.2, 1.0, 0.05))
        self.build_settings()
        self.apply()

    # -- réglages
    def _setting_row(self, label, widget):
        row = Gtk.Box(spacing=12)
        row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
        row.append(widget)
        self._pop_box.append(row)

    def _switch(self, key, after=None):
        sw = Gtk.Switch(active=self.cfg[key], valign=Gtk.Align.CENTER)

        def changed(s, _p):
            self.cfg[key] = s.get_active()
            self.ov.save()
            self.apply()
            self.ov.refresh()
            if after:
                after()
        sw.connect("notify::active", changed)
        return sw

    def _scale(self, key, lo, hi, step):
        sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        sc.set_value(self.cfg[key])
        sc.set_size_request(140, -1)

        def changed(s):
            self.cfg[key] = s.get_value()
            self.ov.save()
            self.apply()
        sc.connect("value-changed", changed)
        return sc

    def _spin(self, key, lo, hi, step=1, after=None):
        sp = Gtk.SpinButton.new_with_range(lo, hi, step)
        sp.set_value(self.cfg[key])

        def changed(s):
            self.cfg[key] = int(s.get_value())
            self.ov.save()
            self.apply()
            if after:
                after()
        sp.connect("value-changed", changed)
        return sp

    def _chips(self, key, options, after=None):
        def pick(k):
            if self.cfg[key] != k:
                self.cfg[key] = k
                self.ov.save()
                self.apply()
                if after:
                    after()
        self._pop_box.append(chips(options, self.cfg[key], pick))

    def build_settings(self):
        pass

    # -- état
    @property
    def enabled(self):
        """Activé dans les réglages de l'overlay ET module correspondant activé dans l'application."""
        return self.cfg["enabled"] and self.KEY not in self.ov.widgets_off

    def apply(self):
        """Reflète la config : opacité, texte… (surchargé)."""
        self.set_opacity(self.cfg["opacity"])

    def _sync_settings(self):
        self._pop_box.set_visible(self.interactive and self.gear.get_active())
        if self._pop_box.get_visible() and self.get_parent() is not None:
            self.get_parent().raise_card(self)
        self.queue_resize()

    def set_interactive(self, on):
        self.interactive = on
        self.header.set_visible(on)
        self._sync_settings()
        self.set_css_classes(["ld-card"] + (["interactive"] if on else []) + self.extra_classes())
        self.on_mode()

    def extra_classes(self):
        return []

    def on_mode(self):
        pass

    def wants_display(self):
        """Visible hors ouverture ? (passif) — par défaut : si « toujours visible »."""
        return self.cfg["pinned"]

    def tick(self):
        pass


class ClockCard(Card):
    KEY, TITLE = "clock", "Clock"

    def __init__(self, ov):
        self.running, self.accum, self.t0 = False, 0.0, 0.0
        # rappels : dernière échéance vue (config.due_alert), session de référence, alerte affichée
        self._alert_key, self._alert_base, self.alert, self.alert_until = None, None, None, 0.0
        super().__init__(ov)
        self._build_body()
        self.on_mode()

    def build_settings(self):
        modes = [("clock", tr("Clock")), ("session", tr("Session time")),
                 ("stopwatch", tr("Stopwatch")), ("countdown", tr("Countdown"))]
        # Des boutons liés plutôt qu'un menu déroulant : un GtkDropDown ouvre un popover DANS ce
        # popover, et les popups imbriqués ne s'affichent pas partout (CyberRealm, layer-shell).
        row = Gtk.Box(css_classes=["linked"], halign=Gtk.Align.FILL)
        first = None
        for key, label in modes:
            b = Gtk.ToggleButton(label=label, hexpand=True, active=(key == self.cfg["mode"]))
            if first is None:
                first = b
            else:
                b.set_group(first)

            def picked(btn, k=key):
                if btn.get_active() and self.cfg["mode"] != k:
                    self.cfg["mode"] = k
                    self.ov.save()
                    self.reset()
            b.connect("toggled", picked)
            row.append(b)
        self._pop_box.append(row)
        self._setting_row(tr("24-hour clock"), self._switch("hour24"))
        self._setting_row(tr("Show seconds"), self._switch("seconds"))
        self._setting_row(tr("Countdown (min)"), self._spin("countdown_min", 1, 600))
        self._setting_row(tr("Text size"), self._spin("size", 8, 120, 2))
        # Rappels : ils s'affichent même quand l'horloge n'est pas « toujours visible ».
        self._setting_row(tr("Break reminder"), self._switch("reminder"))
        self._setting_row(tr("Remind every (min)"), self._spin("reminder_min", 5, 600, 5))
        self._setting_row(tr("Session limit (min, 0 = none)"), self._spin("limit_min", 0, 1440, 15))

    def apply(self):
        super().apply()
        self._alert_base = None          # réglages changés : pas d'alerte rétroactive
        if hasattr(self, "label"):
            self.tick()

    def _build_body(self):
        self.label = Gtk.Label(css_classes=["ld-clock"], xalign=1)
        self.body.append(self.label)
        self.controls = Gtk.Box(spacing=6, halign=Gtk.Align.END, margin_top=4)
        self.start_btn = Gtk.Button(label=tr("Start"), css_classes=["flat"])
        self.start_btn.connect("clicked", lambda _b: self.toggle_run())
        reset = Gtk.Button(icon_name="view-refresh-symbolic", css_classes=["flat"],
                           tooltip_text=tr("Reset"))
        reset.connect("clicked", lambda _b: self.reset())
        self.controls.append(self.start_btn)
        self.controls.append(reset)
        self.body.append(self.controls)
        self.alert_label = Gtk.Label(css_classes=["ld-alert"], xalign=1, wrap=True, max_width_chars=34,
                                     visible=False)
        self.body.append(self.alert_label)

    def wants_display(self):
        return self.cfg["pinned"] or self.alert is not None

    def _check_alerts(self):
        """Rappel de pause / limite de session : une alerte à chaque nouvelle échéance (jamais pour
        celles déjà passées au démarrage de l'overlay ou à la découverte de la session)."""
        c = self.cfg
        if not c["enabled"]:
            return False
        started = self.ov.session_started
        elapsed = time.time() - started
        key = config.due_alert(elapsed, c["reminder_min"] if c["reminder"] else 0, c["limit_min"])
        if started != self._alert_base:
            self._alert_base, self._alert_key = started, key
        elif key != self._alert_key:
            self._alert_key = key
            if key is not None:
                played = config.duration_text(elapsed, False)
                if key[0] == "limit":
                    self.alert = (tr("Session limit reached ({time} of play)", time=played), "limit")
                else:
                    self.alert = (tr("{time} of play — time for a break?", time=played), "break")
                self.alert_until = time.monotonic() + ALERT_SEC
                rewind.play_sound()
                self.ov.refresh()
        if self.alert is not None and time.monotonic() >= self.alert_until:
            self.alert = None
            self.ov.refresh()
        self.alert_label.set_visible(self.alert is not None)
        if self.alert is not None:
            self.alert_label.set_label(self.alert[0])
            self.alert_label.set_css_classes(["ld-alert"] + (["limit"] if self.alert[1] == "limit" else []))
        return bool(c["limit_min"]) and elapsed >= c["limit_min"] * 60

    def on_mode(self):
        self.controls.set_visible(self.interactive and self.cfg["mode"] in ("stopwatch", "countdown"))
        self.tick()

    def elapsed(self):
        return self.accum + (time.monotonic() - self.t0 if self.running else 0.0)

    def toggle_run(self):
        if self.running:
            self.accum, self.running = self.elapsed(), False
        else:
            self.t0, self.running = time.monotonic(), True
        self.tick()

    def reset(self):
        self.running, self.accum = False, 0.0
        self.on_mode()

    def tick(self):
        if not hasattr(self, "label"):
            return
        c, mode = self.cfg, self.cfg["mode"]
        over = self._check_alerts()
        done = False
        if mode == "clock":
            text = config.clock_text(datetime.datetime.now(), c["hour24"], c["seconds"])
        elif mode == "session":
            text = config.duration_text(time.time() - self.ov.session_started, c["seconds"])
            done = over                  # limite de session dépassée : le temps passe au rouge
        elif mode == "stopwatch":
            text = config.duration_text(self.elapsed(), True)
        else:
            left = c["countdown_min"] * 60 - self.elapsed()
            done = left <= 0
            text = config.duration_text(max(0, left + (0.999 if left > 0 else 0)), True)
        self.label.set_markup(f'<span size="{c["size"] * 1024}">{GLib.markup_escape_text(text)}</span>')
        self.label.set_css_classes(["ld-clock"] + (["done"] if done else []))
        if hasattr(self, "start_btn"):
            self.start_btn.set_label(tr("Pause") if self.running else tr("Start"))
        self.queue_resize()


SOURCE_LABELS = (("all", "All"), ("log", "YAML"), ("ra", "RetroAchievements"), ("steam", "Steam"), ("gog", "GOG"))


class AchievementList(Gtk.Box):
    """Sous-menu du widget des succès : liste complète du jeu (complétion, recherche, filtre, tri,
    source, progression des compteurs, épinglage 📌, révélation d'un succès secret 👁). Relue au
    rythme du sondage (2 s) quand elle est dépliée, et reconstruite seulement si quelque chose a changé."""

    def __init__(self, card):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, margin_top=8)
        self.card, self.ov, self.cfg = card, card.ov, card.cfg
        self._sig = None
        self.query = ""
        self.revealed = set()     # secrets révélés un par un (le temps de l'overlay seulement)
        self._sources = None
        top = Gtk.Box(spacing=10, margin_bottom=6)
        self.summary = Gtk.Label(xalign=0, hexpand=True, css_classes=["ld-list-summary"])
        self.percent = Gtk.Label(xalign=1, css_classes=["ld-list-summary"])
        top.append(self.summary)
        top.append(self.percent)
        self.append(top)
        self.bar = Gtk.ProgressBar(margin_bottom=8)
        self.bar.add_css_class("ld-bar")
        self.append(self.bar)
        self.search = Gtk.SearchEntry(margin_bottom=6)
        if hasattr(self.search, "set_placeholder_text"):   # GTK >= 4.10
            self.search.set_placeholder_text(tr("Search achievements…"))
        self.search.connect("search-changed", self._on_search)
        self.append(self.search)
        # Filtre, tri, source : boutons liés (pas de menu déroulant — popups, cf. ClockCard).
        self.append(chips([("all", tr("All")), ("unlocked", tr("Unlocked")), ("locked", tr("Locked"))],
                          self.cfg["filter"], lambda k: self._set("filter", k)))
        self.append(chips([("origin", tr("Default")), ("recent", tr("Recent")), ("progress", tr("Progress")),
                           ("points", tr("Points"))], self.cfg["sort"], lambda k: self._set("sort", k)))
        self.source_slot = Gtk.Box()
        self.append(self.source_slot)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.scroll = Gtk.ScrolledWindow(child=self.rows, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         css_classes=["ld-list-scroll"])
        self.append(self.scroll)
        self.apply()

    def _set(self, key, value):
        if self.cfg[key] != value:
            self.cfg[key] = value
            self.ov.save()
            self.reload()

    def _on_search(self, entry):
        self.query = entry.get_text()
        self.reload()

    def apply(self):
        self.scroll.set_size_request(self.cfg["width"], self.cfg["height"])
        self._sig = None
        self.reload()

    def force(self):
        self._sig = None
        self.reload()

    def _source_row(self, sources):
        """Filtre par source, seulement si le jeu en a plusieurs."""
        if sources == self._sources:
            return
        self._sources = sources
        while (child := self.source_slot.get_first_child()) is not None:
            self.source_slot.remove(child)
        if len(sources) > 1:
            opts = [(k, tr(l) if k == "all" else l) for k, l in SOURCE_LABELS if k == "all" or k in sources]
            row = chips(opts, self.cfg["source"] if self.cfg["source"] in sources else "all",
                        lambda k: self._set("source", k))
            row.set_hexpand(True)
            self.source_slot.append(row)

    def reload(self):
        """Relit les succès ; ne touche aux lignes que si l'affichage doit changer."""
        if self.ov.con is None or self.ov.gid is None:
            return
        try:
            items = self.ov.achievements()
            reveal = tracker.show_hidden(self.ov.con)
        except Exception as e:   # base verrouillée, YAML illisible… : on garde l'affichage
            print("overlay:", e)
            return
        sources = data.sources_of(items)
        source = self.cfg["source"] if self.cfg["source"] in sources else "all"
        pins = tuple(self.ov.tracked_keys())
        sig = (self.ov.gid, self.cfg["filter"], self.cfg["sort"], source, self.query, self.cfg["size"],
               reveal, frozenset(self.revealed), pins, self.ov.icons_gen, self.cfg["icons"],
               tuple((a["key"], a["done"], a["progress"], a["unlocked_at"]) for a in items))
        if sig == self._sig:
            return
        self._sig = sig
        self._source_row(sources)
        done, total, frac = data.list_summary(items)
        self.card.set_summary(done, total, frac)
        self.summary.set_label(tr("{done}/{total} unlocked", done=done, total=total) if total
                               else tr("no achievements for this game"))
        self.percent.set_label(f"{round(frac * 100)} %" if total else "")
        self.bar.set_visible(bool(total))
        self.bar.set_fraction(frac)
        while (child := self.rows.get_first_child()) is not None:
            self.rows.remove(child)
        shown = data.sort_items(data.visible_items(items, self.cfg["filter"], self.query, source,
                                                   reveal, self.revealed), self.cfg["sort"])
        if total and not shown:
            self.rows.append(Gtk.Label(label=tr("no achievement matches the filter"),
                                       css_classes=["ld-ach-desc"], margin_top=8))
        for a in shown:
            self.rows.append(self._row(a, tracker.is_masked(a, reveal or a["key"] in self.revealed), pins))
        self.card.queue_resize()

    def _row(self, a, mask, pins):
        size = self.cfg["size"] * 1024
        row = Gtk.Box(spacing=10, css_classes=["ld-list-row"] + (["done"] if a["done"] else []))
        if mask:
            lead = Gtk.Label(label="❔", css_classes=["ld-list-icon"], valign=Gtk.Align.CENTER)
        elif a["done"] or a.get("icon_url"):
            lead = ach_icon(self.ov, a, 26, locked=not a["done"])
        else:
            lead = Gtk.Label(label="🔒", css_classes=["ld-list-icon"], valign=Gtk.Align.CENTER)
        lead.set_size_request(28, -1)
        row.append(lead)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
        title = Gtk.Label(xalign=0, wrap=True, css_classes=["ld-list-title"])
        title.set_markup(f'<span size="{size}">'
                         f'{GLib.markup_escape_text(tr("Hidden achievement") if mask else a["title"])}</span>')
        text.append(title)
        if a["description"] and not mask:
            desc = Gtk.Label(xalign=0, wrap=True, css_classes=["ld-ach-desc"])
            desc.set_markup(f'<span size="{round(size * 0.85)}">'
                            f'{GLib.markup_escape_text(a["description"])}</span>')
            text.append(desc)
        if not mask and not a["done"] and a["target"] > 1:
            prog = Gtk.Box(spacing=8, margin_top=3)
            bar = Gtk.ProgressBar(fraction=a["progress"] / a["target"], hexpand=True,
                                  valign=Gtk.Align.CENTER)
            bar.add_css_class("ld-bar")
            prog.append(bar)
            prog.append(Gtk.Label(label=f"{a['progress']}/{a['target']}", css_classes=["ld-ach-desc"]))
            text.append(prog)
        row.append(text)
        if not mask:   # ni date ni points sous le masque : ils trahiraient le succès
            side = None
            if a["done"] and a["unlocked_at"]:
                date = datetime.datetime.fromtimestamp(a["unlocked_at"]).strftime("%d/%m/%Y")
                side = Gtk.Label(label=date, css_classes=["ld-ach-desc", "ld-list-date"])
            elif a["points"]:
                side = Gtk.Label(label=tr("{points} pts", points=a["points"]), css_classes=["ld-ach-desc"])
            if side is not None:
                side.set_valign(Gtk.Align.CENTER)
                row.append(side)
        else:
            eye = Gtk.Button(label="👁", has_frame=False, css_classes=["ld-eye"], valign=Gtk.Align.CENTER,
                             tooltip_text=tr("Reveal this achievement"))
            eye.connect("clicked", lambda _b, k=a["key"]: (self.revealed.add(k), self.reload()))
            row.append(eye)
        pin = Gtk.ToggleButton(label="📌", has_frame=False, css_classes=["ld-pin"], valign=Gtk.Align.CENTER,
                               active=a["key"] in pins, tooltip_text=tr("Track this achievement"))
        pin.connect("toggled", lambda b, k=a["key"]: self.ov.set_pinned(k, b.get_active()))
        row.append(pin)
        return row


class AchievementsCard(Card):
    """Notifications des nouveaux succès (icône réelle, points, file d'attente, son, animation) ;
    overlay ouvert, un bouton déplie en sous-menu la liste complète des succès du jeu (AchievementList)."""
    KEY, TITLE = "achievements", "Achievements"

    def __init__(self, ov):
        self.queue, self.current, self.until, self._leaving = deque(), None, 0.0, False
        super().__init__(ov)
        self.icon_slot = Gtk.Box(valign=Gtk.Align.CENTER)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
        self.title, self.desc = (Gtk.Label(xalign=0, css_classes=["ld-ach-title"]),
                                 Gtk.Label(xalign=0, wrap=True, max_width_chars=36,
                                           css_classes=["ld-ach-desc"]))
        text.append(self.title)
        text.append(self.desc)
        self.queue_label = Gtk.Label(css_classes=["ld-queue"], valign=Gtk.Align.START, visible=False,
                                     tooltip_text=tr("More achievements waiting"))
        toast = Gtk.Box(spacing=12)
        toast.append(self.icon_slot)
        toast.append(text)
        toast.append(self.queue_label)
        self.toast = Gtk.Revealer(child=toast, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                                  transition_duration=TOAST_ANIM_MS, reveal_child=True)
        self.body.append(self.toast)
        # Bouton du sous-menu : « Liste des succès · 12/30 » ▸/▾ (déplié en ligne, pas de popover).
        self.list_btn = Gtk.ToggleButton(active=self.cfg["list_open"], css_classes=["ld-list-toggle"])
        btn = Gtk.Box(spacing=8)
        self.list_arrow = Gtk.Image()
        self.list_label = Gtk.Label(label=tr("Achievement list"), xalign=0, hexpand=True)
        self.list_count = Gtk.Label(css_classes=["ld-ach-desc"])
        for w in (self.list_arrow, self.list_label, self.list_count):
            btn.append(w)
        self.list_btn.set_child(btn)
        self.list_btn.connect("toggled", self._list_toggled)
        self.body.append(self.list_btn)
        self.list = AchievementList(self)
        self.body.append(self.list)
        self._render()
        self.on_mode()

    def build_settings(self):
        self._setting_row(tr("Display time (s)"), self._spin("duration", 2, 30))
        self._setting_row(tr("Sound"), self._switch("sound"))
        self._setting_row(tr("Achievement icons"), self._switch("icons"))
        self._setting_row(tr("List text size"), self._spin("size", 8, 40))
        self._setting_row(tr("List width"), self._spin("width", 200, 1200, 20))
        self._setting_row(tr("List height"), self._spin("height", 120, 1000, 20))
        test = Gtk.Button(label=tr("Test"))
        test.connect("clicked", lambda _b: self.push(
            {"title": tr("Achievement unlocked"), "description": tr("Preview"), "icon": data.TROPHY,
             "icon_url": "", "points": None}))
        self._pop_box.append(test)

    def apply(self):
        super().apply()
        if hasattr(self, "list"):
            self.list.apply()
            self._render()

    def set_summary(self, done, total, frac):
        self.list_count.set_label(f"{done}/{total} · {round(frac * 100)} %" if total else "")

    def _list_toggled(self, btn):
        self.cfg["list_open"] = btn.get_active()
        self.ov.save()
        self.on_mode()

    def list_shown(self):
        return self.interactive and self.cfg["list_open"]

    def on_mode(self):
        if not hasattr(self, "list"):
            return
        self.list_btn.set_visible(self.interactive)
        self.list_arrow.set_from_icon_name("pan-down-symbolic" if self.cfg["list_open"]
                                           else "pan-end-symbolic")
        self.list.set_visible(self.list_shown())
        if self.interactive:
            self.list.reload()
        self._render()
        self.queue_resize()

    def push(self, ach):
        if self.cfg["sound"]:
            rewind.play_sound()
        self.queue.append(ach)
        self.tick()

    def wants_display(self):
        return self.current is not None

    def tick(self):
        now = time.monotonic()
        if self.current and not self._leaving and now >= self.until:
            self._leaving = True                     # sortie animée, puis on passe au suivant
            self.toast.set_reveal_child(False)
            GLib.timeout_add(TOAST_ANIM_MS + 50, self._left)
        if self.current is None and self.queue:
            self.current = self.queue.popleft()
            self.until = now + self.cfg["duration"]
            self.toast.set_reveal_child(False)       # entrée animée : replié, puis déplié une fois affiché
            self.ov.refresh()
            GLib.timeout_add(30, lambda: self.toast.set_reveal_child(True) and False)
        self._render()

    def _left(self):
        self.current, self._leaving = None, False
        self._render()
        self.ov.refresh()
        if self.queue:
            self.tick()
        return False

    def _render(self):
        a = self.current or {"title": tr("Achievement unlocked"), "description": "", "icon": data.TROPHY}
        if not hasattr(self, "toast"):
            return
        icon_sig = (id(self.current), a.get("icon_url"), a.get("icon"), self.ov.icons_gen, self.cfg["icons"])
        if icon_sig != getattr(self, "_icon_sig", None):     # pas de reconstruction à chaque seconde
            self._icon_sig = icon_sig
            while (child := self.icon_slot.get_first_child()) is not None:
                self.icon_slot.remove(child)
            self.icon_slot.append(ach_icon(self.ov, a, 40))
        self.title.set_label(a["title"])
        desc = a["description"]
        if a.get("points"):
            desc = (desc + " · " if desc else "") + tr("{points} pts", points=a["points"])
        self.desc.set_label(desc)
        self.desc.set_visible(bool(desc))
        self.queue_label.set_label(f"+{len(self.queue)}")
        self.queue_label.set_visible(bool(self.queue) and self.current is not None)
        # Ouvert sans notification en cours : seul le sous-menu reste (pas de faux « Succès débloqué »).
        self.toast.set_visible(self.current is not None or not self.interactive)


class TrackedCard(Card):
    """Succès suivis : ceux épinglés (📌) dans la liste, avec leur progression ; aucun épinglé →
    les plus avancés (option « auto »)."""
    KEY, TITLE = "tracked", "Tracked achievements"

    def __init__(self, ov):
        self._sig, self._has = None, False
        super().__init__(ov)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.body.append(self.rows)
        self.hint = Gtk.Label(label=tr("Pin achievements in the list (📌) to follow them here."),
                              wrap=True, xalign=0, max_width_chars=34, css_classes=["ld-ach-desc"])
        self.body.append(self.hint)
        self.apply()

    def build_settings(self):
        self._setting_row(tr("Most advanced when none is pinned"), self._switch("auto", after=self.force))
        self._setting_row(tr("How many (auto)"), self._spin("count", 1, 10, after=self.force))
        self._setting_row(tr("Text size"), self._spin("size", 8, 40, after=self.force))
        self._setting_row(tr("Width"), self._spin("width", 200, 1200, 20))

    def apply(self):
        super().apply()
        if hasattr(self, "rows"):
            self.rows.set_size_request(self.cfg["width"], -1)
            self.hint.set_size_request(self.cfg["width"], -1)
            self.reload()

    def force(self):
        self._sig = None
        self.reload()

    def wants_display(self):
        return self.cfg["pinned"] and self._has

    def on_mode(self):
        if hasattr(self, "hint"):
            self.hint.set_visible(self.interactive and not self._has)

    def reload(self):
        if self.ov.con is None or self.ov.gid is None:
            return
        try:
            items = self.ov.achievements()
            reveal = tracker.show_hidden(self.ov.con)
        except Exception as e:
            print("overlay:", e)
            return
        shown, auto = data.tracked_items(items, self.ov.tracked_keys(), self.cfg["auto"], self.cfg["count"])
        sig = (self.ov.gid, auto, reveal, self.cfg["size"], self.ov.icons_gen,
               tuple((a["key"], a["done"], a["progress"]) for a in shown))
        if sig == self._sig:
            return
        self._sig = sig
        had, self._has = self._has, bool(shown)
        while (child := self.rows.get_first_child()) is not None:
            self.rows.remove(child)
        size = self.cfg["size"] * 1024
        for a in shown:
            mask = tracker.is_masked(a, reveal)
            row = Gtk.Box(spacing=10, css_classes=["ld-tracked-row"] + (["done"] if a["done"] else []))
            row.append(Gtk.Label(label="❔", valign=Gtk.Align.CENTER) if mask
                       else ach_icon(self.ov, a, 26, locked=not a["done"]))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
            title = Gtk.Label(xalign=0, wrap=True, css_classes=["ld-list-title"])
            title.set_markup(f'<span size="{size}">{GLib.markup_escape_text(tr("Hidden achievement") if mask else a["title"])}</span>')
            text.append(title)
            if a["done"]:
                text.append(Gtk.Label(label=tr("Unlocked ✓"), xalign=0, css_classes=["ld-ach-desc"]))
            elif a["target"] > 1:
                prog = Gtk.Box(spacing=8, margin_top=3)
                bar = Gtk.ProgressBar(fraction=a["progress"] / a["target"], hexpand=True, valign=Gtk.Align.CENTER)
                bar.add_css_class("ld-bar")
                prog.append(bar)
                prog.append(Gtk.Label(label=f"{a['progress']}/{a['target']}", css_classes=["ld-ach-desc"]))
                text.append(prog)
            elif a["description"] and not mask:
                desc = Gtk.Label(xalign=0, wrap=True, css_classes=["ld-ach-desc"])
                desc.set_markup(f'<span size="{round(size * 0.85)}">{GLib.markup_escape_text(a["description"])}</span>')
                text.append(desc)
            row.append(text)
            self.rows.append(row)
        self.on_mode()
        if had != self._has:
            self.ov.refresh()
        self.queue_resize()


class NotesCard(Card):
    """Notes du jeu (les mêmes que la page Notes) : un onglet par note, « + » pour en ajouter."""
    KEY, TITLE = "notes", "Notes"

    def __init__(self, ov):
        self._dirty, self._save_id, self._loading = False, 0, False
        self.nid, self._notes, self._tabs_sig = None, [], None
        super().__init__(ov)
        self.tabs = Gtk.Box(css_classes=["linked", "ld-tabs"])
        tabs_scroll = Gtk.ScrolledWindow(child=self.tabs, hexpand=True, vscrollbar_policy=Gtk.PolicyType.NEVER)
        tabs_scroll.set_propagate_natural_height(True)
        add = Gtk.Button(icon_name="list-add-symbolic", has_frame=False, tooltip_text=tr("New note"))
        add.connect("clicked", self._on_add)
        self.tabs_row = Gtk.Box(spacing=4, margin_bottom=6)
        self.tabs_row.append(tabs_scroll)
        self.tabs_row.append(add)
        # Supprimer : pas de boîte de dialogue (popups) — 1er clic arme le bouton, 2e clic (≤ 4 s) supprime.
        self.del_btn = Gtk.Button(icon_name="user-trash-symbolic", has_frame=False, tooltip_text=tr("Delete note"))
        self.del_btn.connect("clicked", self._on_delete)
        self._del_armed = 0
        self.tabs_row.append(self.del_btn)
        self.body.append(self.tabs_row)
        self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=10, right_margin=10,
                                 top_margin=8, bottom_margin=8, editable=False, cursor_visible=False)
        self.scroll = Gtk.ScrolledWindow(child=self.view, hexpand=True, vexpand=True,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER)
        # les cases à cocher sont dessinées par-dessus la zone de défilement (cf. mdrender)
        self.area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        for adj in (self.scroll.get_vadjustment(), self.scroll.get_hadjustment()):
            adj.connect("value-changed", lambda *_: self.area.queue_draw())
        stack = Gtk.Overlay(child=self.scroll)
        stack.add_overlay(self.area)
        self.body.append(stack)
        self.md = MarkdownRenderer(self.view, self.area)
        self.view.get_buffer().connect("changed", self._changed)
        self.load()
        self.apply()

    def extra_classes(self):
        return ["ld-notes"]

    def build_settings(self):
        self._setting_row(tr("Text size"), self._spin("size", 8, 40))
        self._setting_row(tr("Width"), self._spin("width", 200, 1200, 20))
        self._setting_row(tr("Height"), self._spin("height", 120, 1000, 20))

    def apply(self):
        super().apply()
        if hasattr(self, "md"):
            self.scroll.set_size_request(self.cfg["width"], self.cfg["height"])
            self.md.set_font_size(self.cfg["size"])

    def load(self):
        """(Re)lit les notes en base — sauf modification locale pas encore enregistrée."""
        if self._dirty:
            return
        self._notes = notes_of(self.ov.con, self.ov.gid)
        if self.nid not in {n["id"] for n in self._notes}:
            self.nid = self._notes[0]["id"] if self._notes else None
        note = next((n for n in self._notes if n["id"] == self.nid), None)
        text = note["body"] if note else ""
        b = self.view.get_buffer()
        if b.get_text(b.get_start_iter(), b.get_end_iter(), True) != text:
            self._loading = True
            b.set_text(text)
            self._loading = False
        self._fill_tabs()

    def _fill_tabs(self):
        sig = (self.nid, tuple((n["id"], n["title"]) for n in self._notes))
        if sig == self._tabs_sig:
            return
        self._tabs_sig = sig
        while (child := self.tabs.get_first_child()) is not None:
            self.tabs.remove(child)
        first = None
        for i, n in enumerate(self._notes or [{"id": None, "title": ""}]):
            b = Gtk.ToggleButton(label=note_label(n, i), active=(n["id"] == self.nid))
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_tab, n["id"])
            self.tabs.append(b)
        self._sync_tabs()

    def _sync_tabs(self):
        # fermé : la barre d'onglets n'apparaît que s'il y a plusieurs notes (pour savoir laquelle est lue)
        self.tabs_row.set_visible(self.interactive or len(self._notes) > 1)
        if hasattr(self, "del_btn"):
            self.del_btn.set_visible(self.interactive and self.nid is not None)

    def _disarm(self):
        if self._del_armed:
            GLib.source_remove(self._del_armed)
        self._del_armed = 0
        self.del_btn.set_child(None)
        self.del_btn.set_icon_name("user-trash-symbolic")
        self.del_btn.remove_css_class("destructive-action")
        return False

    def _on_delete(self, _b):
        if self.nid is None:
            return
        if not self._del_armed:
            self.del_btn.set_label(tr("Delete?"))
            self.del_btn.add_css_class("destructive-action")
            self._del_armed = GLib.timeout_add_seconds(4, lambda: (setattr(self, "_del_armed", 0), self._disarm())[-1])
            return
        self._disarm()
        if self._save_id:                     # la note disparaît : rien à enregistrer
            GLib.source_remove(self._save_id)
            self._save_id = 0
        self._dirty = False
        idx = next((i for i, n in enumerate(self._notes) if n["id"] == self.nid), 0)
        delete_note(self.ov.con, self.nid)
        rest = notes_of(self.ov.con, self.ov.gid)
        self.nid = rest[min(idx, len(rest) - 1)]["id"] if rest else None
        self._tabs_sig = None
        self.load()

    def _on_tab(self, btn, nid):
        if not btn.get_active() or nid == self.nid:
            return
        if self._del_armed:
            self._disarm()
        self.flush()
        self.nid = nid
        self.load()

    def select(self, nid):
        """Affiche la note `nid` (récap Rewind)."""
        self.flush()
        self.nid, self._tabs_sig = nid, None
        self.load()

    def _on_add(self, _b):
        self.flush()
        self.nid = add_note(self.ov.con, self.ov.gid)
        self.load()
        self.view.grab_focus()

    def on_mode(self):
        self.view.set_editable(self.interactive)
        self.view.set_cursor_visible(self.interactive)
        self.md.set_interactive(self.interactive)
        self._sync_tabs()
        if self.interactive:
            self.load()
            self.view.grab_focus()
        else:
            self.flush()

    def _changed(self, buf):
        if self._loading:
            return
        self._dirty = True
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(700, self.flush)

    def flush(self):
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = 0
        if self._dirty:
            b = self.view.get_buffer()
            text = b.get_text(b.get_start_iter(), b.get_end_iter(), True)   # marqueurs compris
            created = self.nid is None
            self.nid = save_note(self.ov.con, self.ov.gid, self.nid, text[:-1] if text.endswith("\n") else text)
            self._dirty = False
            if created and self.nid is not None:
                self._notes = notes_of(self.ov.con, self.ov.gid)
                self._fill_tabs()
        return False


def ago_text(sec):
    """« il y a 3 h », « hier », « il y a 12 jours », « il y a 2 mois »."""
    h = max(0, int(sec)) // 3600
    if h < 24:
        return tr("{n} h ago", n=max(1, h))
    d = h // 24
    if d == 1:
        return tr("yesterday")
    if d < 60:
        return tr("{n} days ago", n=d)
    return tr("{n} months ago", n=d // 30)


class RewindCard(Card):
    """Rewind : tampon de replay (les N dernières minutes, gpu-screen-recorder), enregistrement de X
    minutes du tampon, captures d'écran (manuelles, et automatiques à chaque succès : image ou extrait),
    galerie de la session et récap de la session précédente quand il est pertinent."""
    KEY, TITLE = "rewind", "Rewind"
    MSG_SEC = 5
    RECAP_HINT_SEC = 15
    THUMBS = 8
    THUMB_W, THUMB_H = 112, 63            # miniatures 16:9 : 4 par ligne ≈ 470 px de large
    PREVIEW_W, PREVIEW_H = 480, 270

    def __init__(self, ov):
        self.state, self.msg, self.msg_until = "off", None, 0.0
        self.recap, self.recap_until = None, 0.0
        self.session_caps = []
        self._memo_dirty, self._memo_save_id, self._memo_loading = False, 0, False
        self._restart_id = 0
        self._reopen = False                # overlay à rouvrir après la capture en cours
        self.input_reader = None            # lecture des commandes (« Show inputs »)
        self.recorder = rewind.Recorder(lambda st, ok: GLib.idle_add(self._on_state, st))
        super().__init__(ov)
        self._build_body()
        self.on_mode()

    # -- réglages
    def build_settings(self):
        self._setting_row(tr("Replay buffer"), self._switch("replay", after=self.restart))
        self._setting_row(tr("Buffer length (min)"), self._spin("buffer_min", 1, 30, after=self.restart_later))
        self._setting_row(tr("Frame rate"), self._spin("fps", 15, 144, 5, after=self.restart_later))
        self._setting_row(tr("Bitrate (kbit/s)"), self._spin("bitrate", 2000, 100000, 1000, after=self.restart_later))
        self._pop_box.append(Gtk.Label(label=tr("Sound"), xalign=0))
        self._chips("audio_src", [("game", tr("Game only")), ("desktop", tr("Whole desktop")), ("none", tr("None"))],
                    after=self.restart)
        self._pop_box.append(Gtk.Label(label=tr("Capture"), xalign=0))
        self._chips("capture", [("monitor", tr("Game screen")), ("portal", tr("Ask (portal)"))], after=self.restart)
        self._pop_box.append(Gtk.Label(label=tr("On each achievement"), xalign=0))
        self._chips("on_achievement", [("none", tr("Nothing")), ("screenshot", tr("Screenshot")),
                                       ("clip", tr("Video clip"))])
        self._setting_row(tr("Clip length (s)"), self._spin("clip_sec", 5, 120, 5))
        sw = self._switch("show_inputs", after=self.sync_inputs)
        sw.set_tooltip_text(tr("Gamepad inputs drawn on saved videos only, not on screen"))
        self._setting_row(tr("Show inputs"), sw)
        self._setting_row(tr("Recap of the previous session"), self._switch("recap"))
        self._setting_row(tr("Recap after (hours away)"), self._spin("recap_hours", 0, 720))

    def restart(self):
        if self.ov.gid is not None:
            self.start_recorder()

    def restart_later(self):
        """Valeur numérique : on attend la fin des clics avant de relancer l'enregistreur."""
        if self._restart_id:
            GLib.source_remove(self._restart_id)
        self._restart_id = GLib.timeout_add(1500, lambda: (setattr(self, "_restart_id", 0), self.restart(), False)[-1])

    # -- corps
    def _build_body(self):
        self.add_css_class("ld-rewind")
        status = Gtk.Box(spacing=8)
        self.dot = Gtk.Label(label="●", css_classes=["ld-rec", "off"])
        self.status = Gtk.Label(xalign=0, hexpand=True, wrap=True, max_width_chars=40, css_classes=["ld-status"])
        status.append(self.dot)
        status.append(self.status)
        self.body.append(status)
        self.msg_label = Gtk.Label(xalign=0, wrap=True, max_width_chars=40, css_classes=["ld-alert"], visible=False)
        self.body.append(self.msg_label)

        self.actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8)
        save_row = Gtk.Box(spacing=6)
        self.save_btn = Gtk.Button(label=tr("Save the last"))
        self.save_btn.connect("clicked", lambda _b: self.save_replay())
        self.save_spin = Gtk.SpinButton.new_with_range(1, 30, 1)
        self.save_spin.set_value(self.cfg["save_min"])
        self.save_spin.connect("value-changed", self._on_save_min)
        save_row.append(self.save_btn)
        save_row.append(self.save_spin)
        save_row.append(Gtk.Label(label=tr("min"), hexpand=True, xalign=0))
        self.actions.append(save_row)
        shot_row = Gtk.Box(spacing=6)
        shot = Gtk.Button()
        sb = Gtk.Box(spacing=6)
        sb.append(Gtk.Image(icon_name="camera-photo-symbolic"))
        sb.append(Gtk.Label(label=tr("Screenshot")))
        shot.set_child(sb)
        shot.connect("clicked", lambda _b: self.screenshot())
        shot_row.append(shot)
        shot_row.append(Gtk.Box(hexpand=True))
        for icon, kind, tip in (("folder-pictures-symbolic", "pictures", tr("Open the screenshots folder")),
                                ("folder-videos-symbolic", "videos", tr("Open the videos folder"))):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip)
            b.connect("clicked", lambda _b, k=kind: self._open_folder(k))
            shot_row.append(b)
        self.actions.append(shot_row)
        # pense-bête de la session : rappelé par le récap la prochaine fois
        self.memo_entry = Gtk.Entry(hexpand=True, placeholder_text=tr("Note to self: where you left off…"),
                                    tooltip_text=tr("Shown in the recap next time you play"))
        self.memo_entry.connect("changed", self._on_memo_changed)
        self.memo_entry.connect("activate", lambda _e: self.flush_memo())
        self.actions.append(self.memo_entry)
        self.body.append(self.actions)

        self.preview = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, css_classes=["ld-preview"],
                                   visible=False, margin_top=8, can_shrink=True, halign=Gtk.Align.CENTER)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.preview.set_visible(False) or self.queue_resize())
        self.preview.add_controller(click)
        self.body.append(self.preview)

        self.gallery_title = Gtk.Label(label=tr("This session").upper(), xalign=0, css_classes=["ld-section"])
        self.gallery = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                                   min_children_per_line=4, column_spacing=6, row_spacing=6, homogeneous=True)
        self.body.append(self.gallery_title)
        self.body.append(self.gallery)

        self.recap_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        head = Gtk.Box(spacing=6, margin_top=8)
        head.append(Gtk.Label(label=tr("Last time").upper(), xalign=0, hexpand=True, css_classes=["ld-section"]))
        hide = Gtk.Button(icon_name="window-close-symbolic", has_frame=False, tooltip_text=tr("Hide the recap"))
        hide.connect("clicked", lambda _b: self._hide_recap())
        head.append(hide)
        self.recap_box.append(head)
        self.recap_title = Gtk.Label(xalign=0, wrap=True, css_classes=["ld-recap-title"])
        self.recap_stats = Gtk.Label(xalign=0, wrap=True, css_classes=["ld-ach-desc"])
        self.recap_memo = Gtk.Label(xalign=0, wrap=True, max_width_chars=44, css_classes=["ld-recap-memo"])
        # progression des succès : avant → après la session
        self.recap_progress = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=4)
        self.recap_progress_label = Gtk.Label(xalign=0, css_classes=["ld-ach-desc"])
        self.recap_bar = Gtk.LevelBar(min_value=0, max_value=1, css_classes=["ld-recap-bar"])
        self.recap_progress.append(self.recap_progress_label)
        self.recap_progress.append(self.recap_bar)
        # notes modifiées pendant la session
        self.recap_notes_title = Gtk.Label(label=tr("Notes edited").upper(), xalign=0, css_classes=["ld-section"])
        self.recap_notes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        # succès de la session, chacun avec la capture qui le montre (miniature), puis les autres captures
        self.recap_unlocks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=4)
        self.recap_others = Gtk.Label(label=tr("Other captures").upper(), xalign=0, css_classes=["ld-section"])
        self.recap_gallery = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                                         min_children_per_line=4, column_spacing=6, row_spacing=6, homogeneous=True)
        for w in (self.recap_title, self.recap_stats, self.recap_memo, self.recap_progress, self.recap_unlocks,
                  self.recap_notes_title, self.recap_notes, self.recap_others, self.recap_gallery):
            self.recap_box.append(w)
        self.body.append(self.recap_box)
        self._render_status()

    def _sync_settings(self):
        # réglages nombreux : dépliés, ils remplacent le contenu (sinon la carte dépasse l'écran)
        super()._sync_settings()
        self.body.set_visible(not self._pop_box.get_visible())

    def _on_save_min(self, spin):
        self.cfg["save_min"] = int(spin.get_value())
        self.ov.save()

    # -- états
    def wants_display(self):
        now = time.monotonic()
        return (self.cfg["pinned"] or (self.msg is not None and now < self.msg_until)
                or (self.recap is not None and now < self.recap_until))

    def on_mode(self):
        if not hasattr(self, "actions"):
            return
        i = self.interactive
        self.actions.set_visible(i)
        self.gallery_title.set_visible(i and bool(self.session_caps))
        self.gallery.set_visible(i and bool(self.session_caps))
        self.recap_box.set_visible(i and self.recap is not None)
        if not i:
            self.preview.set_visible(False)
        self.sync_inputs()
        self._render_status()
        self.queue_resize()

    def tick(self):
        if not hasattr(self, "status"):
            return
        now = time.monotonic()
        if self.msg is not None and now >= self.msg_until and not (self.recap and now < self.recap_until):
            self.msg = None
            self.ov.refresh()
        self.sync_inputs()
        self._render_status()

    def flash(self, text, sec=None):
        self.msg, self.msg_until = text, time.monotonic() + (sec or self.MSG_SEC)
        self._render_status()
        self.ov.refresh()

    def _render_status(self):
        r = self.recorder
        if self.state == "recording" and r.running():
            have = r.buffered()
            text = (tr("Replay: last {min} min", min=self.cfg["buffer_min"]) if have >= r.buffer_sec
                    else tr("Replay: {time} buffered", time=config.duration_text(have)))
            src = self.cfg["audio_src"]
            names = getattr(self, "audio_names", [])
            text += " · " + (tr("sound: {apps}", apps=", ".join(names)) if src == "game" and names
                             else tr("sound: game not found yet") if src == "game"
                             else tr("sound: whole desktop") if src == "desktop" else tr("no sound"))
            rec = True
        elif self.state == "waiting":
            text, rec = tr("Replay: waiting for the game window…"), False
        elif self.state == "unsupported":
            text, rec = tr("Replay unavailable on this display ({output}): gpu-screen-recorder cannot see it",
                           output=self.output() or "?"), False
        elif self.state == "missing":
            text, rec = tr("Replay unavailable: install gpu-screen-recorder"), False
        elif self.state == "error":
            text, rec = tr("Replay stopped: {error}", error=r.error or "?"), False
        else:
            text, rec = tr("Replay off"), False
        self.status.set_label(text)
        self.dot.set_css_classes(["ld-rec"] + ([] if rec else ["off"]))
        self.save_btn.set_sensitive(rec)
        self.save_spin.set_sensitive(rec)
        show_msg = self.msg is not None
        self.msg_label.set_visible(show_msg)
        if show_msg:
            self.msg_label.set_label(self.msg)
        # fermé : seulement le témoin (si « toujours visible ») et les messages
        self.status.set_visible(self.interactive or self.cfg["pinned"])
        self.dot.set_visible(self.interactive or self.cfg["pinned"])

    def _on_state(self, state):
        self.state = state
        if state == "error":
            self.flash(tr("Replay stopped: {error}", error=self.recorder.error or "?"), 8)
        self._render_status()
        return False

    # -- enregistreur
    def output(self):
        """Sortie (connecteur) où s'affiche l'overlay — donc le jeu —, ou None si inconnue."""
        mon = None
        win = self.ov.win
        if win is not None and win.get_surface() is not None:
            mon = Gdk.Display.get_default().get_monitor_at_surface(win.get_surface())
        mon = mon or getattr(self.ov, "_ls_monitor", None)
        return mon.get_connector() if mon is not None else None

    def target(self):
        """(cible, gsr_ok) : l'écran du jeu tel que gpu-screen-recorder le connaît, ou le portail.
        Sortie virtuelle (compositeur imbriqué comme CyberRealm : « HEADLESS-1 ») : gsr_ok False —
        on ne retombe JAMAIS sur un autre écran, qui montrerait autre chose que le jeu."""
        if self.cfg["capture"] == "portal" or self.in_cyberrealm():
            return "portal", True
        out = self.output()
        known = rewind.gsr_monitors()
        if out and out in known:
            return out, True
        if out is None and len(known) <= 1:
            return "screen", True           # un seul écran : pas d'ambiguïté
        return out, False

    # -- CyberRealm : capture de la FENÊTRE du jeu par le portail du compositeur
    def in_cyberrealm(self):
        tr_ = self.ov.tracker
        return tr_ is not None and tr_.kind == "cyberrealm"

    def _game_window_choice(self):
        """Désignation de la fenêtre du jeu pour le portail de CyberRealm (app_id, sinon titre)."""
        w = self.ov.tracker.window if self.ov.tracker is not None else None
        if w is None:
            return None
        return w.app_id or w.title or None

    def _prepare_portal(self):
        """CyberRealm : annonce au compositeur la fenêtre à donner au portail (pas de sélecteur).
        Faux si la fenêtre du jeu n'est pas encore connue."""
        if not self.in_cyberrealm():
            return True
        choice = self._game_window_choice()
        return bool(choice) and rewind.cyberrealm_auto_choice(choice)

    def start_recorder(self):
        if not (self.cfg["enabled"] and self.cfg["replay"]):
            self.recorder.stop()
            self.state = "off"
            self._render_status()
            return
        c = self.cfg
        cyber = self.in_cyberrealm()
        # sans la fenêtre du jeu, l'overlay est caché : son écran, celui à filmer, est inconnu
        if self.ov.game_missing() or (cyber and not self._prepare_portal()):
            # fenêtre du jeu pas encore trouvée : on réessaie (jamais de capture d'une autre fenêtre)
            self.recorder.stop()
            self.state = "waiting"
            self._render_status()
            if not getattr(self, "_wait_id", 0):
                def retry():
                    self._wait_id = 0
                    if self.ov.win is not None and not self.recorder.running():
                        try:
                            self.start_recorder()
                        except Exception as e:     # jamais de boucle de réessai morte en silence
                            print("overlay: rewind:", e, file=sys.stderr)
                            self._wait_id = GLib.timeout_add_seconds(3, retry)
                    return False
                self._wait_id = GLib.timeout_add_seconds(3, retry)
            return
        target, gsr_ok = self.target()
        if not gsr_ok:
            self.recorder.stop()
            self.state = "unsupported"
            self._render_status()
            return
        audio, self.audio_names = None, []
        if c["audio_src"] == "desktop":
            audio = "default_output"
        elif c["audio_src"] == "game":
            # seulement les flux PipeWire des processus du jeu (pas Firefox, Discord…)
            self.audio_names = rewind.find_game_audio(self.ov._game_pids())
            audio = rewind.audio_source(self.audio_names) or None
            if not self.audio_names:
                self._watch_game_audio()
        w = self.ov.tracker.window if cyber and self.ov.tracker is not None else None
        self._rec_size = (w.width, w.height) if w is not None else None
        self.recorder.start(target, c["buffer_min"] * 60, c["fps"], audio, c["bitrate"],
                            portal_restore=not cyber)

    RESIZE_SETTLE_SEC = 3

    def on_game_window(self, win):
        """CyberRealm : le flux du portail garde la taille de la fenêtre au démarrage. Un jeu qui
        passe de sa petite fenêtre de lancement au plein écran serait filmé en réduit avec des bandes :
        quand la taille change (puis reste stable RESIZE_SETTLE_SEC), l'enregistreur est relancé."""
        self.sync_inputs()
        if win is None or not self.in_cyberrealm() or not self.recorder.running():
            return
        size = (win.width, win.height)
        if getattr(self, "_rec_size", None) in (None, size):
            return
        if getattr(self, "_resize_id", 0):
            GLib.source_remove(self._resize_id)

        def settle():
            self._resize_id = 0
            cur = self.ov.tracker.window if self.ov.tracker is not None else None
            if cur is not None and (cur.width, cur.height) != self._rec_size and self.recorder.running():
                self.start_recorder()
            return False
        self._resize_id = GLib.timeout_add_seconds(self.RESIZE_SETTLE_SEC, settle)

    AUDIO_WAIT_SEC = 180

    def _watch_game_audio(self):
        """Le jeu n'a pas encore de flux audio (il en ouvre souvent un après quelques secondes) : on le
        cherche toutes les 5 s, et l'enregistreur est relancé avec lui dès qu'il apparaît. Passé
        AUDIO_WAIT_SEC, on n'interrompt plus le tampon (déjà rempli) : la vidéo reste sans son."""
        if getattr(self, "_audio_watch", 0):
            return
        until = time.monotonic() + self.AUDIO_WAIT_SEC

        def check():
            if (self.ov.win is None or self.cfg["audio_src"] != "game" or not self.recorder.running()
                    or time.monotonic() > until):
                self._audio_watch = 0
                return False
            if rewind.find_game_audio(self.ov._game_pids()):
                self._audio_watch = 0
                self.start_recorder()
                return False
            return True
        self._audio_watch = GLib.timeout_add_seconds(5, check)

    def stop(self):
        self.flush_memo()
        self.recorder.stop()
        self.sync_inputs()

    # -- commandes incrustées dans les vidéos
    def sync_inputs(self):
        """Lit les commandes seulement tant que le tampon tourne avec l'option, et ne retient rien
        quand elles ne vont pas au jeu (overlay ouvert, jeu réduit, recouvert ou introuvable)."""
        want = self.cfg["enabled"] and self.cfg["show_inputs"] and self.recorder.running()
        if not want:
            if self.input_reader is not None:
                self.input_reader.stop()
                self.input_reader = None
            return
        if self.input_reader is None:
            self.input_reader = inputs.Reader(config.LIMITS["buffer_min"][1] * 60 + 60)
        ov = self.ov
        self.input_reader.pause(self.interactive or ov.minimized or ov.covered or ov.game_missing())

    def _inputs_overlay(self):
        """Retouche à appliquer à la vidéo qu'on enregistre maintenant, ou None."""
        if self.input_reader is None:
            return None
        end = time.monotonic()
        events = self.input_reader.history.snapshot()
        bitrate = self.cfg["bitrate"]
        work = rewind.user_dir("videos") / "Ludodex" / ".rewind"
        return lambda path: inputs.burn(path, events, end, bitrate, work)

    # -- pense-bête de la session
    def load_memo(self):
        """Pense-bête de la session en cours (overlay relancé en pleine session), sauf saisie en attente."""
        if self._memo_dirty:
            self.flush_memo()
            return
        sid = getattr(self.ov, "session_id", None)
        text = data.get_memo(self.ov.con, sid) if sid is not None else ""
        if text != self.memo_entry.get_text():
            self._memo_loading = True
            self.memo_entry.set_text(text)
            self._memo_loading = False

    def _on_memo_changed(self, _entry):
        if self._memo_loading:
            return
        self._memo_dirty = True
        if self._memo_save_id:
            GLib.source_remove(self._memo_save_id)
        self._memo_save_id = GLib.timeout_add(700, lambda: self.flush_memo() and False)

    def flush_memo(self):
        if self._memo_save_id:
            GLib.source_remove(self._memo_save_id)
        self._memo_save_id = 0
        sid = getattr(self.ov, "session_id", None)
        if not self._memo_dirty or sid is None:        # session pas encore connue : enregistré dès qu'elle l'est
            return False
        try:
            data.set_memo(self.ov.con, sid, self.memo_entry.get_text())
            self._memo_dirty = False
        except Exception as e:
            print("overlay: memo:", e, file=sys.stderr)
        return False

    # -- captures
    def _dest(self, kind, ext, label=""):
        base = rewind.user_dir("pictures" if kind == "screenshot" else "videos")
        return rewind.capture_file(base, self.ov.game_name, kind, time.time(), ext, label)

    def save_replay(self, seconds=None, kind="replay", label=""):
        if not self.recorder.running():
            self.flash(tr("The replay buffer is not running"))
            return
        secs = seconds or self.cfg["save_min"] * 60
        gid = self.ov.gid
        post = self._inputs_overlay()
        if kind == "replay":
            self.flash(tr("Saving the replay…"), 30)
        self.recorder.save(secs, self._dest(kind, "mp4", label),
                           lambda p, e: GLib.idle_add(self._saved, gid, kind, label, p, e), post)

    def screenshot(self, label="", auto=False):
        """Capture d'écran. Manuelle : l'overlay se désactive le temps de la prise (image propre),
        puis revient dans son état d'avant ; automatique (succès) : la notification fait partie de
        l'image, comme un trophée."""
        gid = self.ov.gid
        dest = self._dest("screenshot", "png", label)
        target, gsr_ok = self.target()
        cyber = self.in_cyberrealm()
        if not gsr_ok and self.ov.covered:
            # sortie virtuelle : elle montre la fenêtre au premier plan, qui n'est pas le jeu
            self.flash(tr("The game is not in the foreground: no screenshot"))
            return

        def shoot():
            if cyber and not self._prepare_portal():
                self._end_capture()
                self.flash(tr("Game window not found: no screenshot"))
                return False
            self.recorder.screenshot(target, dest,
                                     lambda p, e: GLib.idle_add(self._saved, gid, "screenshot", label, p, e),
                                     gsr_ok, portal_restore=not cyber)
            return False
        if auto:
            shoot()
            return
        if self.ov.interactive:
            self._reopen = True
            self.ov.set_interactive(False)
        self.ov.hide_for_capture(True)
        GLib.timeout_add(350, shoot)

    def _end_capture(self):
        """Capture finie (ou abandonnée) : l'overlay revient, rouvert s'il l'était."""
        self.ov.hide_for_capture(False)
        if self._reopen:
            self._reopen = False
            self.ov.set_interactive(True)

    def _saved(self, gid, kind, label, path, err):
        if kind == "screenshot":
            self._end_capture()
        if path is None:
            self.flash(tr("Capture failed: {error}", error=err or "?"), 8)
            return False
        cap = {"kind": kind, "path": str(path), "created": int(time.time()), "label": label}
        try:
            data.add_capture(self.ov.con, gid, kind, path, cap["created"], label)
        except Exception as e:      # base verrouillée : le fichier est là quand même
            print("overlay:", e)
        if gid == self.ov.gid:
            self.session_caps.append(cap)
            self._fill(self.gallery, self.session_caps)
        self.flash({"screenshot": tr("Screenshot saved"), "clip": tr("Clip saved: {label}", label=label),
                    "replay": tr("Replay saved")}.get(kind, ""))
        if err:         # vidéo enregistrée, mais sans les commandes
            self.flash(tr("Video saved without the inputs: {error}", error=err), 8)
        self.on_mode()
        return False

    def on_achievements(self, achs):
        """Nouveaux succès : capture automatique selon le réglage (une seule pour un lot)."""
        mode = self.cfg["on_achievement"]
        if not achs or mode == "none" or not self.cfg["enabled"]:
            return
        label = ", ".join(a["title"] for a in achs)[:200]
        if mode == "clip" and self.recorder.running():
            # l'instant du succès est déjà quelques secondes en arrière : on garde un peu de suite
            GLib.timeout_add(3000, lambda: self.save_replay(self.cfg["clip_sec"], "clip", label) and False)
        else:
            GLib.timeout_add(TOAST_ANIM_MS + 400, lambda: self.screenshot(label, auto=True) and False)

    # -- galerie et récap
    def _thumb(self, cap):
        path = cap["path"]
        tip = cap.get("label") or datetime.datetime.fromtimestamp(cap["created"]).strftime("%H:%M:%S")
        btn = Gtk.Button(css_classes=["ld-thumb-btn"], tooltip_text=tip)
        tex = scaled_texture(path, self.THUMB_W, self.THUMB_H) \
            if cap["kind"] == "screenshot" and os.path.exists(path) else None
        if tex is not None:
            pic = Gtk.Picture(paintable=tex, content_fit=Gtk.ContentFit.COVER, can_shrink=True)
            pic.set_size_request(self.THUMB_W, self.THUMB_H)
            pic.add_css_class("ld-thumb")
            btn.set_child(pic)
            btn.connect("clicked", lambda _b: self._show_preview(path))
        else:
            lab = Gtk.Label(label="🎬" if cap["kind"] != "screenshot" else "🖼", css_classes=["ld-thumb"])
            lab.set_size_request(self.THUMB_W, self.THUMB_H)
            btn.set_child(lab)
            btn.connect("clicked", lambda _b: self._open_file(path))
        return btn

    def _fill(self, flow, caps):
        while (child := flow.get_first_child()) is not None:
            flow.remove(child)
        for cap in caps[-self.THUMBS:]:
            flow.append(self._thumb(cap))

    def _show_preview(self, path):
        tex = scaled_texture(path, self.PREVIEW_W, self.PREVIEW_H)
        if tex is None:
            return
        self.preview.set_paintable(tex)
        self.preview.set_visible(True)
        self.queue_resize()

    def _open_file(self, path):
        """Ouvre une vidéo dans le lecteur par défaut ; l'overlay se ferme pour la laisser voir."""
        self.ov.set_interactive(False)
        try:
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path, None), None)
        except GLib.Error as e:
            self.flash(str(e.message), 8)

    def _open_folder(self, kind):
        folder = rewind.user_dir(kind) / "Ludodex" / rewind.safe_name(self.ov.game_name)
        folder.mkdir(parents=True, exist_ok=True)
        self._open_file(str(folder))

    def on_game(self):
        """Nouveau jeu : galerie de la session en cours (overlay relancé), récap de la précédente."""
        con, gid = self.ov.con, self.ov.gid
        now = time.time()
        try:
            self.session_caps = data.captures_between(con, gid, int(self.ov.session_started), int(now) + 1)
            self.recap = (data.recap(con, gid, self.ov.session_started, self.cfg["recap_hours"])
                          if self.cfg["recap"] and self.cfg["enabled"] else None)
        except Exception as e:
            print("overlay:", e)
            self.session_caps, self.recap = [], None
        self._fill(self.gallery, self.session_caps)
        self._memo_dirty = False            # autre jeu : la saisie en cours appartenait à l'ancienne session
        self.load_memo()
        self._show_recap()
        self.on_mode()

    def _unlock_row(self, u):
        """Ligne du récap : miniature de la capture du succès (clic : aperçu / lecture), titre, heure."""
        row = Gtk.Box(spacing=10)
        cap = u.get("capture")
        if cap is not None:
            thumb = self._thumb(cap)
        else:
            thumb = Gtk.Label(label=data.TROPHY, css_classes=["ld-thumb"])
            thumb.set_size_request(self.THUMB_W, self.THUMB_H)
        thumb.set_valign(Gtk.Align.CENTER)
        row.append(thumb)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
        text.append(Gtk.Label(label=u["title"], xalign=0, wrap=True, max_width_chars=36, css_classes=["ld-list-title"]))
        text.append(Gtk.Label(label=datetime.datetime.fromtimestamp(u["at"]).strftime("%H:%M"), xalign=0,
                              css_classes=["ld-ach-desc"]))
        row.append(text)
        return row

    def _note_row(self, n):
        """Ligne du récap : note modifiée (titre, première ligne) ; clic : ouvre le widget Notes sur elle."""
        btn = Gtk.Button(has_frame=False, halign=Gtk.Align.FILL)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(Gtk.Label(label="📝 " + n["label"], xalign=0, css_classes=["ld-list-title"]))
        if n["excerpt"]:
            box.append(Gtk.Label(label=n["excerpt"], xalign=0, wrap=True, max_width_chars=44,
                                 css_classes=["ld-ach-desc"]))
        btn.set_child(box)
        btn.connect("clicked", lambda _b: self.ov.show_note(n["id"]))
        btn.set_sensitive(self.ov.notes_enabled())
        return btn

    def _show_recap(self):
        if self.recap:
            s = self.recap["session"]
            when = datetime.datetime.fromtimestamp(s["started"]).strftime("%d/%m/%Y %H:%M")
            mins = s["minutes"] or max(0, (s["ended"] - s["started"]) // 60)
            title = tr("{when} · {time} played", when=when, time=config.duration_text(mins * 60, False))
            self.recap_title.set_label(f"{title} · {ago_text(time.time() - s['ended'])}")
            linked, others = data.link_unlocks(self.recap["unlocks"], self.recap["captures"])
            notes = self.recap.get("notes") or []
            stats = [f"⏱ {config.duration_text(mins * 60, False)}"]
            for icon, n in ((data.TROPHY, len(linked)), ("📸", len(self.recap["captures"])), ("📝", len(notes))):
                if n:
                    stats.append(f"{icon} {n}")
            self.recap_stats.set_label(" · ".join(stats))
            memo = self.recap.get("memo")
            self.recap_memo.set_visible(bool(memo))
            if memo:
                text = tr("Where you left off: {memo}", memo=memo["text"])
                if memo["started"] != s["started"]:
                    text += " (" + datetime.datetime.fromtimestamp(memo["started"]).strftime("%d/%m") + ")"
                self.recap_memo.set_label(text)
            prog = self.recap.get("progress")
            self.recap_progress.set_visible(bool(prog))
            if prog:
                pct = lambda k: round(100 * prog[k] / prog["total"]) if prog["total"] else 0
                self.recap_progress_label.set_label(tr(
                    "Achievements: {before} → {after} / {total} ({pct_before} % → {pct_after} %)",
                    before=prog["before"], after=prog["after"], total=prog["total"],
                    pct_before=pct("before"), pct_after=pct("after")))
                self.recap_bar.set_value(prog["after"] / prog["total"] if prog["total"] else 0)
            while (child := self.recap_unlocks.get_first_child()) is not None:
                self.recap_unlocks.remove(child)
            for u in linked:
                self.recap_unlocks.append(self._unlock_row(u))
            self.recap_unlocks.set_visible(bool(linked))
            while (child := self.recap_notes.get_first_child()) is not None:
                self.recap_notes.remove(child)
            for n in notes:
                self.recap_notes.append(self._note_row(n))
            self.recap_notes_title.set_visible(bool(notes))
            self.recap_notes.set_visible(bool(notes))
            self._fill(self.recap_gallery, others)
            self.recap_others.set_visible(bool(others) and bool(linked or notes))
            self.recap_gallery.set_visible(bool(others))
            self.recap_until = time.monotonic() + self.RECAP_HINT_SEC
            self.flash(tr("📼 Recap of your last session available — open the overlay"), self.RECAP_HINT_SEC)

    def _hide_recap(self):
        self.recap = None
        self.on_mode()


class SpeedrunCard(Card):
    """Chronomètre à splits : le run de la catégorie choisie, les écarts au record personnel (PB) et,
    avec un mod, l'auto-splitter. Les splits se définissent dans la page Speedrun de Ludodex."""
    KEY, TITLE = "speedrun", "Speedrun"
    TICK_MS = 40            # affichage des centièmes et lecture du log du mod

    def __init__(self, ov):
        self.run = self.splitter = None
        self.practice = self.pr_splitter = None     # mode entraînement : un seul split, en boucle
        self._auto_sig = self._rows_sig = None
        self._timeout = 0
        self.video, self._video_stop_id, self._video_note = None, 0, ""
        self._closing = False       # l'overlay s'arrête : la vidéo se finalise sans attendre la boucle GTK
        super().__init__(ov)
        self._build_body()
        self.add_css_class("ld-run")

    def extra_classes(self):
        return ["ld-run"]

    def build_settings(self):
        self._setting_row(tr("Timer size"), self._spin("size", 8, 120, 2))
        self._setting_row(tr("Width"), self._spin("width", 200, 1200, 20))
        self._setting_row(tr("Splits shown"), self._spin("rows", 3, 30, after=self.render))
        self._setting_row(tr("Show statistics"), self._switch("show_stats", after=self.render))
        self._pop_box.append(Gtk.Label(label=tr("Record runs on video"), xalign=0))
        self._chips("video", [("off", tr("Never")), ("pb", tr("Records")), ("finished", tr("Finished")),
                              ("all", tr("All"))])

    def apply(self):
        super().apply()
        if hasattr(self, "rows"):
            self.rows.set_size_request(self.cfg["width"], -1)
            self.render()

    def _build_body(self):
        self.title = Gtk.Label(xalign=0, css_classes=["ld-run-title"], ellipsize=3, max_width_chars=30)
        self.body.append(self.title)
        self.cat_slot = Gtk.Box()
        self.body.append(self.cat_slot)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=4)
        self.rows.set_size_request(self.cfg["width"], -1)
        self.body.append(self.rows)
        self.time = Gtk.Label(xalign=1, css_classes=["ld-run-time"])
        self.body.append(self.time)
        self.summary = Gtk.Label(xalign=0, wrap=True, max_width_chars=34, css_classes=["ld-ach-desc"])
        self.body.append(self.summary)
        self.video_label = Gtk.Label(xalign=0, wrap=True, max_width_chars=34, css_classes=["ld-status"])
        self.body.append(self.video_label)
        self.controls = Gtk.Box(spacing=4, margin_top=6, homogeneous=True)
        self.split_btn = Gtk.Button()
        self.split_btn.connect("clicked", lambda _b: self.act("split"))
        self.pause_btn = Gtk.Button(icon_name="media-playback-pause-symbolic", tooltip_text=tr("Pause"))
        self.pause_btn.connect("clicked", lambda _b: self.act("pause"))
        self.undo_btn = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text=tr("Undo the last split"))
        self.undo_btn.connect("clicked", lambda _b: self.act("undo"))
        self.skip_btn = Gtk.Button(icon_name="media-skip-forward-symbolic", tooltip_text=tr("Skip this split"))
        self.skip_btn.connect("clicked", lambda _b: self.act("skip"))
        self.reset_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=tr("Reset"))
        self.reset_btn.connect("clicked", lambda _b: self.act("reset"))
        self.cmp_btn = Gtk.Button(icon_name="view-sort-descending-symbolic")
        self.cmp_btn.connect("clicked", lambda _b: self.act("compare"))
        self.practice_btn = Gtk.Button(icon_name="media-playlist-repeat-symbolic",
                                       tooltip_text=tr("Practice mode: train one split in a loop"))
        self.practice_btn.connect("clicked", lambda _b: self.act("practice"))
        for b in (self.split_btn, self.pause_btn, self.undo_btn, self.skip_btn, self.reset_btn, self.cmp_btn,
                  self.practice_btn):
            self.controls.append(b)
        self.body.append(self.controls)
        self.hint = Gtk.Label(label=tr("No splits for this game yet: define them in Ludodex → Speedrun."),
                              wrap=True, xalign=0, max_width_chars=34, css_classes=["ld-ach-desc"])
        self.body.append(self.hint)

    # -- run
    def active(self):
        return self.run is not None and self.run.timer.state != "idle"

    def sync(self):
        """Suit la base : catégorie choisie, splits et auto-splitter modifiés dans l'application.
        Pendant un run, rien ne bouge."""
        if self.ov.con is None or self.ov.gid is None or self.active():
            return
        con = self.ov.con
        cat = None
        if self.cfg["enabled"] and module_enabled(con, config.WIDGET_MODULES[self.KEY]):
            cat = speedrun.current_category(con, self.ov.gid)
        had = self.run is not None
        if cat is None:
            self.run = self.splitter = self.practice = self.pr_splitter = None
        else:
            if self.run is None or self.run.cid != cat["id"]:
                self.run, self._auto_sig = speedrun.Run(con, cat["id"], listener=self._on_run_event), None
                self.practice = self.pr_splitter = None
            elif self.practice is None:
                self.run.reload()
            sig = (cat["id"], *(cat[k] for k in speedrun.AUTO_FIELDS))
            if sig != self._auto_sig:       # sinon on garde la position de lecture du log
                self._auto_sig, self.splitter = sig, speedrun.AutoSplitter(self.run)
            if not self._timeout:
                self._timeout = GLib.timeout_add(self.TICK_MS, self._frame)
        self.render()
        if had != (self.run is not None):
            self.ov.refresh()

    def _frame(self):
        if self.run is None:
            self._timeout = 0
            return False
        try:
            if self.practice is not None:
                if self.pr_splitter is not None and self.pr_splitter.poll():
                    self.render()
            elif self.splitter is not None and self.splitter.poll():
                self.render()
        except Exception as e:      # base momentanément verrouillée…
            print("overlay:", e)
        timer = self.practice.timer if self.practice is not None else self.run.timer
        if self.get_visible() and timer.state == "running":
            self._render_time()
        if self.video is not None and (error := self.video.failed()) is not None:
            self._drop_video()
            self._video_note = tr("Recording failed: {error}", error=error)
            self.render()
        return True

    def act(self, what):
        """« split » (démarre si prêt), « pause », « undo », « skip » ou « reset »."""
        if self.run is None:
            return
        try:
            if what == "practice":
                changed = self._toggle_practice()
            elif self.practice is not None:
                changed = self._act_practice(what)
            else:
                changed = getattr(self.run, "cycle_comparison" if what == "compare" else what)()
        except Exception as e:
            print("overlay:", e)
            return
        if changed:
            self._rows_sig = None
            self.render()

    # -- mode entraînement
    def _toggle_practice(self):
        """Entre dans le mode entraînement (jamais pendant un run) ou en sort."""
        if self.practice is not None:
            self.practice = self.pr_splitter = None
            return True
        if self.active() or not self.run.segments:
            return False
        index = 0
        self.practice = speedrun.Practice(self.ov.con, self.run.cid, index)
        self.pr_splitter = speedrun.PracticeSplitter(self.practice)
        return True

    def _act_practice(self, what):
        p = self.practice
        if what == "split":
            if p.timer.state == "idle":
                return p.start()
            return p.finish() is not None
        if what == "reset":
            p.abort()
            return True
        if what == "pause":
            return p.timer.toggle_pause()
        if what in ("undo", "skip"):             # « split précédent » / « split suivant »
            p.select(p.index + (1 if what == "skip" else -1))
            return True
        return False

    def stop(self):
        """Fin de l'overlay ou changement de jeu : un run en cours compte comme tentative."""
        self._closing = True
        try:
            if self.active():
                try:
                    self.run.reset()
                except Exception as e:
                    print("overlay:", e)
            self._end_video()
        finally:
            self._closing = False
        self.run = self.splitter = self.practice = self.pr_splitter = None
        self._rows_sig = None

    # -- vidéo du run
    def _on_run_event(self, event, **info):
        if event == "start":
            self._start_video()
            return
        if self.video is None:
            return
        if event == "finish":
            self.video.result.update(info)
            self._cancel_video_stop()
            self._video_stop_id = GLib.timeout_add_seconds(runvideo.TAIL_SEC, self._video_tail_done)
        elif event == "unfinish":           # l'arrivée est annulée : on continue de filmer
            self._cancel_video_stop()
            self.video.result.update(run_id=None, total=0, pb=False)
        elif event == "abandon":
            self.video.result.update(info)
            self._end_video()
        elif event == "close":
            self._end_video()

    def _start_video(self):
        self._end_video()                   # la queue du run précédent s'arrête là
        self._video_note = ""
        if self.cfg["video"] == "off":
            return
        rw = self.ov.rewind
        if not rw.recorder.available():
            self._video_note = tr("Recording unavailable: install gpu-screen-recorder")
            return
        target, gsr_ok = rw.target()
        cyber = rw.in_cyberrealm()
        if not gsr_ok or self.ov.game_missing() or (cyber and not rw._prepare_portal()):
            self._video_note = tr("Recording unavailable: the game screen can't be captured")
            return
        c = rw.cfg                          # image et son : les réglages du widget Rewind
        audio = None
        if c["audio_src"] == "desktop":
            audio = "default_output"
        elif c["audio_src"] == "game":
            audio = rewind.audio_source(rewind.find_game_audio(self.ov._game_pids())) or None
        try:
            self.video = runvideo.RunRecording(
                rewind.user_dir("videos") / "Ludodex" / ".rewind",
                lambda dest: runvideo.record_argv(target, c["fps"], audio, c["bitrate"], dest, not cyber))
        except OSError as e:
            self._video_note = tr("Recording failed: {error}", error=str(e))
            return
        # le jeu et la catégorie au départ : ils peuvent avoir changé quand la vidéo se termine
        self.video.names = (self.ov.game_name, self.run.category["name"])

    def _cancel_video_stop(self):
        if self._video_stop_id:
            GLib.source_remove(self._video_stop_id)
        self._video_stop_id = 0

    def _video_tail_done(self):
        self._video_stop_id = 0
        self._end_video()
        self.render()
        return False

    def _drop_video(self):
        self._cancel_video_stop()
        video, self.video = self.video, None
        if video is not None:
            video.stop()

    def _end_video(self):
        """Arrête l'enregistrement en cours et garde la vidéo si le réglage le demande."""
        self._cancel_video_stop()
        video, self.video = self.video, None
        if video is None:
            return
        r = video.result
        dest = None
        if runvideo.keep(self.cfg["video"], r["total"] > 0, r["pb"]):
            game, cat = video.names
            dest = runvideo.video_file(rewind.user_dir("videos"), game, cat, video.started, r["total"])
        if self._closing:
            self._video_saved(r["run_id"], video.stop(dest))
            return

        def work():
            path = video.stop(dest)
            GLib.idle_add(self._video_saved, r["run_id"], path)
        # pas un démon : quitter juste après attend que le fichier soit rangé
        threading.Thread(target=work).start()

    def _video_saved(self, run_id, path):
        if path is None:
            return False
        try:
            if run_id is not None:
                speedrun.set_run_video(self.ov.con, run_id, path)
        except Exception as e:          # base verrouillée : le fichier est là quand même
            print("overlay:", e)
        self._video_note = tr("Run video saved")
        self.render()
        return False

    def wants_display(self):
        return self.cfg["pinned"] and self.run is not None

    def on_mode(self):
        if hasattr(self, "controls"):
            if self.interactive and self.video is None:
                self._video_note = ""
            self.render()

    # -- affichage
    def _pick_category(self, cid):
        speedrun.set_current(self.ov.con, self.ov.gid, cid)
        self.sync()

    def _render_categories(self):
        cats = speedrun.categories(self.ov.con, self.ov.gid) if self.interactive and self.run else []
        show = len(cats) > 1 and not self.active()
        sig = (show, self.run.cid if self.run else None, tuple((c["id"], c["name"]) for c in cats))
        if sig == getattr(self, "_cat_sig", None):
            return
        self._cat_sig = sig
        while (child := self.cat_slot.get_first_child()) is not None:
            self.cat_slot.remove(child)
        if show:
            row = chips([(c["id"], c["name"]) for c in cats], self.run.cid, self._pick_category)
            row.set_hexpand(True)
            self.cat_slot.append(row)

    def _render_rows(self):
        run = self.run
        n, at, shown = len(run.segments), run.timer.index, self.cfg["rows"]
        indices = list(range(n))
        if n > shown:
            # fenêtre autour du split en cours ; le dernier (l'arrivée) reste toujours visible
            first = min(max(at - (shown - 1) // 2, 0), n - shown)
            indices = list(range(first, first + shown - 1)) + [n - 1]
        sig = (run.cid, run.timer.state, tuple(run.timer.times), run.comparison,
               tuple((run.segments[i]["name"], run.segments[i]["group"], run.compare.get(run.segments[i]["id"]))
                     for i in indices))
        if sig == self._rows_sig:
            return
        self._rows_sig = sig
        while (child := self.rows.get_first_child()) is not None:
            self.rows.remove(child)
        heads = {g["first"]: g for g in run.stats["groups"]}
        for i in indices:
            seg = run.segments[i]
            if i in heads:
                self.rows.append(self._group_row(run, heads[i]))
            current = run.timer.state == "running" and i == at
            row = Gtk.Box(spacing=10, css_classes=["ld-run-row"] + (["current"] if current else []))
            row.append(Gtk.Label(label=seg["name"], xalign=0, hexpand=True, ellipsize=3, max_width_chars=20))
            delta = run.delta(i)
            gold = run.is_gold(i)
            if delta is not None or gold:
                css = "ld-gold" if gold else "ld-ahead" if delta < 0 else "ld-behind"
                text = "★" if delta is None else speedrun.format_delta(delta)
                row.append(Gtk.Label(label=text, css_classes=[css]))
            if i < at:
                shown_time = run.timer.times[i]
            else:
                shown_time = run.compare.get(seg["id"])
            row.append(Gtk.Label(label=speedrun.format_time(shown_time, 1), xalign=1, width_chars=8))
            self.rows.append(row)

    def _group_row(self, run, group):
        """Ligne d'en-tête d'un groupe de splits (« Acte 1 »), avec l'écart à la comparaison une fois le groupe fini."""
        row = Gtk.Box(spacing=10, css_classes=["ld-run-group"])
        row.append(Gtk.Label(label=group["name"], xalign=0, hexpand=True, ellipsize=3, max_width_chars=20,
                             css_classes=["ld-ach-desc"]))
        delta = run.group_delta(group)
        if delta is not None:
            row.append(Gtk.Label(label=speedrun.format_delta(delta),
                                 css_classes=["ld-ahead" if delta < 0 else "ld-behind"]))
        return row

    def _render_time(self):
        if self.practice is not None:
            timer = self.practice.timer
            self.time.set_css_classes(["ld-run-time", "paused"] if timer.paused else ["ld-run-time"])
            self.time.set_markup(f'<span size="{self.cfg["size"] * 1024}">'
                                 f'{speedrun.format_time(timer.elapsed())}</span>')
            return
        timer = self.run.timer
        ms = timer.elapsed()
        css = ["ld-run-time"]
        if timer.paused:
            css.append("paused")
        elif timer.state != "idle" and self.run.segments:
            # en avance ou en retard sur la comparaison choisie au split visé (ou atteint, à l'arrivée)
            i = min(timer.index, len(self.run.segments) - 1)
            ref = self.run.compare.get(self.run.segments[i]["id"])
            if ref is not None:
                css.append("ld-behind" if ms > ref else "ld-ahead")
        self.time.set_css_classes(css)
        text = f'<span size="{self.cfg["size"] * 1024}">{speedrun.format_time(ms)}</span>'
        if timer.state != "idle" and timer.mode != "real":
            real = timer.real_elapsed()           # le temps réel à côté du temps sans chargements / de jeu
            if abs(real - ms) >= 100:
                text += (f'\n<span size="{int(self.cfg["size"] * 1024 * 0.45)}" alpha="65%">'
                         f'{GLib.markup_escape_text(tr("Real time"))} {speedrun.format_time(real, 1)}</span>')
        self.time.set_markup(text)

    def _render_practice(self):
        """Mode entraînement : le split travaillé, son chrono et les meilleurs temps d'entraînement."""
        p = self.practice
        seg = p.segment
        self.title.set_label(f"{tr('Practice')} · {seg['name']} ({p.index + 1}/{len(p.segments)})")
        self.rows.set_visible(False)
        st = p.stats()
        parts = []
        if p.last is not None:
            parts.append(f"{tr('Last')} {speedrun.format_time(p.last)}")
        if st:
            parts += [f"{tr('Best')} {speedrun.format_time(st['best'])}",
                      f"{tr('Average')} {speedrun.format_time(st['average'])}",
                      tr("{n} attempts", n=st["attempts"])]
        self.summary.set_label(" · ".join(parts) or tr("The timer starts when the previous split is reached."))
        self.split_btn.set_label(tr("Start") if p.timer.state == "idle" else tr("Done"))
        self.split_btn.set_sensitive(not p.timer.user_paused)
        self.pause_btn.set_sensitive(p.timer.state == "running")
        self.undo_btn.set_icon_name("go-previous-symbolic")
        self.undo_btn.set_tooltip_text(tr("Previous split"))
        self.undo_btn.set_sensitive(p.index > 0)
        self.skip_btn.set_icon_name("go-next-symbolic")
        self.skip_btn.set_tooltip_text(tr("Next split"))
        self.skip_btn.set_sensitive(p.index < len(p.segments) - 1)
        self.reset_btn.set_sensitive(p.timer.state != "idle")
        self.cmp_btn.set_sensitive(False)
        self.practice_btn.set_tooltip_text(tr("Leave the practice mode"))
        self.practice_btn.add_css_class("suggested-action")

    def render(self):
        if not hasattr(self, "hint"):
            return
        run = self.run
        ready = run is not None and bool(run.segments)
        self.hint.set_visible(self.interactive and not ready)
        for w in (self.title, self.rows, self.time):
            w.set_visible(run is not None)
        self.summary.set_visible(ready and (self.cfg["show_stats"] or self.practice is not None))
        self.controls.set_visible(ready and self.interactive)
        recording = self.video is not None
        self.video_label.set_visible(recording or bool(self._video_note))
        self.video_label.set_label("● REC" if recording else self._video_note)
        self.video_label.set_css_classes(["ld-rec"] if recording else ["ld-status"])
        self._render_categories()
        if run is None:
            return
        if self.practice is not None:
            self._render_practice()
            self._render_time()
            self.queue_resize()
            return
        self.rows.set_visible(True)
        for b, icon, tip in ((self.undo_btn, "edit-undo-symbolic", tr("Undo the last split")),
                             (self.skip_btn, "media-skip-forward-symbolic", tr("Skip this split"))):
            b.set_icon_name(icon)
            b.set_tooltip_text(tip)
        self.practice_btn.set_tooltip_text(tr("Practice mode: train one split in a loop"))
        self.practice_btn.remove_css_class("suggested-action")
        self.practice_btn.set_sensitive(not self.active())
        self.cmp_btn.set_tooltip_text(tr("Compared to: {what} (click for the next comparison)",
                                         what=speedrun.comparison_label(run.comparison)))
        self.cmp_btn.set_sensitive(len(run.available_comparisons()) > 1)
        st = run.stats
        self.title.set_label(f"{run.category['name']} · {tr('{n} attempts', n=st['attempts'])}")
        self._render_rows()
        self._render_time()
        parts = [f"PB {speedrun.format_time(st['pb'])}",
                 f"{tr('Sum of best')} {speedrun.format_time(st['sum_of_best'])}",
                 f"{tr('Best possible')} {speedrun.format_time(run.best_possible())}"]
        if run.comparison != "pb":
            parts.insert(0, f"{tr('vs')} {speedrun.comparison_label(run.comparison)}")
        predicted = run.predicted() if run.timer.state == "running" else None
        if predicted is not None:
            parts.append(f"{tr('Predicted')} {speedrun.format_time(predicted)}")
        if st["comparisons"].get("wr") and run.comparison != "wr":
            parts.append(f"WR {speedrun.format_time(run.category['wr_ms'])}")
        self.summary.set_label(" · ".join(parts))
        state, paused = run.timer.state, run.timer.user_paused
        self.split_btn.set_label(tr("Start") if state == "idle" else tr("Split"))
        self.split_btn.set_sensitive(state != "finished" and not paused)
        self.pause_btn.set_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
        self.pause_btn.set_sensitive(state == "running")
        self.undo_btn.set_sensitive(bool(run.timer.times))
        self.skip_btn.set_sensitive(state == "running" and run.timer.index < len(run.segments) - 1)
        self.reset_btn.set_sensitive(state != "idle")
        self.queue_resize()


CARDS = (ClockCard, AchievementsCard, TrackedCard, NotesCard, RewindCard, SpeedrunCard)


# ------------------------------------------------------------------ application
def parse_args(argv):
    p = argparse.ArgumentParser(prog="ludodex-overlay", description="Ludodex in-game overlay")
    p.add_argument("--game", type=int, metavar="ID", help="game id (starts the overlay for it)")
    p.add_argument("--pid", type=int, metavar="PID",
                   help="with --game: process launched for the game (to find its window)")
    p.add_argument("--keep", action="store_true",
                   help="with --game: stay open without a running session (for testing)")
    p.add_argument("--toggle", action="store_true", help="open/close the running overlay")
    p.add_argument("--quit", action="store_true", help="stop the running overlay")
    p.add_argument("--screenshot", action="store_true", help="Rewind: take a screenshot of the game")
    p.add_argument("--save-replay", nargs="?", type=int, const=0, metavar="MIN",
                   help="Rewind: save the last MIN minutes of the replay buffer (default: the widget's setting)")
    for flag, text in (("split", "start the run or split"), ("run-pause", "pause / resume the run"),
                       ("run-reset", "reset the run"), ("run-undo", "undo the last split"),
                       ("run-skip", "skip the current split"), ("run-compare", "cycle the comparison"),
                       ("run-practice", "enter / leave the practice mode")):
        p.add_argument(f"--{flag}", action="store_true", help=f"Speedrun: {text}")
    return p.parse_args(argv)


class Overlay(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.win = None
        self.con = None
        self.gid = None
        self.interactive = False
        self.keep = False
        self.minimized = False
        self.covered = False
        self.root_pid, self.tracker, self._pids_at, self._pids = None, None, 0.0, set()
        self.cfg = config.load()
        self._save_id = 0
        self.session_started, self.game_name = time.time(), ""
        self._items, self._items_at = None, 0.0     # succès du jeu, relus au plus une fois par seconde
        self.widgets_off = set()                    # widgets dont le module est désactivé
        self.icons_gen = 0                          # augmente quand une icône vient d'arriver en cache
        self._capture_hidden = False
        self._hint_id, self._hint_seen_game = 0, False

    # -- ligne de commande (la 2e instance transmet ses arguments à la première)
    def do_command_line(self, cl):
        try:
            ns = parse_args(cl.get_arguments()[1:])
        except SystemExit as e:
            return int(e.code or 0)
        if ns.quit:
            if self.win:
                self.shutdown()
            return 0
        if ns.game is not None and ns.game != self.gid:
            self.keep = ns.keep
            self.start_game(ns.game, ns.pid)
        if ns.toggle and self.win:
            self.set_interactive(not self.interactive)
        if ns.screenshot and self.win:
            self.rewind.screenshot()
        if ns.save_replay is not None and self.win:
            self.rewind.save_replay(ns.save_replay * 60 or None)
        for flag, what in (("split", "split"), ("run_pause", "pause"), ("run_reset", "reset"),
                           ("run_undo", "undo"), ("run_skip", "skip"), ("run_compare", "compare"),
                           ("run_practice", "practice")):
            if getattr(ns, flag) and self.win:
                self.speedrun.act(what)
        if self.win is None:
            self.quit()   # ni jeu ni fenêtre : rien à faire (ex. --toggle sans overlay lancé)
        return 0

    # -- démarrage / arrêt
    def start_game(self, gid, pid=None):
        if self.con is None:
            self.con = db()
        g = data.game(self.con, gid)
        if g is None:
            return
        self.gid, self.root_pid, self.game_name = gid, pid, g["name"]
        self.motifs, self._pids_at = data.motifs(self.con, gid), 0.0
        if hasattr(self, "rewind"):
            self.rewind.flush_memo()        # pense-bête de l'ancienne session, avant d'en changer
        if hasattr(self, "speedrun"):
            self.speedrun.stop()            # le run de l'ancien jeu s'arrête là
        self.session_id, self.session_started = None, time.time()
        self._wait_until = time.monotonic() + SESSION_WAIT_SEC
        self.known = data.unlocked(self.con, gid)   # base : on n'annonce que les NOUVEAUX succès
        self._items = None
        self._sync_widgets_off()
        if self.win is None:
            self._build_window()
            self.hold()
            GLib.timeout_add(1000, self._tick)
            GLib.timeout_add_seconds(POLL_SEC, self._poll)
            self.shortcut = GlobalShortcut(self._bindings())
            self.shortcut.start()
        if self.tracker is None:
            self.tracker = windows.GameWindow(self._game_pids, self.game_name, self._on_game_window,
                                              get_since=lambda: self.session_started)
            self.tracker.start(self)
        else:
            self.tracker.name, self.tracker.last = self.game_name, False    # autre jeu : on renotifie
            self.tracker.window = None
            self.tracker._wid_floor, self.tracker._bound = None, None
        self._apply_presence()              # rien à l'écran tant que la fenêtre du jeu n'est pas là
        self._hint_seen_game = False
        self.show_hint()
        for c in self.cards:
            if isinstance(c, NotesCard):
                c.flush()
                c.load()
            elif isinstance(c, AchievementsCard):
                c.list.force()
            elif isinstance(c, TrackedCard):
                c.force()
        self.speedrun.sync()
        self._poll()
        self.rewind.on_game()
        if not self.rewind.recorder.running():
            # une fois la surface affichée : son écran (celui du jeu) est alors connu
            GLib.timeout_add(1500, lambda: (self.win is not None and not self.rewind.recorder.running()
                                            and self.rewind.start_recorder()) and False)
        self.refresh()

    def _bindings(self):
        """Raccourcis globaux à demander au portail, selon les réglages."""
        actions = {"toggle": lambda: self.set_interactive(not self.interactive),
                   "screenshot": lambda: self.rewind.screenshot(),
                   "save_replay": lambda: self.rewind.save_replay()}
        for what in ("split", "pause", "reset", "undo", "skip"):
            actions[what] = lambda w=what: self.speedrun.act(w)
        return [(config.portal_id(a, t), t, config.SHORTCUTS[a][2], actions[a])
                for a, t in self.cfg["shortcuts"].items() if t]

    def shutdown(self, *_):
        for c in getattr(self, "cards", []):
            if isinstance(c, NotesCard):
                c.flush()
            elif isinstance(c, (RewindCard, SpeedrunCard)):
                c.stop()
        self.save(now=True)
        if self.tracker:
            self.tracker.stop()
        self.win = None
        self.quit()

    def _sync_widgets_off(self):
        """Relit les modules désactivés ; vrai si la liste des widgets concernés a changé."""
        off = {w for w, m in config.WIDGET_MODULES.items() if not module_enabled(self.con, m)}
        changed = off != self.widgets_off
        self.widgets_off = off
        return changed

    # -- fenêtre
    def _build_window(self):
        css = Gtk.CssProvider()
        text = CSS % {"dim": self.cfg["dim"]}
        try:
            css.load_from_string(text)
        except AttributeError:
            css.load_from_data(text.encode())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win = Gtk.Window(title="Ludodex overlay")
        win.add_css_class("ludodex-overlay")
        if LS is not None and LS.is_supported():
            LS.init_for_window(win)
            LS.set_namespace(win, "ludodex-overlay")
            LS.set_layer(win, LS.Layer.OVERLAY)
            for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
                LS.set_anchor(win, edge, True)
            LS.set_exclusive_zone(win, -1)   # pas de réservation, et pas décalé par une barre
            LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
            mon = self._monitor()
            if mon is not None:
                LS.set_monitor(win, mon)
            self._ls_monitor = mon
        else:   # développement / compositeur sans layer-shell : simple fenêtre
            win.set_default_size(1280, 720)
        self.canvas = Canvas()
        self.canvas.on_drag_end = self.save
        # Rappel du raccourci : hors du canevas, ce n'est pas un widget qu'on déplace ou règle.
        keys_label = config.trigger_label(self.cfg["shortcuts"]["toggle"])
        self.hint = Gtk.Revealer(child=Gtk.Label(label=tr("Press {keys} to toggle the overlay", keys=keys_label),
                                                 css_classes=["ld-hint"]),
                                 transition_type=Gtk.RevealerTransitionType.CROSSFADE,
                                 transition_duration=TOAST_ANIM_MS, halign=Gtk.Align.CENTER,
                                 valign=Gtk.Align.END, can_target=False)
        root = Gtk.Overlay(child=self.canvas)
        root.add_overlay(self.hint)
        win.set_child(root)
        self.cards = [cls(self) for cls in CARDS]
        self.speedrun = next(c for c in self.cards if isinstance(c, SpeedrunCard))
        self.rewind = next(c for c in self.cards if isinstance(c, RewindCard))
        for c in self.cards:
            self.canvas.add(c)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        win.add_controller(keys)
        win.connect("map", lambda *_: self._apply_input())
        win.connect("close-request", lambda *_: self.shutdown() or True)
        self.win = win
        self.set_interactive(False)
        win.present()

    def _monitor(self):
        name = self.cfg["monitor"]
        if not name:
            return None
        mons = Gdk.Display.get_default().get_monitors()
        for i in range(mons.get_n_items()):
            if mons.get_item(i).get_connector() == name:
                return mons.get_item(i)
        return None

    def _on_key(self, _ctl, keyval, _code, state):
        if self.interactive and (keyval == Gdk.KEY_Escape
                                 or pressed_trigger(keyval, state) == self.cfg["shortcuts"]["toggle"]):
            self.set_interactive(False)
            return True
        return False

    # -- fenêtre du jeu : échelle et mise en veille
    def _game_pids(self):
        """PIDs du jeu : le processus lancé par Ludodex et ses descendants, plus ceux que les
        sources du jeu (dossier Steam, Heroic…) y rattachent. Relu au plus toutes les 2 s."""
        now = time.monotonic()
        if now - self._pids_at > 2.0:
            self._pids_at = now
            pids = set()
            if self.root_pid:
                pids |= windows.descendants(self.root_pid, windows.process_children())
            pids |= data.pids_of(self.motifs)
            self._pids = pids
        return self._pids

    def _on_game_window(self, win):
        """Appelé à chaque changement d'état de la fenêtre du jeu (None = introuvable)."""
        self.minimized = bool(win and win.minimized)
        self.covered = bool(win and win.covered)
        self._confine(win)
        if win is not None and not self._hint_seen_game:
            # le jeu peut mettre longtemps à s'afficher : le rappel repart quand sa fenêtre apparaît
            self._hint_seen_game = True
            self.show_hint()
        if os.environ.get("LUDODEX_OVERLAY_DEBUG"):
            print(f"overlay: fenêtre du jeu = {win}", file=sys.stderr)
        if self.interactive and self._hidden():
            self.set_interactive(False)      # jeu réduit ou fermé : plus rien à piloter
        self._apply_presence()
        if hasattr(self, "rewind"):
            self.rewind.on_game_window(win)

    def game_missing(self):
        """Fenêtres suivies, mais celle du jeu n'est pas (ou plus) là."""
        t = self.tracker
        return t is not None and t.available and t.window is None

    def _hidden(self):
        # Une couche de la fenêtre du jeu : cachée quand elle est absente, réduite, ou recouverte par une
        # autre fenêtre (sauf ouvert : on ne se cache pas sous les doigts de l'utilisateur).
        return self.game_missing() or self.minimized or (self.covered and not self.interactive)

    def _confine(self, game):
        """Fenêtre du jeu non plein écran : la surface se réduit à cette fenêtre (marges de la
        surface ancrée aux quatre bords). Position inconnue ou plein écran : toute la sortie."""
        if LS is None or not LS.is_supported() or self.win is None:
            return
        mons = Gdk.Display.get_default().get_monitors()
        geoms = []
        for i in range(mons.get_n_items()):
            g = mons.get_item(i).get_geometry()
            geoms.append((g.x, g.y, g.width, g.height))
        found = None if game is None or game.minimized else windows.confine(game, geoms)
        if found is None:
            margins, mon = (0, 0, 0, 0), self._monitor()
        else:
            margins, mon = found[1], mons.get_item(found[0])
        for edge, m in zip((LS.Edge.LEFT, LS.Edge.TOP, LS.Edge.RIGHT, LS.Edge.BOTTOM), margins):
            LS.set_margin(self.win, edge, m)
        if mon is not None and mon != self._ls_monitor:
            # la sortie d'une surface layer-shell ne change qu'à son affichage : on la remappe
            LS.set_monitor(self.win, mon)
            self._ls_monitor = mon
            if self.win.get_visible():
                self.win.set_visible(False)
                self.win.set_visible(True)

    def _apply_presence(self):
        self.win.set_visible(not self._hidden() and not self._capture_hidden)
        if not self._hidden():
            self._apply_input()

    def hide_for_capture(self, on):
        """Efface l'overlay le temps d'une capture d'écran manuelle (image sans widgets)."""
        self._capture_hidden = on
        if self.win is not None:
            self._apply_presence()

    # -- succès : liste partagée par les widgets, épinglage, icônes
    def achievements(self):
        now = time.monotonic()
        if self._items is None or now - self._items_at > 1.0:
            self._items, self._items_at = data.achievement_list(self.con, self.gid), now
        return self._items

    def tracked_keys(self):
        return list(self.cfg["tracked"].get(str(self.gid), []))

    def set_pinned(self, key, on):
        keys = self.tracked_keys()
        if on and key not in keys:
            keys.append(key)
        elif not on and key in keys:
            keys.remove(key)
        if keys:
            self.cfg["tracked"][str(self.gid)] = keys
        else:
            self.cfg["tracked"].pop(str(self.gid), None)
        self.save()
        for c in self.cards:
            if isinstance(c, TrackedCard):
                c.force()
            elif isinstance(c, AchievementsCard):
                c.list.force()

    def icons_ready(self):
        """Une icône de succès vient d'être téléchargée : les widgets se redessinent."""
        self.icons_gen += 1
        for c in self.cards:
            if isinstance(c, TrackedCard):
                c.reload()
            elif isinstance(c, AchievementsCard):
                c._render()
                if c.list_shown():
                    c.list.reload()
        return False

    # -- rappel du raccourci
    def show_hint(self):
        """Affiche « Maj+Tab » pendant HINT_SEC secondes (sauf overlay déjà ouvert)."""
        if self.win is None or self.interactive:
            return
        self.hide_hint()
        self.hint.set_reveal_child(True)
        self._hint_id = GLib.timeout_add_seconds(
            HINT_SEC, lambda: (setattr(self, "_hint_id", 0), self.hint.set_reveal_child(False), False)[-1])

    def hide_hint(self):
        if self._hint_id:
            GLib.source_remove(self._hint_id)
        self._hint_id = 0
        self.hint.set_reveal_child(False)

    # -- états
    def set_interactive(self, on):
        if on and self._hidden():
            return                           # jeu pas à l'écran : le raccourci n'ouvre rien
        if on:
            self.hide_hint()                 # overlay ouvert : le raccourci est trouvé
        if self.interactive and not on and self.tracker:
            # fermé : l'overlay garde l'activation de la fenêtre ; le jeu doit la récupérer
            GLib.timeout_add(150, lambda: self.tracker.restore_focus() and False)
        self.interactive = on
        if LS is not None and LS.is_supported():
            LS.set_keyboard_mode(self.win, LS.KeyboardMode.EXCLUSIVE if on else LS.KeyboardMode.NONE)
        if on:
            self.win.add_css_class("interactive")
        else:
            self.win.remove_css_class("interactive")
        for c in self.cards:
            c.set_interactive(on)
        self.refresh()
        self._apply_input()
        if not on:
            self._apply_presence()           # fermé sans focus sur le jeu : on se retire

    def show_note(self, nid):
        """Ouvre le widget Notes sur la note `nid` (s'il est activé)."""
        for c in self.cards:
            if isinstance(c, NotesCard) and c.enabled:
                c.select(nid)

    def notes_enabled(self):
        return any(isinstance(c, NotesCard) and c.enabled for c in self.cards)

    def refresh(self):
        """Visibilité de chaque carte selon l'état, et région de saisie de la surface."""
        if not hasattr(self, "rewind"):      # cartes en construction : le premier refresh viendra après
            return
        for c in self.cards:
            c.set_visible(c.enabled and (self.interactive or c.wants_display()))
        self.canvas.queue_allocate()
        self._apply_input()

    def _apply_input(self):
        """Fermé : région de saisie VIDE, la souris traverse jusqu'au jeu. Ouvert : toute la surface."""
        surf = self.win.get_surface() if self.win else None
        if surf is None:
            return
        if self.interactive:
            rect = cairo.RectangleInt(0, 0, max(1, self.win.get_width()), max(1, self.win.get_height()))
            surf.set_input_region(cairo.Region(rect))
        else:
            surf.set_input_region(cairo.Region())

    # -- minuteries
    def _tick(self):
        if self.win is None:
            return False
        for c in self.cards:
            # horloge (rappels) et Rewind (messages) tournent même cachés : ils peuvent avoir à s'afficher
            if c.get_visible() or isinstance(c, (AchievementsCard, ClockCard, RewindCard)):
                c.tick()
        return True

    def _poll(self):
        """Fin de session → on s'éteint ; nouveaux succès → on les annonce."""
        if self.win is None:
            return False
        try:
            if self.session_id is None:
                s = data.open_session(self.con, self.gid)
                if s:
                    self.session_id, self.session_started = s
                    if hasattr(self, "rewind"):
                        self.rewind.flush_memo()    # pense-bête saisi avant que la session soit connue
                elif time.monotonic() > self._wait_until and not self.keep:
                    self.shutdown()
                    return False
            elif not data.session_is_open(self.con, self.session_id) and not self.keep:
                self.shutdown()
                return False
            now = data.unlocked(self.con, self.gid)
            if self._sync_widgets_off():        # module coché ou décoché pendant la partie
                self.refresh()
        except Exception as e:   # base momentanément verrouillée, etc. : on réessaie au tour suivant
            print("overlay:", e)
            return True
        ach = next(c for c in self.cards if isinstance(c, AchievementsCard))
        fresh = data.new_unlocks(self.known, now)
        if fresh:
            self._items = None                  # la liste a changé : relue tout de suite
        if ach.get_visible() and ach.list_shown():
            ach.list.reload()
        for c in self.cards:
            if isinstance(c, TrackedCard) and c.enabled:
                c.reload()
        try:
            self.speedrun.sync()
        except Exception as e:
            print("overlay:", e)
        if ach.KEY not in self.widgets_off:     # module Succès désactivé : ni annonce ni son
            for a in fresh:
                ach.push(a)
        self.rewind.on_achievements(fresh)
        self.known = now
        return True

    # -- config
    def save(self, now=False):
        if now:
            if self._save_id:
                GLib.source_remove(self._save_id)
            self._save_id = 0
            self._write_config()
        elif not self._save_id:
            self._save_id = GLib.timeout_add(400, lambda: (setattr(self, "_save_id", 0),
                                                           self._write_config(), False)[-1])

    def _write_config(self):
        # les raccourcis ne se règlent que dans l'application : on garde ceux du fichier, qu'elle a pu
        # changer depuis le démarrage de l'overlay
        config.save(dict(self.cfg, shortcuts=config.load()["shortcuts"]))
