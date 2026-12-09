from dataclasses import is_dataclass

from core.memory_record import MemoryRecord as ModuleMemoryRecord
from symbiont_core import MemoryRecord as CoreMemoryRecord


def test_memory_record_identity():
    assert CoreMemoryRecord is ModuleMemoryRecord
    assert is_dataclass(ModuleMemoryRecord)


def test_memory_record_export():
    record = ModuleMemoryRecord(
        memory_id="memory-1",
        text="example",
        kind="note",
        importance=5,
        created_at="2026-01-01",
        updated_at="2026-01-01",
    )

    assert record.export() == {
        "memory_id": "memory-1",
        "text": "example",
        "kind": "note",
        "importance": 5,
        "created_at": "2026-01-01",
        "updated_at": "2026-01-01",
        "source": "internal",
        "project": None,
        "tags": [],
        "metadata": {},
        "recall_count": 0,
        "last_recall": None,
    }
