import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pgi import SymbiontReadOnlyAdapter

class Journal:
    def verify(self): return True, 2
    def all_events(self): return [
        {"type": "security.permission.changed", "timestamp": "2026-12-01T00:00:00Z"},
        {"type": "memory.created", "timestamp": "2026-12-01T00:01:00Z"},
    ]
class Memory:
    def count(self): return 12
class Immune:
    def verify(self): return True, 3
class SIS:
    def status(self): return {"valid": True, "anchored_records": 3, "witness_enabled": False}
    def cross_check(self, immune): return {"valid": True, "anchors_checked": 3, "evidence_checked": 3, "mismatched": [], "anchors_without_evidence": [], "unanchored_evidence": []}
class Worker:
    def status(self): return {"running": False, "runs": 4, "last_run": None, "last_error": None, "unread_alerts": 0}
class Sym:
    journal, memory, immune_memory, sis_integrity, immunity_worker = Journal(), Memory(), Immune(), SIS(), Worker()

class AdapterTests(unittest.TestCase):
    def test_reads_real_interface_shape(self):
        out = SymbiontReadOnlyAdapter(Sym(), source_version="test-commit").snapshot()
        self.assertEqual(out["mode"], "READ_ONLY_SHADOW")
        self.assertEqual(out["observations"]["event_journal"]["verified_count"], 2)
        self.assertEqual(out["observations"]["memory_vault"]["record_count"], 12)
        self.assertEqual(out["observations"]["sis_cross_check"]["integrity"], "PASS")
    def test_missing_component_is_unknown_not_pass(self):
        class Empty: journal = memory = immune_memory = sis_integrity = immunity_worker = None
        out = SymbiontReadOnlyAdapter(Empty()).snapshot()
        self.assertEqual(out["components"]["sis_integrity"], "UNAVAILABLE")
        self.assertTrue(any("unavailable" in w for w in out["warnings"]))
    def test_journal_integrity_failure_is_deviation(self):
        class BrokenJournal:
            def verify(self): return False, 0
            def all_events(self): raise ValueError("corrupt")
        class Partial: journal=BrokenJournal(); memory=immune_memory=sis_integrity=immunity_worker=None
        out = SymbiontReadOnlyAdapter(Partial()).snapshot()
        self.assertEqual(out["observations"]["event_journal"]["integrity"], "DEVIATION")
    def test_no_mutating_methods_called(self):
        class GuardJournal(Journal):
            def append(self, *a, **k): raise AssertionError("must not append")
        class GuardSym(Sym): journal=GuardJournal()
        SymbiontReadOnlyAdapter(GuardSym()).snapshot()

if __name__ == "__main__": unittest.main()
