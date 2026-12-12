"""Sauvegardes de parties : la logique autour de Ludusavi (simulé ici)."""
import pytest

import picker as P
from core import saves


class Fake:
    """Ludusavi en mémoire : `size` est la taille actuelle des sauvegardes (0 = fichiers disparus)."""

    def __init__(self):
        self.size, self.kept, self.calls, self.n = 100, [], [], 0

    def __call__(self, args):
        self.calls.append(args)
        action, name = args[0], args[-1]
        if action == "find":
            return (0, {"games": {"Jeu": {}}}) if name == "Jeu" else (1, {"games": {}})
        if action == "backups":
            return 0, {"games": {name: {"backups": [{"name": i, "when": "2026-01-02T03:04:05.123456789Z"}
                                                    for i, _ in self.kept]}} if self.kept else {}}
        if action == "backup":
            if not self.size:
                return 0, {"overall": {"totalGames": 0}}
            same = bool(self.kept) and self.kept[-1][1] == self.size
            if not same:
                self.n += 1
                self.kept = (self.kept + [(f"b{self.n}", self.size)])[-int(args[args.index("--full-limit") + 1]):]
            return 0, {"overall": {"totalGames": 1, "totalBytes": self.size,
                                   "changedGames": {"different": int(not same)}}}
        self.size = dict(self.kept)[args[args.index("--backup") + 1]]
        return 0, {"overall": {"totalGames": 1, "totalBytes": self.size}}


@pytest.fixture
def env(monkeypatch):
    con = P.db()
    con.execute("DELETE FROM games")
    con.execute("DELETE FROM sessions")
    con.execute("DELETE FROM settings WHERE key LIKE 'saves_%'")
    con.execute("INSERT INTO games (source, ext_id, name) VALUES ('custom', 'jeu', 'Jeu')")
    con.commit()
    fake = Fake()
    monkeypatch.setattr(saves, "_run", fake)
    monkeypatch.setattr(saves.launch, "motifs_jeu", lambda g: [])
    yield con, con.execute("SELECT * FROM games").fetchone(), fake
    con.close()


def test_backup_reports_new_same_shrunk_and_missing(env):
    con, g, fake = env
    assert saves.backup(con, g) == "new"
    assert saves.backup(con, g) == "same"
    fake.size = 10
    assert saves.backup(con, g) == "shrunk"
    fake.size = 0
    assert saves.backup(con, g) == "missing"
    fake.kept = []
    assert saves.backup(con, g) == "none"


def test_restore_keeps_the_target_when_the_history_is_full(env):
    con, g, fake = env
    for size in range(100, 100 + saves.KEEP):
        fake.size = size
        saves.backup(con, g)
    fake.size = 500
    saves.restore(con, g, "b1")
    assert fake.size == 100
    assert [i for i, _ in fake.kept][0] == "b1" and fake.kept[-1][1] == 500


def test_restore_refused_while_a_session_is_open(env):
    con, g, fake = env
    saves.backup(con, g)
    con.execute("INSERT INTO sessions (game_id, started) VALUES (?, 1)", (g["id"],))
    with pytest.raises(saves.SaveError):
        saves.restore(con, g, "b1")
    assert not any(c[0] == "restore" for c in fake.calls)


def test_unknown_game_and_retroarch_are_not_backed_up(env):
    con, g, fake = env
    for source, name in (("custom", "Autre"), ("retroarch", "Jeu")):
        row = dict(g, source=source, name=name)
        assert saves.backup(con, row) == "unknown"
    assert not any(c[0] == "backup" for c in fake.calls)


def test_custom_name_wins(env):
    con, g, fake = env
    saves.set_custom_name(con, g["id"], " Autre Nom ")
    assert saves.game_name(con, g) == "Autre Nom"
    assert not fake.calls
