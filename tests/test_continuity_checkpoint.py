import pytest

from core.continuity.checkpoint import (
    CheckpointError,
    CheckpointForkError,
    CheckpointIntegrityError,
    CheckpointRollbackError,
    ComponentHead,
    compare_component_heads,
    compare_with_trusted_anchor,
    create_checkpoint,
    verify_checkpoint,
)
from tsk import TrustedSecurityKernel


GENESIS = "0" * 64
POLICY = "a" * 64


def heads(marker="1"):
    digest = marker * 64
    return {
        "event_journal": ComponentHead(3, digest),
        "continuity_ledger": ComponentHead(2, "2" * 64),
        "memory_integrity": ComponentHead(5, "3" * 64),
        "witness_registry": ComponentHead(1, "4" * 64),
    }


def make_checkpoint(tmp_path, *, marker="1", epoch=1, previous=None):
    signer = TrustedSecurityKernel(root=tmp_path / "tsk")
    checkpoint = create_checkpoint(
        signer=signer,
        components=heads(marker),
        epoch=epoch,
        previous_checkpoint_hash=previous,
        network_policy_epoch=7,
        network_policy_hash=POLICY,
        created_at=1_800_000_000,
        checkpoint_id=f"cp-{epoch}-{marker}",
    )
    return signer, checkpoint


def test_checkpoint_is_signed_by_stable_tsk_root_and_round_trips(tmp_path):
    signer, checkpoint = make_checkpoint(tmp_path)
    assert checkpoint.symbiont_id == signer.node_id()
    assert checkpoint.signer_id == signer.node_id()
    assert verify_checkpoint(checkpoint, signer)
    restored = type(checkpoint).from_dict(checkpoint.as_dict())
    assert restored.digest() == checkpoint.digest()
    assert verify_checkpoint(restored, signer)


def test_checkpoint_signature_covers_every_component_and_policy(tmp_path):
    signer, checkpoint = make_checkpoint(tmp_path)
    changed = checkpoint.as_dict()
    changed["components"]["memory_integrity"]["head_hash"] = "f" * 64
    with pytest.raises(CheckpointIntegrityError, match="signature invalid"):
        verify_checkpoint(changed, signer)

    changed = checkpoint.as_dict()
    changed["network_policy_epoch"] += 1
    with pytest.raises(CheckpointIntegrityError, match="signature invalid"):
        verify_checkpoint(changed, signer)


def test_component_comparison_reports_exact_mismatch(tmp_path):
    _, checkpoint = make_checkpoint(tmp_path)
    current = heads()
    current["memory_integrity"] = ComponentHead(6, "5" * 64)
    result = compare_component_heads(checkpoint, current)
    assert result["match"] is False
    assert list(result["mismatches"]) == ["memory_integrity"]


def test_independent_anchor_detects_local_rollback(tmp_path):
    signer, old = make_checkpoint(tmp_path, epoch=1)
    anchor = {"symbiont_id": signer.node_id(), "epoch": 2, "checkpoint_hash": "b" * 64}
    with pytest.raises(CheckpointRollbackError, match="older than independent anchor"):
        compare_with_trusted_anchor(old, anchor)


def test_same_epoch_different_checkpoint_is_a_fork(tmp_path):
    signer, local = make_checkpoint(tmp_path, marker="1", epoch=2, previous="9" * 64)
    _, other = make_checkpoint(tmp_path, marker="5", epoch=2, previous="9" * 64)
    anchor = {"symbiont_id": signer.node_id(), "epoch": 2, "checkpoint_hash": other.digest()}
    with pytest.raises(CheckpointForkError, match="checkpoint fork"):
        compare_with_trusted_anchor(local, anchor)


def test_matching_independent_anchor_is_accepted(tmp_path):
    signer, checkpoint = make_checkpoint(tmp_path)
    anchor = {
        "symbiont_id": signer.node_id(),
        "epoch": checkpoint.epoch,
        "checkpoint_hash": checkpoint.digest(),
    }
    assert compare_with_trusted_anchor(checkpoint, anchor) == "MATCH"


def test_local_ahead_of_anchor_is_not_claimed_as_confirmed(tmp_path):
    signer, checkpoint = make_checkpoint(tmp_path, epoch=2, previous="9" * 64)
    anchor = {"symbiont_id": signer.node_id(), "epoch": 1, "checkpoint_hash": "b" * 64}
    assert compare_with_trusted_anchor(checkpoint, anchor) == "LOCAL_AHEAD_UNANCHORED"


def test_invalid_component_sets_and_sequences_fail_closed(tmp_path):
    signer = TrustedSecurityKernel(root=tmp_path / "tsk")
    with pytest.raises(CheckpointError, match="component set"):
        create_checkpoint(
            signer=signer,
            components={"event_journal": ComponentHead(0, GENESIS)},
            epoch=1,
            previous_checkpoint_hash=None,
            network_policy_epoch=0,
            network_policy_hash=GENESIS,
        )
    with pytest.raises(CheckpointError, match="non-negative integer"):
        ComponentHead(True, GENESIS)


def test_anchor_for_another_symbiont_is_rejected(tmp_path):
    signer, checkpoint = make_checkpoint(tmp_path)
    anchor = {"symbiont_id": "SYM-other", "epoch": 1, "checkpoint_hash": checkpoint.digest()}
    with pytest.raises(CheckpointIntegrityError, match="another Symbiont"):
        compare_with_trusted_anchor(checkpoint, anchor)


def test_checkpoint_successor_requires_consecutive_signed_link(tmp_path):
    from core.continuity.checkpoint import verify_checkpoint_successor

    signer, first = make_checkpoint(tmp_path, epoch=1)
    second = create_checkpoint(
        signer=signer,
        components=heads("5"),
        epoch=2,
        previous_checkpoint_hash=first.digest(),
        network_policy_epoch=8,
        network_policy_hash="b" * 64,
        created_at=1_800_000_100,
        checkpoint_id="cp-2",
    )
    assert verify_checkpoint_successor(first, second, signer)

    broken = second.as_dict()
    broken["previous_checkpoint_hash"] = "c" * 64
    forged = type(second).from_dict({**broken, "signature": second.signature})
    with pytest.raises(CheckpointIntegrityError, match="signature invalid"):
        verify_checkpoint_successor(first, forged, signer)
