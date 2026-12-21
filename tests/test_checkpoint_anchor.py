import pytest

from core.continuity.anchor import (
    ANCHOR_EVENT_TYPE, ANCHOR_SCOPE, AnchorError, AnchorPolicy,
    TrustedCheckpointAnchor, WitnessUnavailableError,
    classify_local_checkpoint, verify_checkpoint_attestations,
)
from core.continuity.checkpoint import (
    ComponentHead, ContinuityCheckpoint, CheckpointForkError,
    CheckpointRollbackError, GENESIS_HASH,
)
from core.sss.witness_protocol import Attestation, WitnessKeyRecord


def checkpoint(epoch=2, previous="9" * 64, digest_tag="a"):
    return ContinuityCheckpoint(
        symbiont_id="sym-1", epoch=epoch, previous_checkpoint_hash=previous,
        components={name: ComponentHead(1, (digest_tag * 64)[:64]) for name in (
            "event_journal", "continuity_ledger", "memory_integrity", "witness_registry"
        )},
        network_policy_epoch=4, network_policy_hash="b" * 64,
        created_at=100, checkpoint_id=f"cp-{epoch}", signer_id="sym-1", signature="owner-signature",
    )


def att(witness_id, cp, nonce=None, verdict="ACCEPT", sequence=None, previous_hash=None):
    return Attestation(
        protocol_version="IH-WITNESS/1", network_id="net-1", witness_id=witness_id,
        subject_symbiont_id=cp.symbiont_id, event_id=cp.checkpoint_id,
        event_type=ANCHOR_EVENT_TYPE, evidence_digest=cp.digest(),
        sequence=cp.epoch if sequence is None else sequence,
        previous_hash=(cp.previous_checkpoint_hash or GENESIS_HASH) if previous_hash is None else previous_hash,
        scope=ANCHOR_SCOPE, verdict=verdict, issued_at=100, expires_at=200,
        nonce=nonce or (witness_id + "-nonce-123456"), key_id="key-1", signature="sig",
    )


def setup(monkeypatch):
    cp = checkpoint()
    registry = {}
    for wid in ("w1", "w2", "w3"):
        registry[(wid, "key-1")] = WitnessKeyRecord(
            witness_id=wid, network_id="net-1", key_id="key-1",
            public_key_pem=b"test-public-key", allowed_scopes=(ANCHOR_SCOPE,),
        )
    monkeypatch.setattr("core.continuity.anchor.verify_attestation", lambda *a, **k: True)
    policy = AnchorPolicy("net-1", 4, "b" * 64, 2, frozenset({"w1", "w2", "w3"}))
    return cp, registry, policy


def test_quorum_requires_distinct_witnesses(monkeypatch):
    cp, registry, policy = setup(monkeypatch)
    anchor = verify_checkpoint_attestations(cp, [att("w1", cp), att("w2", cp)], registry, policy)
    assert anchor.epoch == cp.epoch
    assert anchor.checkpoint_hash == cp.digest()
    assert anchor.witness_ids == ("w1", "w2")


def test_duplicate_witness_rejected(monkeypatch):
    cp, registry, policy = setup(monkeypatch)
    with pytest.raises(AnchorError, match="duplicate"):
        verify_checkpoint_attestations(cp, [att("w1", cp), att("w1", cp, nonce="different-nonce-123456")], registry, policy)


def test_below_quorum_is_unavailable(monkeypatch):
    cp, registry, policy = setup(monkeypatch)
    with pytest.raises(WitnessUnavailableError):
        verify_checkpoint_attestations(cp, [att("w1", cp)], registry, policy)


def test_reject_verdict_fails_closed(monkeypatch):
    cp, registry, policy = setup(monkeypatch)
    with pytest.raises(AnchorError, match="rejected"):
        verify_checkpoint_attestations(cp, [att("w1", cp, verdict="REJECT"), att("w2", cp)], registry, policy)


def test_wrong_scope_and_policy_fail(monkeypatch):
    cp, registry, policy = setup(monkeypatch)
    bad = Attestation(**{**att("w1", cp).__dict__, "scope": "other"})
    with pytest.raises(AnchorError, match="not a checkpoint"):
        verify_checkpoint_attestations(cp, [bad, att("w2", cp)], registry, policy)
    wrong_policy = AnchorPolicy("net-1", 5, "c" * 64, 2, frozenset({"w1", "w2"}))
    with pytest.raises(AnchorError, match="policy"):
        verify_checkpoint_attestations(cp, [att("w1", cp), att("w2", cp)], registry, wrong_policy)


def test_epoch_and_predecessor_are_bound(monkeypatch):
    cp, registry, policy = setup(monkeypatch)
    bad = att("w1", cp, sequence=cp.epoch + 1)
    with pytest.raises(AnchorError, match="epoch or predecessor"):
        verify_checkpoint_attestations(cp, [bad, att("w2", cp)], registry, policy)


def test_local_checkpoint_freshness_states():
    anchor = TrustedCheckpointAnchor("net-1", "sym-1", 4, "c" * 64, "d" * 64, 4, "b" * 64, ("w1", "w2"))
    assert classify_local_checkpoint(checkpoint(epoch=5, previous="d" * 64, digest_tag="c"), anchor) == "CHECKPOINT_MISMATCH"
    old = checkpoint(epoch=2, previous="e" * 64)
    with pytest.raises(CheckpointRollbackError):
        classify_local_checkpoint(old, anchor)


def test_same_epoch_different_digest_is_fork():
    anchor = TrustedCheckpointAnchor("net-1", "sym-1", 2, "f" * 64, "9" * 64, 4, "b" * 64, ("w1", "w2"))
    with pytest.raises(CheckpointForkError):
        classify_local_checkpoint(checkpoint(), anchor)


def test_exact_anchor_match():
    cp = checkpoint()
    anchor = TrustedCheckpointAnchor("net-1", cp.symbiont_id, cp.epoch, cp.digest(), cp.previous_checkpoint_hash, 4, "b" * 64, ("w1", "w2"))
    assert classify_local_checkpoint(cp, anchor) == "MATCH"
