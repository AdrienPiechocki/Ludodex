"""Export Web des succès : sources activées seulement, succès cachés jamais écrits en clair."""
import json
import re
import sqlite3

from core import achievements_web as A
from core.migrations import migrate

EVIL = "</script><script>alert(1)</script>"


def data_of(html):
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1])


def make_con():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    c.execute("INSERT INTO games (source, ext_id, name) VALUES ('steam', '1', ?)", (EVIL,))
    c.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'r', 'Retro')")
    rows = [(1, "a", "Seen", "desc", "https://cdn/a.jpg", 0, 1700000000),
            (1, "b", "SECRET NAME", "secret desc", "https://cdn/b.jpg", 1, 0),
            (1, "c", "Opened secret", "", "https://cdn/c.jpg", 1, 1700000001)]
    c.executemany("INSERT INTO steam_achievements (game_id, ach_id, title, description, icon, hidden, earned_at) "
                  "VALUES (?,?,?,?,?,?,?)", rows)
    c.execute("INSERT INTO settings (key, value) VALUES ('ra_game_2', '99')")
    c.execute("INSERT INTO ra_achievements (game_id, ach_id, title, description, points, badge, earned_at) "
              "VALUES (2, 7, 'Retro win', 'd', 10, '12345', 0)")
    c.commit()
    return c


def test_hidden_achievements_are_not_written():
    c = make_con()
    html = A.achievements_html(c, now=0, covers=False)
    assert "SECRET NAME" not in html and "secret desc" not in html and "https://cdn/b.jpg" not in html
    assert html.count("</script>") == 2
    games = {g["name"]: g for g in data_of(html)["games"]}
    steam = games[EVIL]
    masks = {a["t"]: a["mask"] for a in steam["achs"]}
    assert masks["Seen"] is False and masks["Opened secret"] is False     # caché débloqué : révélé
    assert sum(masks.values()) == 1 and len(steam["achs"]) == 3
    assert steam["done"] == 2 and steam["total"] == 3
    ra = games["Retro"]["achs"][0]
    assert ra["icon"].endswith("/Badge/12345_lock.png") and ra["pts"] == 10


def test_reveal_setting_and_disabled_source():
    c = make_con()
    c.execute("INSERT INTO settings (key, value) VALUES ('ach_show_hidden', '1')")
    c.commit()
    assert "SECRET NAME" in A.achievements_html(c, now=0, covers=False)    # « révéler » : comme l'appli
    c.execute("INSERT INTO settings (key, value) VALUES ('steam_enabled', '0')")
    c.commit()
    names = {g["name"] for g in data_of(A.achievements_html(c, now=0, covers=False))["games"]}
    assert names == {"Retro"}                                               # Steam coupé : jeu absent


def test_sources_listed_for_the_filter():
    c = make_con()
    data = data_of(A.achievements_html(c, now=0, covers=False))
    assert [k for k, _l in data["sources"]] == ["ra", "steam"]             # ordre du filtre de l'appli
    srcs = {g["name"]: {a["src"] for a in g["achs"]} for g in data["games"]}
    assert srcs["Retro"] == {"ra"} and srcs[EVIL] == {"steam"}


def test_live_data_sends_only_covers_the_page_lacks(monkeypatch, tmp_path):
    for name in ("old.jpg", "new.jpg"):
        (tmp_path / name).write_bytes(name.encode())
    c = make_con()
    monkeypatch.setattr(A, "cover_file", lambda g: tmp_path / g["cover_path"] if g["cover_path"] else None)
    monkeypatch.setattr(A, "_thumb_jpeg", lambda p, *a: p.read_bytes())
    c.execute("UPDATE games SET cover_path='old.jpg' WHERE id=1")
    assert not any(g["cover"] for g in A.live_data(c)["games"])       # aucune page exportée
    A.achievements_html(c, live_url="https://w.example")
    c.execute("UPDATE games SET cover_path='new.jpg' WHERE id=2")
    games = {g["id"]: g for g in A.live_data(c)["games"]}
    assert not games[1]["cover"] and games[2]["cover"].startswith("data:image/jpeg;base64,")
