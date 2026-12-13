import symbiont_core as core
from p2p_context_helpers import build_network

from core.node_identity import NodeIdentity
from core.crypto_protocol import SCP1, SCPReplayGuard
from core.scp1_zerotrust import SCP1ZeroTrust


class FakeCoreIdentity:
    def id(self):
        return "local-core-id"

    def public_key(self):
        return "local-core-public-key"


class FakeNode:
    def __init__(self):
        self.identity = FakeCoreIdentity()
        self.peers = core.PeerDirectory()


def make_network(tmp_path):
    local = NodeIdentity(tmp_path / "local-node.json")
    network = build_network(
        FakeNode(),
        scp_identity=local,
    )
    network.scp1 = SCP1ZeroTrust(
        trusted_nodes=[],
        replay_guard=SCPReplayGuard(tmp_path / "replay.json"),
    )
    return network, local


def make_beacon(identity, *, nonce="beacon-nonce", timestamp=None):
    payload = {
        "core_id": "remote-core-id",
        "core_public_key": "remote-core-public-key",
        "name": "Remote",
        "role": "ANALYST",
        "tcp_port": 12345,
        "battery": None,
    }

    packet = SCP1.build_payload(
        node_id=identity.node_id,
        public_key=identity.public_key,
        payload=payload,
        nonce=nonce,
        timestamp=timestamp,
        capability="network.discovery",
        message_type="BEACON",
    )
    return {"scp1": SCP1.sign(identity.private_key, packet)}


def test_valid_beacon_is_authenticated(tmp_path):
    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")

    result = network._verify_beacon_wire(make_beacon(remote))

    assert result is not None
    payload, node_id = result
    assert payload["core_id"] == "remote-core-id"
    assert node_id == remote.node_id


def test_legacy_beacon_is_rejected(tmp_path):
    network, _ = make_network(tmp_path)

    legacy = {
        "type": "BEACON",
        "symbiont_id": "forged-core-id",
        "public_key": "forged-key",
        "signature": "a" * 64,
    }

    assert network._verify_beacon_wire(legacy) is None


def test_modified_payload_is_rejected(tmp_path):
    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")
    wire = make_beacon(remote)
    wire["scp1"]["payload"]["core_id"] = "forged-core-id"

    assert network._verify_beacon_wire(wire) is None


def test_invalid_signature_is_rejected(tmp_path):
    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")
    wire = make_beacon(remote)
    wire["scp1"]["signature"] = "invalid"

    assert network._verify_beacon_wire(wire) is None


def test_mismatched_node_id_is_rejected(tmp_path):
    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")
    wire = make_beacon(remote)
    wire["scp1"]["node_id"] = "SYM-forged"

    assert network._verify_beacon_wire(wire) is None


def test_expired_beacon_is_rejected(tmp_path):
    import time

    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")
    wire = make_beacon(
        remote,
        timestamp=int(time.time()) - 1000,
    )

    assert network._verify_beacon_wire(wire) is None


def test_replayed_packet_is_rejected_but_next_beacon_is_allowed(tmp_path):
    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")

    first = make_beacon(remote, nonce="first")
    second = make_beacon(remote, nonce="second")

    assert network._verify_beacon_wire(first) is not None
    assert network._verify_beacon_wire(first) is None
    assert network._verify_beacon_wire(second) is not None


def test_discovery_does_not_grant_trust(tmp_path):
    network, _ = make_network(tmp_path)
    remote = NodeIdentity(tmp_path / "remote-node.json")

    result = network._verify_beacon_wire(make_beacon(remote))

    assert result is not None
    assert network.scp1.is_trusted(remote.node_id) is False


# ------------------------------------------------- beacon cannot hijack a trusted peer

class TrustOnly:
    """PeerSecurity stand-in: exactly one (core_id, node_id) pair is trusted."""

    def __init__(self, core_id, node_id):
        self.pair = (core_id, node_id)

    def is_trusted(self, core_id, node_id):
        return (core_id, node_id) == self.pair

    def register_trusted(self, core_id, node_id, node_fingerprint):
        return self.is_trusted(core_id, node_id)


def accept(network, identity, nonce, host):
    from types import SimpleNamespace
    network.node.memory = SimpleNamespace(remember=lambda *a, **k: None)
    network.node.journal = SimpleNamespace(append=lambda *a, **k: None)
    return network._accept_beacon(make_beacon(identity, nonce=nonce), (host, 40000))


def test_spoofed_beacon_cannot_replace_trusted_device(tmp_path):
    network, _ = make_network(tmp_path)
    owner_device = NodeIdentity(tmp_path / "owner.json")
    attacker = NodeIdentity(tmp_path / "attacker.json")
    assert accept(network, owner_device, "a", "192.168.1.10")
    network.peer_security = TrustOnly("remote-core-id", owner_device.node_id)

    assert not accept(network, attacker, "b", "192.168.1.66")

    peer = network.context.get_peers().get("remote-core-id")
    assert peer.node_id == owner_device.node_id
    assert peer.address == "192.168.1.10"


def test_trusted_device_may_change_its_address(tmp_path):
    network, _ = make_network(tmp_path)
    owner_device = NodeIdentity(tmp_path / "owner.json")
    assert accept(network, owner_device, "a", "192.168.1.10")
    network.peer_security = TrustOnly("remote-core-id", owner_device.node_id)

    assert accept(network, owner_device, "b", "192.168.1.11")
    assert network.context.get_peers().get("remote-core-id").address == "192.168.1.11"


def test_untrusted_entry_can_still_be_reclaimed(tmp_path):
    """A squatter that got there first must not lock the real device out."""
    network, _ = make_network(tmp_path)
    squatter = NodeIdentity(tmp_path / "squatter.json")
    real = NodeIdentity(tmp_path / "real.json")
    network.peer_security = TrustOnly("someone-else", "nobody")
    assert accept(network, squatter, "a", "192.168.1.66")
    assert accept(network, real, "b", "192.168.1.10")
    assert network.context.get_peers().get("remote-core-id").node_id == real.node_id


def test_trust_check_error_keeps_existing_entry(tmp_path):
    network, _ = make_network(tmp_path)
    owner_device = NodeIdentity(tmp_path / "owner.json")
    attacker = NodeIdentity(tmp_path / "attacker.json")
    assert accept(network, owner_device, "a", "192.168.1.10")

    class Broken:
        def is_trusted(self, *a):
            raise RuntimeError("tsk unavailable")

        def register_trusted(self, *a):
            return False

    network.peer_security = Broken()
    assert not accept(network, attacker, "b", "192.168.1.66")
    assert network.context.get_peers().get("remote-core-id").node_id == owner_device.node_id


def test_peer_directory_is_bounded():
    directory = core.PeerDirectory()
    for i in range(directory.MAX_PEERS):
        assert directory.upsert(f"core-{i}", "pk", "10.0.0.1", 1)
    assert not directory.upsert("one-too-many", "pk", "10.0.0.1", 1)
    assert directory.upsert("core-0", "pk", "10.0.0.2", 1)      # known peer still updates
    assert len(directory.list_all()) == directory.MAX_PEERS


def test_full_directory_drops_stale_entries_for_new_peers():
    directory = core.PeerDirectory()
    for i in range(directory.MAX_PEERS):
        directory.upsert(f"core-{i}", "pk", "10.0.0.1", 1)
    directory.peers["core-0"].last_seen -= directory.STALE_AFTER + 1
    assert directory.upsert("newcomer", "pk", "10.0.0.1", 1)
    assert directory.get("core-0") is None
