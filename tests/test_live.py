"""Rétrospective « en direct » : contenu publié, envoi au Worker, page exportée."""
import datetime
import json
import sqlite3

import pytest

from core import export, live
from core.migrations import migrate

NOW = datetime.datetime(2026, 11, 18, 12, 0).timestamp()
EVIL = '<script>alert("x")</script>'


@pytest.fixture
def con(monkeypatch, tmp_path):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    tokens = {}
    monkeypatch.setattr(live.keystore, "read", lambda name: tokens.get(name, ""))
    monkeypatch.setattr(live.keystore, "write", lambda name, v: tokens.__setitem__(name, v or ""))
    c.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'a', ?)", (EVIL,))
    gid = c.execute("SELECT id FROM games").fetchone()[0]
    start = int(NOW) - 3600
    c.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?,?,?,?)",
              (gid, start - 7200, start - 3600, 60))
    c.execute("INSERT INTO sessions (game_id, started, ended, minutes) VALUES (?,?,0,0)", (gid, start))
    c.commit()
    return c


def test_not_configured_sends_nothing(con, monkeypatch):
    called = []
    monkeypatch.setattr(live.threading, "Timer", lambda *a: called.append(a))
    live.notify(con)
    assert not live.configured(con) and called == []


def test_set_config_requires_https(con):
    with pytest.raises(ValueError):
        live.set_config(con, "http://w.example", "tok")
    live.set_config(con, "https://w.example/", "tok")
    assert live.live_url(con) == "https://w.example" and live.configured(con)
    live.set_config(con, "https://w.example")              # jeton gardé
    assert live.configured(con)


def test_payload_has_now_playing_and_every_period(con):
    p = live.payload(con, now=NOW)
    assert p["now"]["name"] == EVIL and p["now"]["started"] == int(NOW) - 3600
    assert set(p["retro"]) == set(export.KINDS)
    assert EVIL not in p["retro"]["week"] and "&lt;script&gt;" in p["retro"]["week"]   # contenu échappé


def test_push_sends_bearer_token(con):
    live.set_config(con, "https://w.example", "s3cret")
    sent = []
    live.push(con, fetch=sent.append)
    (req,) = sent
    assert req.full_url == "https://w.example/live" and req.get_method() == "PUT"
    assert req.get_header("Authorization") == "Bearer s3cret"
    assert json.loads(req.data)["now"]["name"] == EVIL


def test_live_page_script_and_static_page(con):
    d = export.collect(con, "week", now=NOW)
    static = export.render_html(d)
    assert "<script>" not in static.replace(EVIL, "")       # sans Worker : aucune ligne de script
    page = export.render_html(d, live_url="https://w.example/")
    assert '"url": "https://w.example/live"' in page
    assert page.count("<script>") == 1 and export.render_body(d) in page


def test_worker_template_is_shipped():
    f = live.worker_template()
    assert f is not None and f.name == "ludodex-worker.js"
    text = f.read_text(encoding="utf-8")
    assert "LIVE_TOKEN" in text and "/?url=" in text          # proxy des prix + page en direct


# ---------- bibliothèque et succès en direct ----------
def _timers(monkeypatch):
    started = []

    class T:
        def __init__(self, delay, fn, args=()):
            self.args, self.daemon = args, False
            started.append(args)

        def start(self): pass
        def cancel(self): pass
    monkeypatch.setattr(live.threading, "Timer", T)
    live._timers.clear()
    return started


def test_channels_are_opt_in_per_export(con, monkeypatch):
    live.set_config(con, "https://w.example", "tok")
    assert live.enabled(con, "live")                          # rétrospective : dès que le Worker est réglé
    assert not live.enabled(con, "library") and not live.enabled(con, "achievements")
    live.set_channel(con, "library", "https://w.example", "tok")
    assert live.enabled(con, "library") and not live.enabled(con, "achievements")
    live.set_channel(con, "library", "")                      # page statique : ce canal seul s'arrête
    assert not live.enabled(con, "library") and live.enabled(con, "live") and live.configured(con)
    live.set_channel(con, "live", "")
    assert not live.enabled(con, "live")


def test_push_library_and_achievements_paths_and_dedupe(con):
    live.set_config(con, "https://w.example", "s3cret")
    live._digests.clear()
    sent = []
    live.push(con, fetch=sent.append, channel="library")
    live.push(con, fetch=sent.append, channel="achievements")
    assert [r.full_url for r in sent] == ["https://w.example/library", "https://w.example/achievements"]
    lib = json.loads(sent[0].data)
    assert lib["games"][0]["name"] == EVIL and lib["games"][0]["installed"] is True
    assert "cover" in lib["games"][0] and lib["games"][0]["cover"] == ""      # pas de jaquette publiée
    assert live.push(con, fetch=sent.append, channel="library", force=False) is None   # inchangé : rien d'envoyé
    con.execute("UPDATE games SET installed=0")
    con.commit()
    live.push(con, fetch=sent.append, channel="library", force=False)
    assert len(sent) == 3 and json.loads(sent[2].data)["games"][0]["installed"] is False


def test_notify_only_for_enabled_channel(con, monkeypatch):
    started = _timers(monkeypatch)
    live.set_config(con, "https://w.example", "tok")
    live.notify(con, "library")
    assert started == []
    live.set_channel(con, "library", "https://w.example")
    live.notify(con, "library")
    assert started == [("library",)]


def test_settings_and_scan_trigger_achievements(con, monkeypatch, tmp_path):
    from core import tracker as T
    from core.db import set_setting
    live.set_channel(con, "achievements", "https://w.example", "tok")
    started = _timers(monkeypatch)
    set_setting(con, "ach_show_hidden", "1")
    set_setting(con, "ra_enabled", "0")
    set_setting(con, "unrelated", "x")
    assert started == [("achievements",)] * 2
    gid = con.execute("SELECT id FROM games").fetchone()[0]
    T.reset(con, gid)
    assert len(started) == 3
    started.clear()
    set_setting(con, "import_off", "steam")                  # bibliothèque : pas activée → rien
    assert started == []


def test_live_pages_embed_worker_url(con):
    from core import achievements_web as AW, library_share as LS
    for html, path in ((LS.library_html(con, covers=False, live_url="https://w.example/"), "/library"),
                       (AW.achievements_html(con, covers=False, live_url="https://w.example/"), "/achievements")):
        assert f'"live":"https://w.example{path}"' in html.replace(" ", "")
    assert '"live":""' in LS.library_html(con, covers=False).replace(" ", "")


def test_worker_template_serves_the_three_channels():
    text = live.worker_template().read_text(encoding="utf-8")
    assert all(c in text for c in ('"/live"', '"/library"', '"/achievements"'))


def test_retro_settings_notify_and_unchanged_retro_is_not_resent(con, monkeypatch):
    from core.db import set_setting
    live.set_config(con, "https://w.example", "tok")
    started = _timers(monkeypatch)
    set_setting(con, "retro_hide_min", "5")
    set_setting(con, "retro_enable_week", "0")
    assert started == [("live",)] * 2
    live._digests.clear()
    sent = []
    live.push(con, fetch=sent.append, force=False)
    live.push(con, fetch=sent.append, force=False)                  # rien n'a changé : pas de second envoi
    assert len(sent) == 1


# ---------- souhaits en direct ----------
def test_wishlist_channel_push_notify_and_page(con, monkeypatch):
    from core import wishlist_web as WW
    from core.db import set_setting
    con.execute("INSERT INTO wishlist (source, ext_id, name, url, added, price, regular, discount, currency, "
                "fetched, listed, tags) VALUES ('steam','620','Portal','',1,100,200,50,'EUR',1,1,'')")
    con.commit()
    live.set_channel(con, "wishlist", "https://w.example", "tok")
    assert live.enabled(con, "wishlist") and not live.enabled(con, "library")
    live._digests.clear()
    sent = []
    live.push(con, fetch=sent.append, channel="wishlist")
    assert sent[0].full_url == "https://w.example/wishlist"
    data = json.loads(sent[0].data)
    assert data["games"][0]["name"] == "Portal" and data["games"][0]["entries"][0]["price"] == 100
    assert live.push(con, fetch=sent.append, channel="wishlist", force=False) is None
    started = _timers(monkeypatch)
    set_setting(con, "wishlist_synced", "1")
    assert started == [("wishlist",)]
    html = WW.wishlist_html([], live_url="https://w.example/")
    assert '"live":"https://w.example/wishlist"' in html.replace(" ", "")
    assert '"live":""' in WW.wishlist_html([]).replace(" ", "")
    assert '"/wishlist"' in live.worker_template().read_text(encoding="utf-8")
