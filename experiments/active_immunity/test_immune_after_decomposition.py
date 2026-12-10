"""Active immunity keeps seeing the code after the 2026-12-09 decomposition."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from immune_cycle import ImmuneCycle

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_economy_discovery_finds_class_in_core_economy(tmp_path):
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "economy.py").write_text(
        "class Economy:\n"
        "    def credit(self):\n"
        "        self._save()\n"
        "        self.journal.append('economy.credit', {})\n",
        encoding="utf-8",
    )
    (tmp_path / "symbiont_core.py").write_text(
        "from core.economy import Economy\n", encoding="utf-8",
    )

    report = ImmuneCycle(tmp_path, tmp_path / "reports").discover_economy_write_order()

    assert report["status"] == "scanned"
    assert report["source"] == "core/economy.py"
    assert report["finding_count"] == 1


def test_economy_discovery_reports_missing_class_instead_of_silence(tmp_path):
    (tmp_path / "symbiont_core.py").write_text("x = 1\n", encoding="utf-8")

    report = ImmuneCycle(tmp_path, tmp_path / "reports").discover_economy_write_order()

    assert report["status"] == "class_not_found"
    assert report["source"] is None
    assert report["finding_count"] == 0


def test_live_project_economy_discovery_reads_the_real_economy(tmp_path):
    report = ImmuneCycle(PROJECT_ROOT, tmp_path / "reports").discover_economy_write_order()

    assert report["source"] == "core/economy.py"
    assert len(report["source_sha256"]) == 64


def _real_integrity(tmp_path):
    from core.event_journal import EventJournal
    from core.memory_integrity import MemoryIntegrity
    from core.memory_vault import MemoryVault

    vault = MemoryVault(tmp_path / "memory.sqlite3", EventJournal(tmp_path / "events.log"))
    return vault, MemoryIntegrity(vault, tmp_path / "memory.integrity.json")


def _memory_check(tmp_path, integrity):
    result = ImmuneCycle(tmp_path, tmp_path / "reports").diagnose_integrity_components(
        memory_integrity=integrity,
    )
    return next(item for item in result["checks"] if item["component"] == "memory_integrity")


def test_diagnostics_pending_owner_confirmation_is_not_a_failure(tmp_path):
    vault, integrity = _real_integrity(tmp_path)
    try:
        integrity.create_baseline()
        memory_id = vault.remember("Услышано", source="mic")
        integrity.record_new(vault.get_by_id(memory_id), trusted=False)

        check = _memory_check(tmp_path, integrity)

        assert check["status"] == "PASS"
        assert check["details"]["pending"] == [memory_id]
    finally:
        vault.close()


def test_diagnostics_legacy_baseline_is_unknown_not_error(tmp_path):
    vault, integrity = _real_integrity(tmp_path)
    try:
        integrity.manifest_path.write_text(
            '{"version":"MEMORY-INTEGRITY/1","memory_count":0,"records":{}}',
            encoding="utf-8",
        )

        check = _memory_check(tmp_path, integrity)

        assert check["status"] == "UNKNOWN"
        assert check["details"]["reason"] == "baseline_outdated"
    finally:
        vault.close()


def test_diagnostics_tampering_is_still_a_failure(tmp_path):
    import sqlite3

    vault, integrity = _real_integrity(tmp_path)
    try:
        memory_id = vault.remember("Защищено")
        integrity.create_baseline()
        with sqlite3.connect(tmp_path / "memory.sqlite3") as db:
            db.execute("UPDATE memories SET text = 'ПОДМЕНА' WHERE memory_id = ?", (memory_id,))

        check = _memory_check(tmp_path, integrity)

        assert check["status"] == "FAIL"
        assert check["details"]["changed"] == [memory_id]
    finally:
        vault.close()
