import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from pgi.shadow import PGIShadowSession

class FakeSymbiont:
    def __init__(self):
        self.calls = 0
        self.state = {
            "core": "test-core",
            "sss": {
                "journal": {"valid": True, "events": 12, "observer_error_count": 0},
                "immune_memory": {"enabled": True, "verified": True, "evidence_count": 5},
                "sis_integrity": {"enabled": True, "valid": True, "anchored_records": 5, "witness_enabled": False},
                "anchor_cross_check": {"valid": True, "checked": 5, "mismatches": 0},
                "evidence_count_mismatch": False,
            },
            "immunity_worker": {"running": True, "runs": 3, "last_error": None, "unread_alerts": 0},
            "permissions": {"secret": "must-not-be-copied"},
            "symbiont_id": "must-not-be-copied",
        }
    def status(self):
        self.calls += 1
        return self.state

class ShadowTests(unittest.TestCase):
    def test_capture_calls_status_once(self):
        sym = FakeSymbiont(); session = PGIShadowSession(sym, "fixture")
        obs = session.capture()
        self.assertEqual(sym.calls, 1)
        self.assertEqual(obs.data["journal"]["events"], 12)
    def test_only_allowlisted_fields_are_retained(self):
        session = PGIShadowSession(FakeSymbiont())
        data = session.capture().data
        self.assertNotIn("permissions", data)
        self.assertNotIn("symbiont_id", data)
        self.assertNotIn("secret", str(data))
    def test_report_is_memory_only(self):
        session = PGIShadowSession(FakeSymbiont())
        session.capture(); report = session.report()
        self.assertEqual(report["persistence"], "NONE")
        self.assertFalse(report["autonomous_actions"])
        self.assertEqual(report["observation_count"], 1)
    def test_no_capture_until_explicit_call(self):
        sym = FakeSymbiont(); session = PGIShadowSession(sym)
        self.assertEqual(sym.calls, 0)
        self.assertEqual(session.report()["observation_count"], 0)
    def test_clear_only_clears_session(self):
        sym = FakeSymbiont(); session = PGIShadowSession(sym)
        session.capture(); session.clear()
        self.assertEqual(session.report()["observation_count"], 0)
        self.assertEqual(sym.calls, 1)
    def test_missing_status_rejected(self):
        with self.assertRaises(TypeError): PGIShadowSession(object())
    def test_non_dict_status_rejected(self):
        class Bad:
            def status(self): return None
        with self.assertRaises(TypeError): PGIShadowSession(Bad()).capture()
    def test_observation_hash_stable_for_data(self):
        session = PGIShadowSession(FakeSymbiont())
        obs = session.capture()
        self.assertEqual(len(obs.content_hash), 64)

if __name__ == "__main__": unittest.main()
