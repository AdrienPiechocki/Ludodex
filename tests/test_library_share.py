"""Partage de la bibliothèque : code Ludodex (empreintes) et page Web."""
import json
import re
import sqlite3

import pytest

from core import library_share as LS
from core.migrations import migrate


def make_con(*games):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    for i, g in enumerate(games):
        name, extra = (g, {}) if isinstance(g, str) else g
        c.execute("INSERT INTO games (source, ext_id, name, hidden, removed, playtime_min) VALUES ('steam',?,?,?,?,?)",
                  (str(i), name, extra.get("hidden", 0), extra.get("removed", 0), extra.get("playtime", 0)))
    c.commit()
    return c


def test_code_finds_only_common_games():
    me = make_con("Hades", "Celeste™", "Tunic", "Noita Demo")
    friend = make_con("HADES", "Celeste", "Balatro", "Noita", ("Tunic", {"hidden": 1}))
    code = LS.make_code(friend)
    assert code.startswith(LS.PREFIX) and "Hades" not in code and "Balatro" not in code
    common, total = LS.compare(me, code)
    assert [g["name"] for g in common] == ["Celeste™", "Hades"]       # Tunic masqué, démo ≠ jeu
    assert total == 4                                                   # Hades, Celeste, Balatro, Noita (Tunic masqué)


def test_code_ignores_whitespace_and_rejects_garbage():
    me = make_con("Hades")
    code = LS.make_code(make_con("Hades", "Celeste"))
    wrapped = "\n".join(code[i:i + 20] for i in range(0, len(code), 20))
    assert [g["name"] for g in LS.compare(me, "  " + wrapped + "\n")[0]] == ["Hades"]
    for bad in ("", "hello", LS.PREFIX, LS.PREFIX + "abc", LS.PREFIX + "!!!!"):
        with pytest.raises(LS.CodeError):
            LS.compare(me, bad)


def test_web_page_embeds_games_and_code():
    c = make_con('Evil </script><script>alert(1)</script>', ("Hades", {"playtime": 125}), ("Gone", {"removed": 1}))
    html = LS.library_html(c, now=0, covers=False)
    assert html.count("</script>") == 2
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1])
    names = [g["name"] for g in data["games"]]
    assert names == ['Evil </script><script>alert(1)</script>', "Hades"]
    assert data["games"][1]["playtimeLabel"] == "2 h 05" and data["code"] == LS.make_code(c)


def test_web_page_lists_collections():
    from core import game_collections as GC
    c = make_con("Hades", "Celeste", "Noita Demo", ("Secret", {"hidden": 1}))
    GC.ensure_auto_collections(c)                                       # fait par db() dans l'application
    ids = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM games")}
    cid = GC.add_collection(c, "Roguelites")
    GC.add_games_to_collection(c, cid, [ids["Hades"], ids["Noita Demo"], ids["Secret"]])
    GC.add_collection(c, "Vide")
    html = LS.library_html(c, now=0, covers=False)
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1])
    names = {col["name"]: col for col in data["collections"]}
    assert names["Roguelites"]["n"] == 2 and "Vide" not in names        # jeu masqué non compté, vide absente
    assert names["Steam"]["n"] == 3 and names["Steam"]["group"] == "auto"   # plateformes : dans la barre, comme Ludodex
    demos = [col for col in data["collections"] if col["n"] == 1 and col["name"] != "Roguelites"]
    assert len(demos) == 1                                               # collection auto « Démos »
    by_name = {g["name"]: g["cols"] for g in data["games"]}
    assert cid in by_name["Hades"] and cid not in by_name["Celeste"]


def test_web_page_playtime_falls_back_on_sessions():
    c = make_con(("Steam game", {"playtime": 120}), "Local game")
    gid = c.execute("SELECT id FROM games WHERE name='Local game'").fetchone()[0]
    c.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?, 1000, 1000 + 45*60, 45)", (gid,))
    c.commit()
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>',
                                LS.library_html(c, now=10_000, covers=False), re.S)[1])
    pt = {g["name"]: g["playtime"] for g in data["games"]}
    assert pt == {"Steam game": 120, "Local game": 45}                    # magasin, sinon sessions de Ludodex


def test_live_data_sends_only_covers_the_page_lacks(monkeypatch, tmp_path):
    for name in ("old.jpg", "new.jpg"):
        (tmp_path / name).write_bytes(name.encode())
    c = make_con("Old")
    monkeypatch.setattr(LS, "cover_file", lambda g: tmp_path / g["cover_path"] if g["cover_path"] else None)
    monkeypatch.setattr(LS, "_thumb_jpeg", lambda p, *a: p.read_bytes())
    c.execute("UPDATE games SET cover_path='old.jpg'")
    assert not any(g["cover"] for g in LS.live_data(c)["games"])       # aucune page exportée
    LS.library_html(c, live_url="https://w.example")
    c.execute("INSERT INTO games (source, ext_id, name, cover_path) VALUES ('steam', 'n', 'New', 'new.jpg')")
    games = {g["name"]: g for g in LS.live_data(c)["games"]}
    assert not games["Old"]["cover"] and games["New"]["cover"].startswith("data:image/jpeg;base64,")
