import unittest
from pgi.analytic import PGIObserver


class Journal:
    def __init__(self): self.listeners=[]
    def add_listener(self, fn, replay_existing=False): self.listeners.append(fn)
    def remove_listener(self, fn):
        if fn in self.listeners: self.listeners.remove(fn); return True
        return False
    def verify(self): return True, 3

class Vault:
    def count(self): return 7

class MemoryIntegrity:
    def verify(self): return {"valid": True, "added": [], "removed": [], "changed": [], "pending": []}

class ImmuneMemory:
    def verify(self): return True, 2

class SIS:
    def status(self): return {"valid": True, "anchored_records": 2, "witness_enabled": False}

class Permissions:
    def snapshot(self): return {"read": True}

class Worker:
    def status(self): return {"running": False}

class Core:
    def __init__(self):
        self.journal=Journal(); self.memory=Vault(); self.memory_integrity=MemoryIntegrity()
        self.immune_memory=ImmuneMemory(); self.sis_integrity=SIS()
        self.permissions=Permissions(); self.immunity_worker=Worker()

class PGITests(unittest.TestCase):
    def test_observation_is_read_only_and_reports_sources(self):
        core=Core(); pgi=PGIObserver(core)
        snap=pgi.observe()
        self.assertEqual(snap["mode"], "READ_ONLY")
        self.assertEqual(snap["metrics"]["memory_vault.count"], 7)
        self.assertTrue(snap["metrics"]["sis_integrity.valid"])
        self.assertEqual(len(core.journal.listeners), 1)
        pgi.detach(); self.assertEqual(len(core.journal.listeners), 0)

    def test_gradients_require_two_observations(self):
        pgi=PGIObserver(Core())
        self.assertEqual(pgi.gradients()["status"], "UNKNOWN")
        pgi.observe(); pgi.observe()
        self.assertEqual(pgi.gradients()["status"], "AVAILABLE")
        self.assertIn("event_journal.count", [x["metric"] for x in pgi.gradients()["gradients"]])

    def test_event_listener_keeps_only_metadata(self):
        core = Core()
        pgi = PGIObserver(core)
        core.journal.listeners[0]({"event_id":"e1", "type":"x", "time":"t", "hash":"h", "payload":{"secret":"x"}})
        self.assertEqual(pgi.status()["captured_events"], 1)
        self.assertNotIn("payload", str(list(pgi._events)))
        pgi.detach()

if __name__ == "__main__": unittest.main()
