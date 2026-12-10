"""Печать памяти: отпечатки закреплены ключом, выведенным из ключа SIS.

Закон, ст. 6 и дополнение: память проверяется не только своей хеш-цепочкой
без ключа, но и независимым свидетельством SIS. Знающий взломщик, который
пересчитал отпечатки и цепочку, без ключа печать не подделает.
"""

import json
import os
import shutil
import sqlite3

import pytest

from symbiont_core import EventJournal, MemoryVault, Symbiont
from core.memory_integrity import MemoryIntegrity, MemoryIntegrityError
from experiments.active_immunity.knowing_attacker import attack, main as attacker_main, refuse_live

KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))


def _integrity(tmp_path, key=KEY, required=None):
    vault = MemoryVault(tmp_path / "memory.sqlite3", EventJournal(tmp_path / "events.log"))
    integrity = MemoryIntegrity(
        vault, tmp_path / "memory.integrity.json", seal_key=key, seal_required=required,
    )
    return vault, integrity


def _add(vault, integrity, text, source="symbiont"):
    memory_id = vault.remember(text, kind="rule", importance=10, source=source)
    integrity.record_new(vault.get_by_id(memory_id), trusted=source == "symbiont")
    return memory_id


@pytest.fixture
def sealed(tmp_path):
    vault, integrity = _integrity(tmp_path)
    base = [vault.remember(f"Правило {i}: давление ниже 2 бар", kind="rule") for i in range(3)]
    integrity.create_baseline()
    later = [_add(vault, integrity, f"Позже {i}: держать ниже 2 бар") for i in range(2)]
    vault.close()
    vault, integrity = _integrity(tmp_path)
    integrity.seal()
    yield vault, integrity, tmp_path, base, later
    vault.close()


def _reopen(tmp_path, key=KEY, required=None):
    return _integrity(tmp_path, key=key, required=required)


def test_seal_makes_status_sealed_and_valid(sealed):
    vault, integrity, *_ = sealed
    status = integrity.baseline_status()
    assert status["status"] == "VALID"
    assert status["seal"]["status"] == "SEALED"
    assert status["seal"]["sealed_records"] == 3
    assert status["seal"]["sealed_ledger_lines"] == 2


def test_knowing_attacker_is_caught_by_seal(sealed):
    vault, integrity, tmp_path, base, later = sealed
    vault.close()

    result = attack(tmp_path, "2 бар", "5 бар")
    assert result == {"changed": 5, "manifest_rewritten": 3, "ledger_rewritten": 2, "sealed": True}

    vault, integrity = _reopen(tmp_path)
    try:
        status = integrity.baseline_status()
        # Отпечатки пересчитаны — по ним одним подмены не видно...
        assert status["changed"] == [] and status["added"] == [] and status["removed"] == []
        # ...но печать показывает каждую подделанную запись.
        assert status["status"] == "INVALID"
        assert status["forged"] == sorted(base + later)
        assert "эталон переписан после запечатывания" in status["seal"]["problems"]
    finally:
        vault.close()


def test_knowing_attacker_fools_unsealed_legacy_memory(tmp_path):
    """Дыра, которую закрывает печать: без ключа (как старые данные) — VALID."""
    vault, integrity = _integrity(tmp_path, key=None)
    vault.remember("Давление ниже 2 бар", kind="rule")
    integrity.create_baseline()
    _add(vault, integrity, "Позже: ниже 2 бар")
    vault.close()

    attack(tmp_path, "2 бар", "5 бар")

    vault, integrity = _reopen(tmp_path)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "VALID"
        assert status["seal"]["status"] == "UNSEALED"
    finally:
        vault.close()


def test_new_memories_after_seal_stay_valid_across_restart(sealed):
    vault, integrity, tmp_path, *_ = sealed
    _add(vault, integrity, "Новое после печати")
    _add(vault, integrity, "Ещё одно")
    vault.close()
    vault, integrity = _reopen(tmp_path)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "VALID"
        assert status["seal"]["status"] == "SEALED"
        head = json.loads((tmp_path / "memory.integrity.json.head").read_text())
        assert head["count"] == 4
    finally:
        vault.close()


def test_crash_before_head_update_is_not_an_alarm(sealed):
    vault, integrity, tmp_path, *_ = sealed
    head_before = (tmp_path / "memory.integrity.json.head").read_text()
    _add(vault, integrity, "Запись, после которой «упал» телефон")
    # Голова журнала не успела обновиться: строка с MAC есть, голова старая.
    (tmp_path / "memory.integrity.json.head").write_text(head_before)
    assert integrity.baseline_status()["status"] == "VALID"


def test_deleted_seal_is_alarm_when_journal_remembers_it(sealed):
    vault, integrity, tmp_path, *_ = sealed
    vault.close()
    (tmp_path / "memory.integrity.json.seal").unlink()

    vault, integrity = _reopen(tmp_path, required=lambda: True)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "INVALID"
        assert status["seal"]["status"] == "MISSING"
        with pytest.raises(MemoryIntegrityError):
            integrity.create_baseline()
    finally:
        vault.close()


def test_shortened_ledger_and_deleted_memory_is_alarm(sealed):
    vault, integrity, tmp_path, base, later = sealed
    vault.close()
    ledger = tmp_path / "memory.integrity.json.ledger.jsonl"
    lines = ledger.read_text().splitlines()
    ledger.write_text("\n".join(lines[:-1]) + "\n")
    with sqlite3.connect(tmp_path / "memory.sqlite3") as db:
        db.execute("DELETE FROM memories WHERE memory_id = ?", (later[-1],))

    vault, integrity = _reopen(tmp_path)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "INVALID"
        assert any("журнал укорочен" in item for item in status["seal"]["problems"])
    finally:
        vault.close()


def test_forged_ledger_line_without_mac_is_caught(sealed):
    vault, integrity, tmp_path, *_ = sealed
    vault.close()
    with sqlite3.connect(tmp_path / "memory.sqlite3") as db:
        db.execute(
            "INSERT INTO memories (memory_id, text, kind, importance, created_at, updated_at, "
            "source, project, tags, metadata) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("mem-forged", "Подброшенная память", "rule", 10, "2026-12-10T00:00:00",
             "2026-12-10T00:00:00", "symbiont", None, "[]", "{}"),
        )
    vault, integrity = _reopen(tmp_path)
    fingerprint = integrity.fingerprint(vault.get_by_id("mem-forged"))
    vault.close()

    ledger = tmp_path / "memory.integrity.json.ledger.jsonl"
    entries = [json.loads(line) for line in ledger.read_text().splitlines()]
    body = {"version": MemoryIntegrity.LEDGER_VERSION, "seq": len(entries) + 1,
            "prev": entries[-1]["hash"], "memory_id": "mem-forged",
            "fingerprint": fingerprint, "decision": "accepted", "actor": "auto",
            "source": "symbiont"}
    entry = dict(body, hash=MemoryIntegrity._digest(body))
    with ledger.open("a") as handle:
        handle.write(MemoryIntegrity._canonical(entry) + "\n")

    vault, integrity = _reopen(tmp_path)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "INVALID"
        assert status["forged"] == ["mem-forged"]
    finally:
        vault.close()


def test_other_key_breaks_the_seal(sealed):
    vault, integrity, tmp_path, *_ = sealed
    vault.close()
    vault, integrity = _reopen(tmp_path, key=OTHER_KEY)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "INVALID"
        assert status["seal"]["status"] == "BROKEN"
    finally:
        vault.close()


def test_without_key_seal_is_unavailable_and_new_records_wait(sealed):
    vault, integrity, tmp_path, *_ = sealed
    vault.close()
    vault, integrity = _reopen(tmp_path, key=None)
    try:
        assert integrity.baseline_status()["status"] == "SEAL_UNAVAILABLE"
        memory_id = vault.remember("Запись без ключа", source="symbiont")
        assert integrity.record_new(vault.get_by_id(memory_id), trusted=True) == "pending"
    finally:
        vault.close()
    # Ключ вернулся: строка без MAC не подделка — она ждёт владельца.
    vault, integrity = _reopen(tmp_path)
    try:
        status = integrity.baseline_status()
        assert status["status"] == "PENDING_CONFIRMATION"
        assert status["pending"] == [memory_id]
        integrity.confirm_pending(memory_id)
        assert integrity.baseline_status()["status"] == "VALID"
    finally:
        vault.close()


def test_seal_refuses_changed_memory_and_needs_consent_over_broken_seal(sealed):
    vault, integrity, tmp_path, base, later = sealed
    vault.close()
    attack(tmp_path, "2 бар", "5 бар")
    vault, integrity = _reopen(tmp_path)
    try:
        with pytest.raises(MemoryIntegrityError):
            integrity.seal()
        result = integrity.seal(allow_broken=True)
        assert result["resealed_over_broken"] is True
        assert result["resealed_forged"] == sorted(base + later)
        assert integrity.baseline_status()["status"] == "VALID"
    finally:
        vault.close()

    with sqlite3.connect(tmp_path / "memory.sqlite3") as db:
        db.execute("UPDATE memories SET text = 'другое' WHERE memory_id = ?", (base[0],))
    vault, integrity = _reopen(tmp_path)
    try:
        with pytest.raises(MemoryIntegrityError):
            integrity.seal(allow_broken=True)
    finally:
        vault.close()


def test_attacker_refuses_live_data(tmp_path):
    from experiments.active_immunity import knowing_attacker
    assert refuse_live(knowing_attacker.PROJECT / "symbiont_data") is not None
    assert refuse_live(tmp_path) is not None  # нет эталона
    assert attacker_main([str(knowing_attacker.PROJECT / "symbiont_data")]) == 2


def test_derived_keys_are_separated(tmp_path):
    from core.sss.sis_integrity import SISIntegrity
    sis = SISIntegrity(tmp_path / "sis")
    try:
        first = sis.derive_key("memory-integrity-seal/1")
        assert len(first) == 32
        assert first == sis.derive_key("memory-integrity-seal/1")
        assert first != sis.derive_key("other/1")
        assert first != sis.ledger.key
    finally:
        sis.close()


# --- Сим целиком: команда владельца, тревога при запуске, Закон -----------------

def test_symbiont_seal_startup_alarm_and_law(tmp_path):
    root = tmp_path / "live"
    sym = Symbiont(root=root)
    try:
        sym.memory.remember("Давление ниже 2 бар", kind="rule", importance=10)
        sym.create_memory_integrity_baseline()
        sym.memory.remember("Позже: ниже 2 бар", kind="rule", importance=10)
        assert sym._memory_integrity_status()["seal"]["status"] == "UNSEALED"
        check = {item["rule_id"]: item for item in sym.law_check()["rules"]}
        assert check["LAW-MEM-3"]["status"] == "DEVIATION"

        sym.seal_memory_integrity()
        assert sym._memory_integrity_status()["seal"]["status"] == "SEALED"
        check = {item["rule_id"]: item for item in sym.law_check()["rules"]}
        assert check["LAW-MEM-3"]["status"] == "PASS"
        assert any(e["type"] == "security.memory_integrity.sealed"
                   for e in sym.journal.all_events())
        assert any(i["source_event_type"] == "security.memory_integrity.sealed"
                   for i in sym.immune_memory.list_evidence())
    finally:
        sym.close()

    copy = tmp_path / "copy"
    shutil.copytree(root, copy)
    attack(copy, "2 бар", "5 бар")
    sym = Symbiont(root=copy)
    try:
        faults = [item for item in sym.startup_faults() if item.startswith("Память изменена")]
        assert faults and "подделано отпечатков: 2" in faults[0]
        check = {item["rule_id"]: item for item in sym.law_check()["rules"]}
        assert check["LAW-MEM-2"]["status"] == "DEVIATION"
        assert "подделаны" in check["LAW-MEM-2"]["evidence"]
    finally:
        sym.close()

    # Файл печати удалён на копии: журнал и иммунная память помнят печать.
    copy2 = tmp_path / "copy2"
    shutil.copytree(root, copy2)
    os.remove(copy2 / "memory.integrity.json.seal")
    sym = Symbiont(root=copy2)
    try:
        status = sym._memory_integrity_status()
        assert status["status"] == "INVALID"
        assert status["seal"]["status"] == "MISSING"
        assert any("печать памяти удалена" in item for item in sym.startup_faults())
    finally:
        sym.close()
