import hashlib
import json
import pathlib
import shutil

import pytest

from core import community, tracker
from core.migrations import migrate

ROOT = pathlib.Path(__file__).resolve().parent.parent
GOOD = """game:
  name: Test Game
  aliases: [TG]
  steam_appid: 4242
  version: "1.2"
achievements:
  - {name: First, description: d, match: 'start'}
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    (r / "testgame").mkdir(parents=True)
    (r / "testgame" / "testgame-achievements.yaml").write_text(GOOD)
    (r / "testgame" / "Logger.zip").write_bytes(b"zipdata")
    (r / "testgame" / "README.md").write_text("hi")
    index, _ = community.build_index(r)
    (r / "index.json").write_text(community.index_json(index))
    monkeypatch.setenv("LUDODEX_REPO", str(r))
    monkeypatch.setattr(community, "install_dir", lambda: tmp_path / "installed")
    return r


def test_index_contents(repo):
    (e,) = community.load_index()
    assert (e["id"], e["name"], e["count"], e["steam_appid"]) == ("testgame", "Test Game", 1, 4242)
    assert [x["path"] for x in e["extras"]] == ["testgame/Logger.zip"]        # README exclu
    assert e["sha256"] == hashlib.sha256((repo / e["yaml"]).read_bytes()).hexdigest()


def test_search_and_match():
    idx = [{"id": "votv", "name": "Voices of the Void", "aliases": ["VotV"], "steam_appid": 1}]
    assert community.search(idx, "voices") and community.search(idx, "VOTV") and not community.search(idx, "zzz")
    assert community.match_game(idx, {"source": "custom", "ext_id": "x", "name": "voices of the void"})
    assert community.match_game(idx, {"source": "steam", "ext_id": "1", "name": "Whatever"})
    assert community.match_game(idx, {"source": "steam", "ext_id": "2", "name": "Other"}) is None


def test_install_and_update_cycle(repo):
    (e,) = community.load_index()
    path = community.install(e, with_extras=True)
    assert path.read_text() == GOOD and (path.parent / "Logger.zip").exists()
    assert tracker.load_tracker(path)
    assert community.installed()["testgame"]["version"] == "1.2"
    assert community.outdated(community.load_index()) == []
    (repo / "testgame" / "testgame-achievements.yaml").write_text(GOOD.replace('"1.2"', '"1.3"'))
    index, _ = community.build_index(repo)
    (repo / "index.json").write_text(community.index_json(index))
    (old,) = community.outdated(community.load_index())
    community.install(old)
    assert community.installed()["testgame"]["version"] == "1.3"
    assert community.uninstall("testgame") and not community.installed()


def test_tampered_file_is_refused_and_previous_kept(repo):
    (e,) = community.load_index()
    path = community.install(e)
    (repo / "testgame" / "testgame-achievements.yaml").write_text(GOOD + "# tampered\n")   # index non régénéré
    with pytest.raises(community.CommunityError, match="Checksum"):
        community.install(e)
    assert path.read_text() == GOOD


def test_invalid_yaml_never_installed(repo):
    bad = "achievements:\n  - {name: Broken, sum: 'x(\\d+)'}\n"            # sum sans count
    sha = hashlib.sha256(bad.encode()).hexdigest()
    (repo / "testgame" / "testgame-achievements.yaml").write_text(bad)
    e = dict(community.load_index()[0], sha256=sha)
    with pytest.raises(community.CommunityError, match="Invalid"):
        community.install(e)
    assert "testgame" not in community.installed()


def test_bad_index(tmp_path, monkeypatch):
    (tmp_path / "index.json").write_text(json.dumps({"schema": 99, "games": []}))
    with pytest.raises(community.CommunityError):
        community.load_index(str(tmp_path))
    with pytest.raises(community.CommunityError):
        community.load_index(str(tmp_path / "nope"))


def test_build_rejects_invalid_yaml(tmp_path):
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "g.yaml").write_text("achievements:\n  - {name: X}\n")
    with pytest.raises(ValueError):
        community.build_index(tmp_path)


def test_committed_index_is_up_to_date():
    """Garde-fou CI : achievements/index.json doit refléter les YAML du dépôt."""
    index, _ = community.build_index(ROOT / "achievements")
    assert (ROOT / "achievements" / "index.json").read_text(encoding="utf-8") == community.index_json(index)


def test_every_committed_entry_installs_from_local_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(community, "install_dir", lambda: tmp_path / "installed")
    base = str(ROOT / "achievements")
    for e in community.load_index(base):
        assert tracker.load_tracker(community.install(e, with_extras=True, base=base))


def test_empty_query_lists_everything_and_non_latin_names_dont_collide():
    idx = [{"id": "a", "name": "日本語", "aliases": []}, {"id": "b", "name": "한국어", "aliases": []}]
    assert len(community.search(idx, "")) == 2
    assert [e["id"] for e in community.search(idx, "日本")] == ["a"]


def test_resolve_log_picks_existing_candidate(tmp_path, monkeypatch):
    """« Utiliser » : le log est choisi d'après `log_paths` (dossier du jeu, ~, motifs)."""
    gamedir = tmp_path / "Game"
    (gamedir / "www").mkdir(parents=True)
    (gamedir / "www" / "ludodex.log").write_text("x")
    y = tmp_path / "g.yaml"
    y.write_text('game:\n  name: G\n  log_paths:\n    - "{game}/missing.log"\n'
                 '    - "{game}/www/*.log"\n    - "~/never.log"\n'
                 'achievements:\n  - name: A\n    match: "x"\n', encoding="utf-8")
    monkeypatch.setattr(community, "game_dirs", lambda g: [gamedir])
    g = {"source": "steam", "ext_id": "1"}
    assert community.resolve_log(y, g) == gamedir / "www" / "ludodex.log"
    # rien n'existe : premier chemin exact, pour un mod qui n'a pas encore écrit
    (gamedir / "www" / "ludodex.log").unlink()
    assert community.resolve_log(y, g) == gamedir / "missing.log"
    # jeu sans dossier connu : les candidats {game} sont sautés
    monkeypatch.setattr(community, "game_dirs", lambda g: [])
    assert community.resolve_log(y, g).name == "never.log"


def test_resolve_log_fallback_prefers_existing_folder(tmp_path, monkeypatch):
    """Log pas encore écrit : le candidat dont le dossier existe (mod installé) l'emporte."""
    gamedir = tmp_path / "PapersPlease"
    (gamedir / "game" / "BepInEx").mkdir(parents=True)
    y = tmp_path / "g.yaml"
    y.write_text('game:\n  name: G\n  log_paths:\n    - "{game}/BepInEx/ludodex.log"\n'
                 '    - "{game}/game/BepInEx/ludodex.log"\n'
                 'achievements:\n  - name: A\n    match: "x"\n', encoding="utf-8")
    monkeypatch.setattr(community, "game_dirs", lambda g: [gamedir])
    g = {"source": "heroic", "ext_id": "1"}
    assert community.resolve_log(y, g) == gamedir / "game" / "BepInEx" / "ludodex.log"


def test_pack_game_prefers_the_game_of_the_pack():
    """Pack choisi pour un autre jeu que celui sélectionné : les chemins suivent le jeu du pack."""
    import sqlite3
    from core.migrations import migrate
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    migrate(con)
    con.execute("INSERT INTO games (source, ext_id, name, installed) VALUES ('steam', '10', 'Other', 1)")
    con.execute("INSERT INTO games (source, ext_id, name, installed) VALUES ('lutris', 'native:1', 'TUNIC', 0)")
    con.execute("INSERT INTO games (source, ext_id, name, installed) VALUES ('heroic', '17', 'TUNIC', 1)")
    entry = {"id": "tunic", "name": "TUNIC", "aliases": []}
    rows = {r["ext_id"]: r for r in con.execute("SELECT * FROM games")}
    assert community.pack_game(con, entry, rows["10"])["ext_id"] == "17"           # installé d'abord
    assert community.pack_game(con, entry, rows["native:1"])["ext_id"] == "native:1"  # choix valable gardé
    assert community.pack_game(con, {"id": "x", "name": "Nope", "aliases": []}, rows["10"])["ext_id"] == "10"
