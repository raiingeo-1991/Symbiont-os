import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pgi.scenarios import *

class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.fact = Evidence("E1", EvidenceKind.OBSERVED_FACT, "journal event", "event:1", "commit-a", "abc123")
        self.hyp = Evidence("E2", EvidenceKind.HYPOTHESIS, "possible drift", "audit:2", "commit-a", "def456")
    def scenario(self, ids):
        return Scenario("S1", "journal drift", "next cycle", ("writer continues",), ("hash mismatch",), ("integrity alert",), tuple(ids))
    def test_observed_fact_supported(self):
        self.assertEqual(ScenarioEngine([self.fact]).evaluate(self.scenario(["E1"])).assessment, Assessment.SUPPORTED)
    def test_hypothesis_conditional(self):
        self.assertEqual(ScenarioEngine([self.hyp]).evaluate(self.scenario(["E2"])).assessment, Assessment.CONDITIONAL)
    def test_missing_evidence_unknown(self):
        self.assertEqual(ScenarioEngine([]).evaluate(self.scenario(["E404"])).assessment, Assessment.UNKNOWN)
    def test_no_links_unknown(self):
        self.assertEqual(ScenarioEngine([]).evaluate(self.scenario([])).assessment, Assessment.UNKNOWN)
    def test_unknown_kind_unknown(self):
        e = Evidence("E3", EvidenceKind.UNKNOWN, "not known", "src", "v1", "hash")
        self.assertEqual(ScenarioEngine([e]).evaluate(self.scenario(["E3"])).assessment, Assessment.UNKNOWN)
    def test_incomplete_provenance_unknown(self):
        e = Evidence("E4", EvidenceKind.OBSERVED_FACT, "fact", "", "v1", "hash")
        self.assertEqual(ScenarioEngine([e]).evaluate(self.scenario(["E4"])).assessment, Assessment.UNKNOWN)
    def test_report_has_no_probability(self):
        r = ScenarioEngine([self.fact]).evaluate(self.scenario(["E1"]))
        report = ScenarioEngine.report([r])
        self.assertIsNone(report["probabilities"])
        self.assertEqual(len(report["sha256"]), 64)
    def test_report_deterministic(self):
        r = ScenarioEngine([self.fact]).evaluate(self.scenario(["E1"]))
        self.assertEqual(ScenarioEngine.report([r]), ScenarioEngine.report([r]))
    def test_forecast_not_fact(self):
        e = Evidence("E5", EvidenceKind.FORECAST, "predicted event", "model:1", "v1", "hash")
        self.assertEqual(ScenarioEngine([e]).evaluate(self.scenario(["E5"])).assessment, Assessment.CONDITIONAL)

if __name__ == "__main__": unittest.main()
