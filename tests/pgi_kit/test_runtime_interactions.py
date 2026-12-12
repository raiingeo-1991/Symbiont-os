import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pgi.runtime import (
    RuntimeInteractionCollector, build_manifest, make_interaction
)


class RuntimeInteractionTests(unittest.TestCase):
    def event(self, event_id="e1", source="journal", target="memory"):
        return make_interaction(
            event_id=event_id, source_component=source,
            target_component=target, interaction_type="writes_to",
            evidence_source="test-instrumentation", evidence_ref=f"trace:{event_id}",
            observed_at="2026-12-09T12:00:00+00:00"
        )

    def test_records_event_with_provenance(self):
        collector = RuntimeInteractionCollector()
        self.assertTrue(collector.record(self.event()))
        item = collector.snapshot()[0]
        self.assertEqual(item["evidence_source"], "test-instrumentation")
        self.assertEqual(item["evidence_ref"], "trace:e1")

    def test_duplicate_event_id_is_ignored(self):
        collector = RuntimeInteractionCollector()
        self.assertTrue(collector.record(self.event()))
        self.assertFalse(collector.record(self.event()))
        self.assertEqual(len(collector.snapshot()), 1)

    def test_graph_is_partial_not_complete(self):
        collector = RuntimeInteractionCollector()
        collector.record(self.event())
        graph = collector.graph()
        self.assertEqual(graph["status"], "OBSERVED_SUBGRAPH")
        self.assertEqual(graph["completeness"], "PARTIAL")
        self.assertFalse(graph["absence_means_no_dependency"])

    def test_empty_graph_is_unknown(self):
        graph = RuntimeInteractionCollector().graph()
        self.assertEqual(graph["status"], "UNKNOWN")
        self.assertEqual(graph["event_count"], 0)

    def test_missing_provenance_is_rejected(self):
        with self.assertRaises(ValueError):
            make_interaction(
                event_id="e", source_component="a", target_component="b",
                interaction_type="calls", evidence_source="", evidence_ref="trace"
            )

    def test_invalid_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            make_interaction(
                event_id="e", source_component="a", target_component="b",
                interaction_type="calls", evidence_source="instrumentation",
                evidence_ref="trace", observed_at="not-a-date"
            )

    def test_manifest_has_hash_and_partial_marker(self):
        event = self.event()
        manifest = build_manifest([event.canonical_payload()], source_version="commit-abc")
        self.assertEqual(manifest["completeness"], "PARTIAL")
        self.assertEqual(len(manifest["manifest_sha256"]), 64)
        self.assertEqual(manifest["source_version"], "commit-abc")


if __name__ == "__main__":
    unittest.main()
