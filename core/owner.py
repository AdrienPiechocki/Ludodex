"""owner.py — nom du propriétaire affiché dans les pages Web exportées.

Sans nom, les pages gardent leurs textes habituels (« Bibliothèque », « Dans ta bibliothèque »…).
Avec un nom, elles parlent de cette personne à la troisième personne, puisque ce sont ses visiteurs
qui les lisent.
"""
from i18n import get_lang, tr
from .db import get_setting, set_setting

KEY = "web_owner"
MAX_LEN = 60
_VOWELS = "aàâeéèêëiîïoôuùûü"


def owner(con):
    return get_setting(con, KEY).strip()


def set_owner(con, name):
    name = " ".join((name or "").split())[:MAX_LEN]
    if name != owner(con):
        set_setting(con, KEY, name)


def owned(name, plain, named):
    """Texte traduit : `named` (qui contient « {name} ») si un nom est donné, sinon `plain`.
    En français, « de Adrien » devient « d'Adrien »."""
    if not name:
        return tr(plain)
    text = tr(named)
    if get_lang() == "fr" and name[0].lower() in _VOWELS:
        text = text.replace("de {name}", "d’{name}")
    return text.replace("{name}", name)
