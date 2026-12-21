import hashlib
from unittest.mock import patch

from core.continuity.anchor import AnchorPolicy, TrustedCheckpointAnchor
from core.continuity.anchor_provider import AnchorEvidence, evaluate_startup_with_provider
from core.continuity.checkpoint import ComponentHead, create_checkpoint


class Owner:
    def node_id(self):
        return "sym-1"

    def sign(self, payload):
        return hashlib.sha256(payload + b"owner-test").hexdigest()

    def verify(self, payload, signature):
        return self.sign(payload) == signature


class Provider:
    def __init__(self, checkpoint, components, online=True):
        self.checkpoint = checkpoint
        self.components = components
        self.online = online
        self.policy_hash = hashlib.sha256(b"policy").hexdigest()
        self.policy = AnchorPolicy("net-1", 1, self.policy_hash, 1, frozenset({"w-1"}))
        self.live_calls = 0
        self.cached_calls = 0

    def load_local_checkpoint(self, symbiont_id):
        assert symbiont_id == "sym-1"
        return self.checkpoint

    def network_available(self):
        return self.online

    def fetch_latest_anchor(self, symbiont_id, network_id):
        self.live_calls += 1
        return AnchorEvidence(self.checkpoint, (object(),))

    def load_cached_anchor(self, symbiont_id, network_id):
        self.cached_calls += 1
        return AnchorEvidence(self.checkpoint, (object(),))

    def active_policy(self, network_id):
        return self.policy

    def witness_registry(self, network_id):
        return {}


def setup():
    owner = Owner()
    genesis = "0" * 64
    components = {name: ComponentHead(0, genesis) for name in (
        "event_journal", "continuity_ledger", "memory_integrity", "witness_registry"
    )}
    policy_hash = hashlib.sha256(b"policy").hexdigest()
    checkpoint = create_checkpoint(
        signer=owner, components=components, epoch=1,
        previous_checkpoint_hash=None, network_policy_epoch=1,
        network_policy_hash=policy_hash, created_at=101,
    )
    return owner, components, checkpoint


def fake_anchor(cp):
    return TrustedCheckpointAnchor(
        "net-1", cp.symbiont_id, cp.epoch, cp.digest(),
        cp.previous_checkpoint_hash, cp.network_policy_epoch,
        cp.network_policy_hash, ("w-1",),
    )


def run(provider, owner, components):
    return evaluate_startup_with_provider(
        provider=provider, symbiont_id="sym-1", network_id="net-1",
        current_components=components, owner_verifier=owner,
    )


def test_provider_live_evidence_is_passed_to_cryptographic_guard():
    owner, components, checkpoint = setup()
    provider = Provider(checkpoint, components)
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(checkpoint)):
        decision = run(provider, owner, components)
    assert decision.state == "MATCH"
    assert decision.allow_critical_mutations
    assert provider.live_calls == 1 and provider.cached_calls == 0


def test_provider_cached_evidence_only_allows_limited_offline():
    owner, components, checkpoint = setup()
    provider = Provider(checkpoint, components, online=False)
    with patch("core.continuity.startup_guard.verify_checkpoint_attestations", return_value=fake_anchor(checkpoint)):
        decision = run(provider, owner, components)
    assert decision.state == "LIMITED_OFFLINE"
    assert decision.allow_core_start
    assert not decision.allow_critical_mutations
    assert provider.live_calls == 0 and provider.cached_calls == 1


def test_missing_local_checkpoint_never_auto_enrolls():
    owner, components, checkpoint = setup()
    provider = Provider(checkpoint, components)
    provider.load_local_checkpoint = lambda _symbiont_id: None
    decision = run(provider, owner, components)
    assert decision.state == "ANCHOR_MISSING"
    assert decision.requires_owner_recovery
    assert provider.live_calls == 0


def test_provider_policy_network_mismatch_fails_closed():
    owner, components, checkpoint = setup()
    provider = Provider(checkpoint, components)
    provider.active_policy = lambda _network_id: AnchorPolicy(
        "other-network", 1, provider.policy_hash, 1, frozenset({"w-1"})
    )
    decision = run(provider, owner, components)
    assert decision.state == "WITNESS_UNAVAILABLE"
    assert not decision.allow_core_start


def test_provider_exception_fails_closed_without_false_success():
    owner, components, checkpoint = setup()
    provider = Provider(checkpoint, components)
    provider.network_available = lambda: (_ for _ in ()).throw(OSError("offline"))
    decision = run(provider, owner, components)
    assert decision.state == "WITNESS_UNAVAILABLE"
    assert not decision.allow_core_start


def test_malformed_provider_evidence_fails_closed():
    owner, components, checkpoint = setup()
    provider = Provider(checkpoint, components)
    provider.fetch_latest_anchor = lambda *_args: {"checkpoint": checkpoint}
    decision = run(provider, owner, components)
    assert decision.state == "WITNESS_UNAVAILABLE"
    assert not decision.allow_core_start
