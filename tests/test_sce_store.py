import json
import tempfile
import unittest
from pathlib import Path

from core.experience_graph import ExperienceGraph
from core.sce.graph_view import project
from core.sce.knowledge import CONFLICT, REVISED, SUPPORTED, UNKNOWN, VALIDATED, KnowledgeError
from core.sce.store import KnowledgeStore, SCEStoreError


class KnowledgeStoreTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sce" / "knowledge.jsonl"
        self.store = KnowledgeStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def _validated(self):
        r = self.store.create("Фильтр засорён", "насос")
        self.store.add_evidence(r.record_id, "support", "owner", source_kind="owner")
        self.store.add_evidence(r.record_id, "support", "log", source_kind="document")
        return self.store.add_check(r.record_id, "осмотр", True)

    def test_state_survives_restart(self):
        r = self._validated()
        self.assertEqual(r.status, VALIDATED)
        again = KnowledgeStore(self.path)
        same = again.get(r.record_id)
        self.assertEqual(same.status, VALIDATED)
        self.assertEqual(len(same.evidence), 2)
        self.assertEqual(same.best_status, VALIDATED)

    def test_tampering_is_detected_and_file_not_overwritten(self):
        self._validated()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        index = next(i for i, line in enumerate(lines) if '"evidence.added"' in line)
        event = json.loads(lines[index])
        event["data"]["evidence"]["relation"] = "counter"
        lines[index] = json.dumps(event, ensure_ascii=False)
        tampered = "\n".join(lines) + "\n"
        self.path.write_text(tampered, encoding="utf-8")
        with self.assertRaises(SCEStoreError):
            KnowledgeStore(self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), tampered)

    def test_torn_last_line_is_recovered_and_kept_aside(self):
        r = self._validated()
        data = self.path.read_bytes()
        self.path.write_bytes(data + b'{"at":"2026-12-11","data":{"rec')
        store = KnowledgeStore(self.path)
        self.assertIsNotNone(store.recovered_torn_tail)
        self.assertEqual(store.recovered_torn_tail.read_bytes(), b'{"at":"2026-12-11","data":{"rec')
        self.assertEqual(store.get(r.record_id).status, VALIDATED)
        store.create("После сбоя", "тема")
        self.assertEqual(len(KnowledgeStore(self.path).find()), 2)

    def test_broken_line_in_the_middle_is_not_repaired(self):
        self._validated()
        lines = self.path.read_bytes().split(b"\n")
        lines[2] = lines[2][:20]
        self.path.write_bytes(b"\n".join(lines))
        with self.assertRaises(SCEStoreError):
            KnowledgeStore(self.path)

    def test_two_instances_share_one_file(self):
        a = KnowledgeStore(self.path)
        b = KnowledgeStore(self.path)
        ra = a.create("Из процесса A", "тема")
        rb = b.create("Из процесса B", "тема")
        a.add_evidence(rb.record_id, "support", "x")
        b.add_evidence(ra.record_id, "support", "y")
        fresh = KnowledgeStore(self.path)
        self.assertEqual(len(fresh.find()), 2)
        self.assertEqual(len(fresh.get(ra.record_id).evidence), 1)
        self.assertEqual(len(fresh.get(rb.record_id).evidence), 1)
        a.refresh()
        self.assertEqual(len(a.get(ra.record_id).evidence), 1)

    def test_downgrade_is_recorded_as_revision(self):
        r = self._validated()
        r = self.store.add_evidence(r.record_id, "counter", "technician")
        self.assertEqual(r.status, CONFLICT)
        self.assertEqual(r.revisions, 1)
        self.assertEqual(r.best_status, VALIDATED)
        types = [e["type"] for e in self.store.history(r.record_id)]
        self.assertEqual(types[0], "record.created")
        self.assertIn("verdict.changed", types)

    def test_retract_keeps_history(self):
        r = self._validated()
        before = len(self.store.history(r.record_id))
        r = self.store.retract(r.record_id, "владелец отозвал")
        self.assertEqual(r.status, REVISED)
        self.assertGreater(len(self.store.history(r.record_id)), before)
        self.assertEqual(len(r.evidence), 2)

    def test_no_delete_api(self):
        for name in ("delete", "remove", "forget", "rewrite"):
            self.assertFalse(hasattr(self.store, name))

    def test_missing_resolved_moves_on(self):
        r = self.store.create("Событие было вчера", "событие", missing=["точная дата"])
        self.assertEqual(r.status, "MISSING")
        r = self.store.resolve_missing(r.record_id, "точная дата")
        self.assertEqual(r.status, UNKNOWN)

    def test_journal_hook_receives_no_statement_text(self):
        seen = []
        store = KnowledgeStore(Path(self.tmp.name) / "j.jsonl", journal_hook=lambda t, d: seen.append((t, d)))
        r = store.create("Секретное утверждение владельца", "личное")
        store.add_evidence(r.record_id, "support", "a", note="подробности")
        store.retract(r.record_id, "подробная причина")
        self.assertTrue(seen)
        dumped = json.dumps(seen, ensure_ascii=False)
        self.assertNotIn("Секретное", dumped)
        self.assertNotIn("подробности", dumped)
        self.assertNotIn("подробная причина", dumped)
        self.assertTrue(all(t.startswith("sce.") for t, _ in seen))

    def test_broken_journal_hook_does_not_break_store(self):
        def boom(t, d):
            raise RuntimeError("journal down")
        store = KnowledgeStore(Path(self.tmp.name) / "b.jsonl", journal_hook=boom)
        r = store.create("Утверждение", "тема")
        self.assertEqual(store.get(r.record_id).status, UNKNOWN)

    def test_invalid_input_writes_nothing(self):
        with self.assertRaises(KnowledgeError):
            self.store.create("", "тема")
        self.assertFalse(self.path.exists())
        r = self.store.create("Утверждение", "тема")
        events = self.store.snapshot()["events"]
        with self.assertRaises(KnowledgeError):
            self.store.add_evidence(r.record_id, "maybe", "a")
        with self.assertRaises(KnowledgeError):
            self.store.open_research(r.record_id, priority=7)
        self.assertEqual(self.store.snapshot()["events"], events)

    def test_supported_then_snapshot(self):
        r = self.store.create("Две независимые сводки", "рынок")
        self.store.add_evidence(r.record_id, "support", "a")
        r = self.store.add_evidence(r.record_id, "support", "b")
        self.assertEqual(r.status, SUPPORTED)
        snap = self.store.snapshot()
        self.assertEqual(snap["records"], 1)
        self.assertEqual(snap["by_status"], {SUPPORTED: 1})

    def test_projection_into_experience_graph(self):
        r = self._validated()
        graph = project(self.store, ExperienceGraph())
        node = graph.get_node(f"knowledge:{r.record_id}")
        self.assertIsNotNone(node)
        self.assertEqual(node.metadata["status"], VALIDATED)
        self.assertIsNotNone(graph.get_node("concept:насос"))


if __name__ == "__main__":
    unittest.main()
