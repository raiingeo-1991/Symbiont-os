"""Memory Integrity v2 wired into the Core: a living Symbiont stays VALID."""

import sqlite3

import pytest

from symbiont_core import Shell, Symbiont


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


def test_conversation_after_baseline_keeps_memory_valid(sym):
    sym.remember("Я начал проект Symbiont", kind="principle")
    assert sym.create_memory_integrity_baseline()["status"] == "VALID"

    sym.converse("Как дела с проектом Symbiont?")
    sym.converse("Что я начал?")

    status = sym._memory_integrity_status()
    assert status["status"] == "VALID"
    assert status["accepted_after_baseline"] == 4


def test_microphone_record_waits_for_owner_then_is_confirmed(sym):
    sym.create_memory_integrity_baseline()

    memory_id = sym.memory.remember("Надо купить корм", kind="ambient", source="mic")

    status = sym._memory_integrity_status()
    assert status["status"] == "PENDING_CONFIRMATION"
    assert [item["memory_id"] for item in sym.memory_integrity_pending()] == [memory_id]

    assert sym.confirm_memory(memory_id)["status"] == "VALID"


def test_record_imported_from_another_device_waits_for_owner(sym, tmp_path):
    sym.create_memory_integrity_baseline()
    other = Symbiont(root=tmp_path / "other", show_recovery_phrase=False)
    try:
        foreign_id = other.remember("Запись с другого устройства", kind="general")
        record = other.memory.get_by_id(foreign_id)
    finally:
        other.close()

    assert sym._import_external_memory(record)["status"] == "inserted"

    status = sym._memory_integrity_status()
    assert status["status"] == "PENDING_CONFIRMATION"
    assert status["pending"] == [foreign_id]


def test_tampering_after_baseline_is_an_alarm(sym):
    memory_id = sym.remember("Защищённая запись", kind="principle")
    sym.create_memory_integrity_baseline()
    sym.memory.close()

    with sqlite3.connect(sym.root / "memory.sqlite3") as db:
        db.execute("UPDATE memories SET text = ? WHERE memory_id = ?", ("ПОДМЕНА", memory_id))

    from core.memory_vault import MemoryVault
    from core.memory_integrity import MemoryIntegrity

    vault = MemoryVault(sym.root / "memory.sqlite3", sym.journal)
    try:
        status = MemoryIntegrity(vault, sym.root / "memory.integrity.json").baseline_status()
    finally:
        vault.close()
    assert status["status"] == "INVALID"
    assert status["changed"] == [memory_id]


def test_close_detaches_integrity_listener(sym):
    vault = sym.memory
    listener = sym._memory_integrity_record_listener
    assert listener in vault._record_listeners

    assert sym.close() is True

    assert listener not in vault._record_listeners
    assert sym._memory_integrity_record_listener is None


def test_shell_pending_and_confirm(sym, capsys):
    sym.create_memory_integrity_baseline()
    memory_id = sym.memory.remember("Услышанное", source="mic")
    shell = Shell(sym)

    shell._cmd_memory_integrity("pending")
    assert memory_id in capsys.readouterr().out

    shell._cmd_memory_integrity(f"confirm {memory_id}")
    assert "VALID" in capsys.readouterr().out
    assert sym.memory_integrity_pending() == []
