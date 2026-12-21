import hashlib
from unittest.mock import patch

from core.continuity.anchor import AnchorPolicy, TrustedCheckpointAnchor
from core.continuity.checkpoint import ComponentHead, create_checkpoint
from core.continuity.startup_guard import evaluate_startup_checkpoint


class Owner:
    def node_id(self):
        return "sym-1"

    def sign(self, payload):
        return hashlib.sha256(payload + b"owner-test").hexdigest()

    def verify(self, payload, signature):
        return self.sign(payload) == signature


def setup_case(epoch=1, previous=None):
    owner = Owner()
    genesis = "0" * 64
    components = {name: ComponentHead(0, genesis) for name in (
        "event_journal", "continuity_ledger", "memory_integrity", "witness_registry"
    )}
    policy_hash = hashlib.sha256(b"policy").hexdigest()
    checkpoint = create_checkpoint(
        signer=owner, components=components, epoch=epoch,
        previous_checkpoint_hash=previous, network_policy_epoch=1,
        network_policy_hash=policy_hash, created_at=100 + epoch,
    )
    policy = AnchorPolicy("net-1", 1, policy_hash, 1, frozenset({"w-1"}))
    return owner, components, checkpoint, policy


def fake_anchor(cp):
    return TrustedCheckpointAnchor(
        "net-1", cp.symbiont_id, cp.epoch, cp.digest(),
        cp.previous_checkpoint_hash, cp.network_policy_epoch,
        cp.network_policy_hash, ("w-1",),
    )


def test_online_without_remote_checkpoint_fails_closed():
    owner, components, checkpoint, policy = setup_case()
    decision = evaluate_startup_checkpoint(
        local_checkpoint=checkpoint, current_components=components,
        owner_verifier=owner, policy=policy, witness_registry={},
        network_available=True,
    )
    assert decision.state == "WITNESS_UNAVAILABLE"
    assert not decision.allow_core_start


def test_remote_latest_checkpoint_match_allows_start():
    owner, components, checkpoint, policy = setup_case()
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(checkpoint)):
        decision = evaluate_startup_checkpoint(
            local_checkpoint=checkpoint, current_components=components,
            owner_verifier=owner, policy=policy, witness_registry={},
            remote_checkpoint=checkpoint, remote_attestations=[object()], network_available=True,
        )
    assert decision.state == "MATCH"
    assert decision.allow_core_start and decision.allow_critical_mutations


def test_older_local_checkpoint_is_rollback():
    owner, components, local, policy = setup_case(epoch=1)
    _, _, remote, _ = setup_case(epoch=2, previous=local.digest())
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(remote)):
        decision = evaluate_startup_checkpoint(
            local_checkpoint=local, current_components=components,
            owner_verifier=owner, policy=policy, witness_registry={},
            remote_checkpoint=remote, remote_attestations=[object()], network_available=True,
        )
    assert decision.state == "ROLLBACK_DETECTED"
    assert not decision.allow_core_start


def test_same_epoch_different_checkpoint_is_fork():
    owner, components, local, policy = setup_case(epoch=1)
    _, _, remote, _ = setup_case(epoch=1)
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(remote)):
        decision = evaluate_startup_checkpoint(
            local_checkpoint=local, current_components=components,
            owner_verifier=owner, policy=policy, witness_registry={},
            remote_checkpoint=remote, remote_attestations=[object()], network_available=True,
        )
    assert decision.state == "FORK_DETECTED"
    assert not decision.allow_core_start


def test_component_mismatch_requires_owner_recovery():
    owner, components, checkpoint, policy = setup_case()
    changed = dict(components)
    changed["event_journal"] = ComponentHead(1, hashlib.sha256(b"event").hexdigest())
    decision = evaluate_startup_checkpoint(
        local_checkpoint=checkpoint, current_components=changed,
        owner_verifier=owner, policy=policy, witness_registry={}, network_available=False,
    )
    assert decision.state == "CHECKPOINT_MISMATCH"
    assert decision.requires_owner_recovery
    assert not decision.allow_core_start


def test_invalid_owner_signature_requires_recovery():
    owner, components, checkpoint, policy = setup_case()
    bad = checkpoint.as_dict()
    bad["signature"] = "invalid"
    decision = evaluate_startup_checkpoint(
        local_checkpoint=bad, current_components=components,
        owner_verifier=owner, policy=policy, witness_registry={}, network_available=False,
    )
    assert decision.state == "RECOVERY_REQUIRED"
    assert decision.requires_owner_recovery


def test_offline_without_cached_anchor_fails_closed():
    owner, components, checkpoint, policy = setup_case()
    decision = evaluate_startup_checkpoint(
        local_checkpoint=checkpoint, current_components=components,
        owner_verifier=owner, policy=policy, witness_registry={}, network_available=False,
    )
    assert decision.state == "WITNESS_UNAVAILABLE"
    assert not decision.allow_core_start


def test_offline_cached_match_is_limited_and_not_freshness_confirmation():
    owner, components, checkpoint, policy = setup_case()
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(checkpoint)):
        decision = evaluate_startup_checkpoint(
            local_checkpoint=checkpoint, current_components=components,
            owner_verifier=owner, policy=policy, witness_registry={},
            cached_checkpoint=checkpoint, cached_attestations=[object()], network_available=False,
        )
    assert decision.state == "LIMITED_OFFLINE"
    assert decision.allow_core_start
    assert not decision.allow_critical_mutations
    assert not decision.allow_network_quorum_operations


def test_offline_cached_anchor_older_than_local_is_mismatch():
    owner, components, local, policy = setup_case(epoch=2, previous="1" * 64)
    _, _, cached, _ = setup_case(epoch=1)
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(cached)):
        decision = evaluate_startup_checkpoint(
            local_checkpoint=local, current_components=components,
            owner_verifier=owner, policy=policy, witness_registry={},
            cached_checkpoint=cached, cached_attestations=[object()], network_available=False,
        )
    assert decision.state == "CHECKPOINT_MISMATCH"
    assert not decision.allow_core_start
