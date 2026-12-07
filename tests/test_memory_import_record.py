import tempfile
from pathlib import Path

import pytest

from symbiont_core import EventJournal, MemoryRecord, MemoryVault


@pytest.fixture
def vault(tmp_path):
    journal = EventJournal(tmp_path / "events.jsonl")
    memory = MemoryVault(tmp_path / "memory.sqlite3", journal)
    try:
        yield memory, journal
    finally:
        memory.close()


def sample_record():
    return MemoryRecord(
        memory_id="mem-sync-preserve-001",
        text="  Continuity belongs to the Symbiont\n",
        kind="principle",
        importance=9,
        created_at="2026-01-02T03:04:05+00:00",
        updated_at="2026-01-03T04:05:06+00:00",
        source="owner",
        project="continuity",
        tags=["identity", "memory"],
        metadata={"origin_device": "body-a", "verified": True},
        recall_count=7,
        last_recall="2026-01-04T05:06:07+00:00",
    )


def test_import_record_preserves_identity_and_all_fields(vault):
    memory, journal = vault
    record = sample_record()

    result = memory.import_record(record)

    assert result == {"status": "inserted", "memory_id": record.memory_id}
    imported = memory.get_by_id(record.memory_id)
    assert imported.export() == record.export()
    events = [e for e in journal.all_events()
              if e.get("type") == "memory.created"
              and e.get("payload", {}).get("memory_id") == record.memory_id]
    assert len(events) == 1


def test_import_record_is_idempotent(vault):
    memory, _ = vault
    record = sample_record()

    assert memory.import_record(record)["status"] == "inserted"
    assert memory.import_record(record)["status"] == "already_exists"
    assert memory.count() == 1


def test_import_record_reports_same_id_different_content_as_conflict(vault):
    memory, _ = vault
    record = sample_record()
    memory.import_record(record)

    changed = record.export()
    changed["text"] = "Different content with the same identity"
    result = memory.import_record(changed)

    assert result == {"status": "conflict", "memory_id": record.memory_id}
    assert memory.get_by_id(record.memory_id).text == record.text
    assert memory.count() == 1


@pytest.mark.parametrize("change", [
    {"memory_id": ""},
    {"text": ""},
    {"importance": True},
    {"importance": 11},
    {"tags": "not-a-list"},
    {"metadata": []},
    {"recall_count": -1},
])
def test_import_record_rejects_invalid_fields(vault, change):
    memory, _ = vault
    data = sample_record().export()
    data.update(change)

    with pytest.raises((TypeError, ValueError)):
        memory.import_record(data)
    assert memory.count() == 0


def test_import_record_does_not_change_existing_local_recall_statistics(vault):
    memory, _ = vault
    record = sample_record()
    memory.import_record(record)
    memory.mark_recall(record.memory_id)

    retry = memory.import_record(record)

    assert retry["status"] == "already_exists"
    assert memory.get_by_id(record.memory_id).recall_count == 8
