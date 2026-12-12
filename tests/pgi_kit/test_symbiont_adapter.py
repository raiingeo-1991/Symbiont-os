from datetime import datetime, timezone, timedelta

from pgi.analytic import PotentialBoundary, SymbiontPGIAdapter


class FakeJournal:
    def __init__(self):
        self.listeners = []

    def add_listener(self, listener, replay_existing=False):
        self.listeners.append(listener)
        return listener

    def remove_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)
            return True
        return False

    def verify(self):
        return True, 4


class FakeVault:
    def count(self):
        return 12


class FakeMemoryIntegrity:
    def verify(self):
        return {"valid": True, "added": [], "removed": [], "changed": [], "pending": []}


class FakeImmuneMemory:
    def verify(self):
        return True, 3


class FakeSIS:
    def status(self):
        return {"valid": True, "anchored_records": 3, "witness_enabled": False}


class FakePermissions:
    def snapshot(self):
        return {"file_write": False}


class FakeWorker:
    def status(self):
        return {"running": False, "runs": 0}


class FakeSymbiont:
    version = "test"

    def __init__(self):
        self.journal = FakeJournal()
        self.memory = FakeVault()
        self.memory_integrity = FakeMemoryIntegrity()
        self.immune_memory = FakeImmuneMemory()
        self.sis_integrity = FakeSIS()
        self.permissions = FakePermissions()
        self.immunity_worker = FakeWorker()


def test_adapter_collects_read_only_observation():
    core = FakeSymbiont()
    adapter = SymbiontPGIAdapter(core)
    result = adapter.observe()
    assert result["mode"] == "READ_ONLY"
    assert result["metrics"]["memory_vault.count"] == 12
    assert result["metrics"]["memory_integrity.valid"] is True
    assert result["metrics"]["sis_integrity.witness_enabled"] is False
    assert adapter.status()["pgi"]["automatic_execution"] is False
    adapter.close()
    assert adapter.status()["closed"] is True
    assert core.journal.listeners == []


def test_no_declared_boundaries_means_no_automatic_cross_comparison():
    adapter = SymbiontPGIAdapter(FakeSymbiont())
    result = adapter.observe_and_analyze()
    assert result["registered_boundary_count"] == 0
    assert result["analyses"] == {}
    assert result["execution_permitted"] is False
    adapter.close()


def test_explicit_same_unit_boundary_is_analyzed():
    boundary = PotentialBoundary(
        boundary_id="TEST-B01",
        source_metric="state.left",
        target_metric="state.right",
        unit="normalized_state",
        threshold=0.2,
    )
    adapter = SymbiontPGIAdapter(FakeSymbiont(), boundaries=[boundary])
    now = datetime.now(timezone.utc)
    first = {"observed_at": (now - timedelta(seconds=5)).isoformat(),
             "metrics": {"state.left": 0.1, "state.right": 0.1}}
    second = {"observed_at": now.isoformat(),
              "metrics": {"state.left": 0.1, "state.right": 0.8}}
    adapter.observer._history.extend([first, second])
    result = adapter.analyze("TEST-B01")
    finding = result["mechanisms"]["step_potential"]["findings"][0]
    assert finding["classification"] == "DEVIATION"
    assert result["execution_permitted"] is False
    adapter.close()


def test_adapter_exposes_provenance_verification():
    from pgi.analytic.provenance import payload_digest
    from pgi.analytic.symbiont_adapter import SymbiontPGIAdapter

    class DummySymbiont:
        event_journal = None
        memory_vault = None
        memory_integrity = None
        immune_memory = None
        sis_integrity = None
        permission_gate = None
        immunity_worker = None

    adapter = SymbiontPGIAdapter(DummySymbiont())
    payload = {"kind": "test"}
    result = adapter.verify_evidence_provenance({
        "evidence_id": "e1", "source": "test", "source_record_id": "r1",
        "payload": payload, "content_hash": payload_digest(payload),
    })
    assert result["status"] == "CONTENT_HASH_MATCHED_ANCHOR_UNVERIFIED"
    adapter.close()
    assert adapter.status()["closed"] is True
