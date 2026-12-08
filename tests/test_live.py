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
    assert '"url": "https://w.example/live"' in page and '"kind": "week"' in page
    assert page.count("<script>") == 1 and export.render_body(d) in page


def test_worker_template_is_shipped():
    f = live.worker_template()
    assert f is not None and f.name == "ludodex-worker.js"
    text = f.read_text(encoding="utf-8")
    assert "LIVE_TOKEN" in text and "/?url=" in text          # proxy des prix + page en direct
