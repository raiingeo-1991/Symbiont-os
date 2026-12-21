import hashlib
from pathlib import Path

import pytest

from core.continuity.checkpoint_collector import (
    CheckpointCollectionError, collect_component_heads, create_verified_checkpoint,
)


def h(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Journal:
    GENESIS_HASH = "0" * 64
    def __init__(self): self.events = [{"hash": h("event-1")}]
    def verify(self): return True, len(self.events)
    def all_events(self): return list(self.events)


class Anchor:
    sequence = 2
    head_hash = h("ledger-2")


class Ledger:
    def verify(self): return True
    def witness_status(self): return {"enabled": True, "valid": True}
    def head_anchor(self): return Anchor()


class Memory:
    GENESIS = "0" * 64
    def __init__(self, tmp):
        self.manifest_path = tmp / "manifest.json"
        self.seal_path = tmp / "manifest.seal"
        self.manifest_path.write_text("{}")
        self.seal_path.write_text("sealed")
    def assert_valid(self): return {"valid": True, "seal": {"status": "SEALED"}}
    def _read_ledger(self): return [{"hash": h("memory-ledger-1")}]


class TSK:
    def verify_state(self): return True
    def get_witness_registry_head(self): return {"sequence": 3, "head_hash": h("registry-3")}
    def node_id(self): return "symbiont-test"
    def sign(self, data): return "test-signature"


def test_collects_all_four_verified_heads(tmp_path):
    heads = collect_component_heads(event_journal=Journal(), continuity_ledger=Ledger(),
                                    memory_integrity=Memory(tmp_path), tsk=TSK())
    assert set(heads) == {"event_journal", "continuity_ledger", "memory_integrity", "witness_registry"}
    assert heads["event_journal"].sequence == 1
    assert heads["continuity_ledger"].sequence == 2
    assert heads["memory_integrity"].sequence == 1
    assert heads["witness_registry"].sequence == 3


def test_fails_closed_when_any_component_is_missing():
    with pytest.raises(CheckpointCollectionError):
        collect_component_heads(event_journal=None, continuity_ledger=Ledger(),
                                memory_integrity=object(), tsk=TSK())


def test_fails_closed_on_journal_integrity_failure(tmp_path):
    class BadJournal(Journal):
        def verify(self): return False, 0
    with pytest.raises(CheckpointCollectionError):
        collect_component_heads(event_journal=BadJournal(), continuity_ledger=Ledger(),
                                memory_integrity=Memory(tmp_path), tsk=TSK())


def test_fails_closed_on_witness_mismatch(tmp_path):
    class BadLedger(Ledger):
        def witness_status(self): return {"enabled": True, "valid": False}
    with pytest.raises(CheckpointCollectionError):
        collect_component_heads(event_journal=Journal(), continuity_ledger=BadLedger(),
                                memory_integrity=Memory(tmp_path), tsk=TSK())


def test_fails_closed_when_memory_is_not_sealed(tmp_path):
    class BadMemory(Memory):
        def assert_valid(self): return {"valid": False, "seal": {"status": "BROKEN"}}
    with pytest.raises(CheckpointCollectionError):
        collect_component_heads(event_journal=Journal(), continuity_ledger=Ledger(),
                                memory_integrity=BadMemory(tmp_path), tsk=TSK())


def test_fails_closed_when_tsk_signature_is_invalid(tmp_path):
    class BadTSK(TSK):
        def verify_state(self): return False
    with pytest.raises(CheckpointCollectionError):
        collect_component_heads(event_journal=Journal(), continuity_ledger=Ledger(),
                                memory_integrity=Memory(tmp_path), tsk=BadTSK())
