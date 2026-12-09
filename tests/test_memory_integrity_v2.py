"""Memory Integrity v2: living memory, immutable records, hybrid trust.

Owner's decisions (2026-12-09):
1. A stored memory is immutable; only its weight in search may change.
2. Hybrid trust: the Symbiont's own records are accepted automatically,
   records from outside wait for the owner's confirmation.
"""

import json
import sqlite3

import pytest

from symbiont_core import EventJournal, MemoryVault
from core.memory_integrity import MemoryIntegrity, MemoryIntegrityError


@pytest.fixture
def env(tmp_path):
    vault = MemoryVault(tmp_path / "memory.sqlite3", EventJournal(tmp_path / "events.log"))
    integrity = MemoryIntegrity(vault, tmp_path / "memory.integrity.json")
    yield vault, integrity, tmp_path
    vault.close()


def test_search_does_not_break_integrity(env):
    vault, integrity, _ = env
    vault.remember("Корм и вода на ферме проверены", kind="experience")
    integrity.create_baseline()

    vault.search("корм вода")

    status = integrity.baseline_status()
    assert status["status"] == "VALID"
    assert status["changed"] == []


def test_trusted_new_record_is_accepted_automatically(env):
    vault, integrity, _ = env
    vault.remember("Первая запись")
    integrity.create_baseline()

    memory_id = vault.remember("Новая запись симбиота", source="symbiont")
    decision = integrity.record_new(vault.get_by_id(memory_id), trusted=True)

    assert decision == "accepted"
    status = integrity.baseline_status()
    assert status["status"] == "VALID"
    assert status["accepted_after_baseline"] == 1


def test_untrusted_record_waits_for_owner_and_is_not_invalid(env):
    vault, integrity, _ = env
    integrity.create_baseline()

    memory_id = vault.remember("Услышано с микрофона", source="mic")
    assert integrity.record_new(vault.get_by_id(memory_id), trusted=False) == "pending"

    status = integrity.baseline_status()
    assert status["valid"] is True
    assert status["status"] == "PENDING_CONFIRMATION"
    assert status["pending"] == [memory_id]
    assert integrity.pending()[0]["text"] == "Услышано с микрофона"


def test_owner_confirmation_moves_record_into_trusted_memory(env):
    vault, integrity, _ = env
    integrity.create_baseline()
    memory_id = vault.remember("Внешняя запись", source="mic")
    integrity.record_new(vault.get_by_id(memory_id), trusted=False)

    status = integrity.confirm_pending(memory_id)

    assert status["status"] == "VALID"
    assert status["pending"] == []
    with pytest.raises(MemoryIntegrityError):
        integrity.confirm_pending(memory_id)


def test_record_written_around_the_symbiont_is_an_alarm(env):
    vault, integrity, tmp_path = env
    integrity.create_baseline()

    memory_id = vault.remember("Запись в обход симбиота")

    status = integrity.baseline_status()
    assert status["status"] == "INVALID"
    assert status["added"] == [memory_id]


def test_changing_text_of_accepted_record_is_an_alarm(env):
    vault, integrity, tmp_path = env
    integrity.create_baseline()
    memory_id = vault.remember("Исходный текст", source="human")
    integrity.record_new(vault.get_by_id(memory_id), trusted=True)

    with sqlite3.connect(tmp_path / "memory.sqlite3") as db:
        db.execute("UPDATE memories SET text = ? WHERE memory_id = ?", ("ПОДМЕНА", memory_id))

    status = integrity.baseline_status()
    assert status["status"] == "INVALID"
    assert status["changed"] == [memory_id]


def test_pending_record_changed_before_confirmation_cannot_be_confirmed(env):
    vault, integrity, tmp_path = env
    integrity.create_baseline()
    memory_id = vault.remember("Ждёт подтверждения", source="mic")
    integrity.record_new(vault.get_by_id(memory_id), trusted=False)

    with sqlite3.connect(tmp_path / "memory.sqlite3") as db:
        db.execute("UPDATE memories SET text = ? WHERE memory_id = ?", ("ПОДМЕНА", memory_id))

    assert integrity.baseline_status()["status"] == "INVALID"
    with pytest.raises(MemoryIntegrityError, match="changed"):
        integrity.confirm_pending(memory_id)


def test_broken_ledger_chain_is_reported_invalid(env):
    vault, integrity, _ = env
    integrity.create_baseline()
    memory_id = vault.remember("Запись", source="human")
    integrity.record_new(vault.get_by_id(memory_id), trusted=True)

    lines = integrity.ledger_path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[0])
    entry["decision"] = "pending"
    integrity.ledger_path.write_text(json.dumps(entry) + "\n", encoding="utf-8")

    status = integrity.baseline_status()
    assert status["status"] == "INVALID"
    assert "ledger" in status["error"]


def test_record_new_does_nothing_before_baseline(env):
    vault, integrity, _ = env
    memory_id = vault.remember("До эталона")

    assert integrity.record_new(vault.get_by_id(memory_id), trusted=True) is None
    assert not integrity.ledger_path.exists()


def test_record_new_is_idempotent(env):
    vault, integrity, _ = env
    integrity.create_baseline()
    memory_id = vault.remember("Один раз", source="human")
    record = vault.get_by_id(memory_id)

    assert integrity.record_new(record, trusted=True) == "accepted"
    assert integrity.record_new(record, trusted=True) is None
    assert len(integrity.ledger_path.read_text(encoding="utf-8").splitlines()) == 1


def test_legacy_baseline_is_reported_outdated_and_owner_can_upgrade(env):
    vault, integrity, tmp_path = env
    vault.remember("Старая запись")
    legacy = {"version": "MEMORY-INTEGRITY/1", "memory_count": 0, "records": {}}
    integrity.manifest_path.write_text(json.dumps(legacy), encoding="utf-8")

    assert integrity.baseline_status()["status"] == "BASELINE_OUTDATED"

    integrity.upgrade_baseline()

    assert integrity.baseline_status()["status"] == "VALID"
    archive = tmp_path / "memory.integrity.json.1.archive"
    assert json.loads(archive.read_text(encoding="utf-8"))["version"] == "MEMORY-INTEGRITY/1"


def test_upgrade_refuses_when_baseline_is_already_current(env):
    _, integrity, _ = env
    integrity.create_baseline()

    with pytest.raises(MemoryIntegrityError):
        integrity.upgrade_baseline()
