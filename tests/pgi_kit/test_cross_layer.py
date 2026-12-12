import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unittest
from pgi.analysis import CrossLayerAnalyzer, FindingKind, Certainty

class CrossLayerTests(unittest.TestCase):
    def setUp(self):
        self.analyzer = CrossLayerAnalyzer()

    def test_static_edge_without_runtime_is_unobserved_not_absent(self):
        report = self.analyzer.analyze([{"source":"A","target":"B"}], [], [])
        finding = next(f for f in report.findings if f.kind == FindingKind.STATIC_EDGE_UNOBSERVED)
        self.assertEqual(finding.certainty, Certainty.UNOBSERVED)
        self.assertIn("not evidence of absence", finding.detail)

    def test_runtime_edge_missing_from_static_requires_review(self):
        report = self.analyzer.analyze([], [{"source":"A","target":"C","event_id":"e1"}], [])
        finding = next(f for f in report.findings if f.kind == FindingKind.RUNTIME_EDGE_NOT_IN_STATIC)
        self.assertEqual(finding.certainty, Certainty.REVIEW_REQUIRED)

    def test_matching_edge_is_observed(self):
        edge = {"source":"A","target":"B"}
        report = self.analyzer.analyze([edge], [{**edge,"event_id":"e1"}], [])
        self.assertTrue(any(f.kind == FindingKind.OBSERVED_EDGE for f in report.findings))

    def test_evidence_hash_mismatch(self):
        report = self.analyzer.analyze([], [{"source":"A","target":"B","event_id":"e1","evidence_ref":"ev1","evidence_hash":"aaa"}],
            [{"evidence_ref":"ev1","evidence_hash":"bbb"}])
        self.assertTrue(any(f.kind == FindingKind.PROVENANCE_MISMATCH for f in report.findings))

    def test_missing_evidence_is_unknown(self):
        report = self.analyzer.analyze([], [{"source":"A","target":"B","event_id":"e1","evidence_ref":"missing"}], [])
        f = next(f for f in report.findings if f.kind == FindingKind.MISSING_PROVENANCE)
        self.assertEqual(f.certainty, Certainty.UNKNOWN)

    def test_unexpected_runtime_flag(self):
        report = self.analyzer.analyze([], [{"source":"A","target":"B","event_id":"e1","unexpected":True}], [])
        self.assertTrue(any(f.kind == FindingKind.UNEXPECTED_INTERACTION for f in report.findings))

    def test_unknown_layers_are_not_inferred(self):
        report = self.analyzer.analyze(None, None, None)
        self.assertEqual(report.static_graph_status, "UNKNOWN")
        self.assertEqual(report.runtime_graph_status, "UNKNOWN")
        self.assertEqual(report.findings, [])

    def test_deterministic_manifest(self):
        args = ([{"source":"A","target":"B"}], [], [])
        a = self.analyzer.analyze(*args)
        b = self.analyzer.analyze(*args)
        self.assertEqual(a.manifest_sha256, b.manifest_sha256)

if __name__ == "__main__":
    unittest.main()
