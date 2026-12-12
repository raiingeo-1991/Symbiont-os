import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unittest
from pgi.reliability import Evaluation, Forecast, ReliabilityLedger

class ReliabilityLedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger = ReliabilityLedger()
        self.forecast = Forecast("f1", "s1", "component A may drift", "2026-12-09T10:00:00Z", "PT1H", ("ev1",), "commit-x")
        self.ledger.register(self.forecast)

    def test_new_forecast_is_pending(self):
        self.assertEqual(self.ledger.summary()["PENDING"], 1)

    def test_unverified_is_not_failure(self):
        self.ledger.evaluate(Evaluation("f1", "UNVERIFIED", "2026-12-09T11:00:00Z"))
        self.assertEqual(self.ledger.summary()["UNVERIFIED"], 1)
        self.assertEqual(self.ledger.summary()["NOT_CONFIRMED"], 0)

    def test_confirmed(self):
        self.ledger.evaluate(Evaluation("f1", "CONFIRMED", "2026-12-09T11:00:00Z", ("ev2",)))
        self.assertEqual(self.ledger.summary()["CONFIRMED"], 1)

    def test_invalid_outcome_rejected(self):
        with self.assertRaises(ValueError):
            self.ledger.evaluate(Evaluation("f1", "FAILED", "now"))

    def test_unknown_forecast_rejected(self):
        with self.assertRaises(KeyError):
            self.ledger.evaluate(Evaluation("missing", "UNVERIFIED", "now"))

    def test_duplicate_forecast_rejected(self):
        with self.assertRaises(ValueError):
            self.ledger.register(self.forecast)

    def test_evaluation_cannot_be_overwritten(self):
        self.ledger.evaluate(Evaluation("f1", "UNVERIFIED", "later"))
        with self.assertRaises(ValueError):
            self.ledger.evaluate(Evaluation("f1", "CONFIRMED", "later-again"))

    def test_hash_chain_verifies(self):
        self.ledger.evaluate(Evaluation("f1", "CONTRADICTORY", "later", rationale="conflicting evidence"))
        self.assertTrue(self.ledger.verify())

    def test_tampering_detected(self):
        self.ledger._entries[0] = self.ledger._entries[0].__class__(1, "FORECAST", {"tampered": True}, "GENESIS", "bad")
        self.assertFalse(self.ledger.verify())

if __name__ == "__main__":
    unittest.main()
