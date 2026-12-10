"""app_keys.py — d'une touche GTK à un déclencheur de raccourci (overlay et réglages de l'application)."""
from gi.repository import Gdk

from . import config


def pressed_trigger(keyval, state):
    """Déclencheur (écriture de la config) de la touche pressée ; '' si ce n'en est pas un."""
    mods = [m for m, mask in (("CTRL", Gdk.ModifierType.CONTROL_MASK), ("SHIFT", Gdk.ModifierType.SHIFT_MASK),
                              ("ALT", Gdk.ModifierType.ALT_MASK), ("LOGO", Gdk.ModifierType.SUPER_MASK))
            if state & mask]
    return config.make_trigger(Gdk.keyval_name(Gdk.keyval_to_lower(keyval)) or "", mods)
