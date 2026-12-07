import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from symbiont_core import EventJournal, MemorySyncEngine, MemoryVault, SyncContext


class _Identity:
    def __init__(self, value):
        self.value = value

    def id(self):
        return self.value


class _Devices:
    def __init__(self, device_id, primary=True):
        self.device_id = device_id
        self.primary = primary

    def this_device(self):
        return self.device_id

    def is_primary(self):
        return self.primary


class MemorySyncEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source_journal = EventJournal(self.root / "source-events.jsonl")
        self.target_journal = EventJournal(self.root / "target-events.jsonl")
        self.source_memory = MemoryVault(self.root / "source.sqlite3", self.source_journal)
        self.target_memory = MemoryVault(self.root / "target.sqlite3", self.target_journal)
        self.source = SimpleNamespace(
            memory=self.source_memory,
            journal=self.source_journal,
            identity=_Identity("sym-test-001"),
            devices=_Devices("device-A"),
        )
        self.target = SimpleNamespace(
            memory=self.target_memory,
            journal=self.target_journal,
            identity=_Identity("sym-test-001"),
            devices=_Devices("device-B"),
        )
        self.source_sync = MemorySyncEngine(self._sync_context(self.source))
        self.target_sync = MemorySyncEngine(self._sync_context(self.target))

    @staticmethod
    def _sync_context(node):
        memory = node.memory
        identity = node.identity
        devices = node.devices
        journal = node.journal
        return SyncContext(
            get_symbiont_id=identity.id,
            get_device_id=devices.this_device,
            is_primary=devices.is_primary,
            export_memories=lambda: [
                record.export() for record in memory.all_memories(limit=None)
            ],
            import_memory=memory.import_record,
            append_event=journal.append,
        )

    def test_engine_keeps_only_narrow_context_not_core(self):
        self.assertIsInstance(self.source_sync.context, SyncContext)
        self.assertFalse(hasattr(self.source_sync, "node"))
        self.assertFalse(hasattr(self.source_sync.context, "memory"))
        self.assertFalse(hasattr(self.source_sync.context, "identity"))
        closure = self.source_sync.context.export_memories.__closure__ or ()
        self.assertTrue(all(cell.cell_contents is not self.source for cell in closure))

    def tearDown(self):
        self.source_memory.close()
        self.target_memory.close()
        self.tmp.cleanup()

    def test_export_contains_complete_canonical_records_and_envelope(self):
        self.source_memory.remember(
            "Continuity record", kind="principle", importance=9,
            project="Symbiont", tags=["identity"],
            metadata={"origin": "owner"}, source="owner",
        )
        snapshot = self.source_sync.export_snapshot()
        self.assertEqual(snapshot["protocol"], MemorySyncEngine.PROTOCOL)
        self.assertEqual(snapshot["symbiont_id"], "sym-test-001")
        self.assertEqual(snapshot["device_id"], "device-A")
        self.assertEqual(snapshot["count"], 1)
        self.assertEqual(len(snapshot["memories"]), 1)
        self.assertEqual(snapshot["memories"][0]["project"], "Symbiont")
        self.assertEqual(snapshot["memories"][0]["metadata"], {"origin": "owner"})

    def test_merge_preserves_identity_and_all_record_fields(self):
        memory_id = self.source_memory.remember(
            "Preserve every field", kind="principle", importance=8,
            project="continuity", tags=["one", "two"],
            metadata={"nested": {"value": 7}}, source="owner",
        )
        snapshot = self.source_sync.export_snapshot()
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], 1)
        self.assertEqual(self.target_memory.get_by_id(memory_id).export(),
                         self.source_memory.get_by_id(memory_id).export())

    def test_repeated_snapshot_is_idempotent(self):
        self.source_memory.remember("One record", source="owner")
        snapshot = self.source_sync.export_snapshot()
        first = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        second = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertEqual(first["added"], 1)
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["skipped"], 1)
        self.assertEqual(self.target_memory.count(), 1)

    def test_same_id_with_different_content_is_reported_as_conflict(self):
        memory_id = self.source_memory.remember("Original", source="owner")
        snapshot = self.source_sync.export_snapshot()
        self.target_memory.import_record(snapshot["memories"][0])
        snapshot["memories"][0]["text"] = "Different content"
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual(self.target_memory.get_by_id(memory_id).text, "Original")

    def test_foreign_symbiont_is_rejected(self):
        snapshot = self.source_sync.export_snapshot()
        snapshot["symbiont_id"] = "sym-another-owner"
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertFalse(result["ok"])
        self.assertIn("mismatch", result["error"])
        self.assertEqual(self.target_memory.count(), 0)

    def test_missing_symbiont_id_is_rejected(self):
        snapshot = self.source_sync.export_snapshot()
        del snapshot["symbiont_id"]
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertFalse(result["ok"])
        self.assertIn("symbiont_id", result["error"])

    def test_unknown_protocol_is_rejected(self):
        snapshot = self.source_sync.export_snapshot()
        snapshot["protocol"] = "UNKNOWN"
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertFalse(result["ok"])
        self.assertIn("protocol", result["error"])

    def test_count_mismatch_is_rejected_before_import(self):
        self.source_memory.remember("One record", source="owner")
        snapshot = self.source_sync.export_snapshot()
        snapshot["count"] = 99
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertFalse(result["ok"])
        self.assertIn("count", result["error"])
        self.assertEqual(self.target_memory.count(), 0)

    def test_bad_record_is_reported_and_other_records_continue(self):
        self.source_memory.remember("Valid record", source="owner")
        snapshot = self.source_sync.export_snapshot()
        snapshot["memories"].append({"memory_id": "broken"})
        snapshot["count"] = len(snapshot["memories"])
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["added"], 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(self.target_memory.count(), 1)

    def test_primary_flag_does_not_overwrite_local_conflict(self):
        memory_id = self.source_memory.remember("Remote version", source="owner")
        snapshot = self.source_sync.export_snapshot()
        self.target_memory.import_record(snapshot["memories"][0])
        snapshot["memories"][0]["text"] = "Primary remote overwrite"
        result = self.target_sync.merge_remote(snapshot, local_is_primary=False)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual(self.target_memory.get_by_id(memory_id).text, "Remote version")

    def test_merge_summary_is_written_to_event_journal(self):
        self.source_memory.remember("Journal this merge", source="owner")
        result = self.target_sync.merge_remote(
            self.source_sync.export_snapshot(), local_is_primary=False
        )
        self.assertTrue(result["ok"])
        events = self.target_journal.all_events()
        summaries = [event for event in events if event.get("type") == "sync.merge"]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["payload"]["added"], 1)


if __name__ == "__main__":
    unittest.main()
