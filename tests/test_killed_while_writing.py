"""Процесс убили посреди записи: телефон так делает каждый день. Память цела — Сим обязан подняться."""
import shutil
import sqlite3
import subprocess
import sys

import pytest

import symbiont_core
from core.utils import sqlite_quick_check

DIE = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA cache_size=1")           # страницы уходят на диск до конца записи
db.execute("BEGIN IMMEDIATE")
db.execute("CREATE TABLE unfinished (x)")
db.executemany("INSERT INTO unfinished VALUES (?)", [("не дописано" * 200,)] * 300)
os._exit(9)                                 # ни COMMIT, ни отката
"""


def kill_while_writing(path):
    assert subprocess.run([sys.executable, "-c", DIE, str(path)]).returncode == 9
    assert path.with_name(path.name + "-journal").stat().st_size > 0


def test_sim_starts_after_being_killed(tmp_path):
    root = tmp_path / "sim"
    sim = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
    sim.converse("Ключ лежит в комоде")
    sim.close()
    kill_while_writing(root / "memory.sqlite3")
    sim = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
    assert "комоде" in sim.converse("где ключ?")["response"]
    assert not sim.memory.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'unfinished'").fetchall()
    sim.close()


@pytest.fixture
def base(tmp_path):
    path = tmp_path / "some.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE t (x)")
    db.executemany("INSERT INTO t VALUES (?)", [("слово" * 100,)] * 500)
    db.commit()
    db.close()
    return path


def test_the_check_itself_changes_nothing(base):
    kill_while_writing(base)
    journal = base.with_name(base.name + "-journal")
    before = base.read_bytes(), journal.read_bytes()
    assert sqlite_quick_check(base) is None
    assert (base.read_bytes(), journal.read_bytes()) == before


def test_real_damage_is_still_an_alarm_after_a_kill(base):
    kill_while_writing(base)
    journal = base.with_name(base.name + "-journal")
    journal.write_bytes(journal.read_bytes()[:512])         # от отката остался один заголовок
    data = bytearray(base.read_bytes())
    data[4096:12288] = b"\xff" * 8192
    base.write_bytes(data)
    assert sqlite_quick_check(base)


def test_a_full_disk_does_not_turn_health_into_damage(base, monkeypatch):
    kill_while_writing(base)
    monkeypatch.setattr(shutil, "copyfile", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    assert sqlite_quick_check(base) is None
