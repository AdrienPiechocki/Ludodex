#!/usr/bin/env python3
"""speedrun_com.py — lien facultatif avec speedrun.com (API publique v1, sans compte ni clé).

Rien n'est envoyé sauf quand l'utilisateur le demande : le NOM du jeu (recherche), puis les identifiants
speedrun.com du jeu et de la catégorie. Ce qui revient :
  - les catégories du jeu, pour créer ou rattacher les siennes ;
  - le record du monde de la catégorie (`wr_ms`), qui devient la comparaison « World record »
    (voir `speedrun.comparisons`) et s'affiche à côté du record personnel.
"""
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from i18n import tr

from . import speedrun as SR

BASE = "https://www.speedrun.com/api/v1/"
UA = "ludodex/1.0"
WEB = "https://www.speedrun.com/"


class SpeedrunComError(Exception):
    """Service injoignable, réponse illisible ou rien de trouvé."""


def _get(path, params=None, timeout=15):
    """`data` d'une réponse de l'API (dict ou liste)."""
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))["data"]
    except urllib.error.HTTPError as e:
        raise SpeedrunComError(tr("speedrun.com answered {code}", code=e.code))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SpeedrunComError(tr("speedrun.com unreachable: {e}", e=e))
    except (ValueError, KeyError, UnicodeDecodeError):
        raise SpeedrunComError(tr("speedrun.com answered something unreadable"))


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s).casefold())
    return re.sub(r"[\W_]+", "", "".join(c for c in s if not unicodedata.combining(c)))


def find_games(name, limit=8):
    """[{id, name, weblink}] des jeux dont le nom ressemble à `name`, le nom exact d'abord."""
    data = _get("games", {"name": name, "max": limit, "_bulk": "no"})
    out = [{"id": g["id"], "name": (g.get("names") or {}).get("international") or g.get("abbreviation", ""),
            "weblink": g.get("weblink", "")} for g in data if isinstance(g, dict) and g.get("id")]
    out.sort(key=lambda g: _norm(g["name"]) != _norm(name))
    return out


def game_categories(game_id):
    """[{id, name, weblink}] des catégories « par jeu » (pas les catégories de niveaux)."""
    data = _get(f"games/{urllib.parse.quote(game_id)}/categories")
    return [{"id": c["id"], "name": c.get("name", ""), "weblink": c.get("weblink", "")}
            for c in data if isinstance(c, dict) and c.get("type") == "per-game" and c.get("id")]


def world_record(category_id):
    """{ms, weblink} du record du monde de la catégorie, ou None si personne n'a de run validé."""
    data = _get(f"categories/{urllib.parse.quote(category_id)}/records", {"top": 1})
    best = None
    for board in data if isinstance(data, list) else []:
        for item in board.get("runs") or []:
            run = item.get("run") or {}
            secs = (run.get("times") or {}).get("primary_t")
            if isinstance(secs, (int, float)) and secs > 0:
                ms = int(round(secs * 1000))
                if best is None or ms < best["ms"]:
                    best = {"ms": ms, "weblink": run.get("weblink", "")}
    return best


def match_category(categories, name):
    """La catégorie speedrun.com qui porte le nom de la nôtre (« Any% » = « any% »), ou None."""
    n = _norm(name)
    return next((c for c in categories if _norm(c["name"]) == n), None)


def link(con, cid, game_id=None, category_id=None):
    """Rattache la catégorie `cid` à speedrun.com et charge le record du monde.

    Sans identifiants : cherche le jeu par son nom (le premier résultat, de préférence exact), puis la
    catégorie du même nom. Renvoie {game, category, wr_ms, weblink}. SpeedrunComError s'il manque quelque
    chose ; rien n'est modifié dans ce cas."""
    cat = SR.category(con, cid)
    if cat is None:
        raise SpeedrunComError(tr("no such category"))
    if not game_id:
        name = con.execute("SELECT name FROM games WHERE id=?", (cat["game_id"],)).fetchone()["name"]
        found = find_games(name)
        if not found:
            raise SpeedrunComError(tr("No game named “{name}” on speedrun.com", name=name))
        game_id = found[0]["id"]
        gname = found[0]["name"]
    else:
        gname = game_id
    if not category_id:
        match = match_category(game_categories(game_id), cat["name"])
        if match is None:
            raise SpeedrunComError(tr("No category named “{name}” for this game on speedrun.com", name=cat["name"]))
        category_id = match["id"]
    wr = world_record(category_id)
    SR.set_category(con, cid, src_game=game_id, src_category=category_id, wr_ms=wr["ms"] if wr else 0)
    return {"game": gname, "category": category_id, "wr_ms": wr["ms"] if wr else 0,
            "weblink": (wr or {}).get("weblink", "")}


def refresh(con, cid):
    """Relit le record du monde d'une catégorie déjà rattachée. None si elle ne l'est pas."""
    cat = SR.category(con, cid)
    if cat is None or not cat["src_category"]:
        return None
    wr = world_record(cat["src_category"])
    SR.set_category(con, cid, wr_ms=wr["ms"] if wr else 0)
    return wr


def unlink(con, cid):
    SR.set_category(con, cid, src_game="", src_category="", wr_ms=0)


def set_manual_wr(con, cid, ms):
    """Record du monde saisi à la main (ms ; 0 l'efface) ; le rattachement speedrun.com reste."""
    SR.set_category(con, cid, wr_ms=max(0, int(ms)))


def parse_duration(text):
    """« 1:23:45.6 », « 83.5 », « 1h02m03s » → ms ; None si illisible."""
    t = text.strip().lower()
    m = re.fullmatch(r"(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+(?:[.,]\d+)?)s?)?", t)
    if m and any(m.groups()) and any(c in t for c in "hms"):
        h, mi, s = m.groups()
        return int(round((int(h or 0) * 3600 + int(mi or 0) * 60 + float((s or "0").replace(",", "."))) * 1000))
    return SR.parse_clock(t)


def categories_to_create(con, gid, categories=None, limit=0):
    """Noms de catégories speedrun.com que le jeu n'a pas encore (pour en proposer la création)."""
    have = {_norm(c["name"]) for c in SR.categories(con, gid)}
    return [c for c in (categories or []) if _norm(c["name"]) not in have][: limit or None]

