import dataclasses
from types import SimpleNamespace

import pytest

import symbiont_core as core
from symbiont_core import P2PNetwork, P2PNetworkContext


class Recorder:
    """Pure fakes: there is no node/Core object anywhere in this context."""

    def __init__(self):
        self.events = []
        self.tsk = None
        self.peers = core.PeerDirectory()


def make_context(rec):
    return P2PNetworkContext(
        get_peers=lambda: rec.peers,
        get_tsk=lambda: rec.tsk,
        node_id=lambda: "core-1",
        node_public_key=lambda: "public-1",
        profile_name=lambda: "name",
        profile_role=lambda: "role",
        battery=lambda: 90.0,
        remember=lambda *args, **kwargs: "memory-id",
        append_event=lambda event_type, payload: rec.events.append((event_type, payload)),
        check_permission=lambda name: False,
        handle_quest=lambda request: {"status": "QUEUED"},
        receive_payment=lambda *args, **kwargs: False,
    )


def test_p2p_network_rejects_non_context():
    with pytest.raises(TypeError):
        P2PNetwork(SimpleNamespace(peers=core.PeerDirectory()))


def test_p2p_network_context_is_immutable():
    context = make_context(Recorder())
    with pytest.raises(dataclasses.FrozenInstanceError):
        context.node_id = lambda: "other"


def test_p2p_network_has_no_core_reference_and_uses_context():
    rec = Recorder()
    context = make_context(rec)
    network = P2PNetwork(context)

    assert not hasattr(network, "node")
    assert network.context is context

    network._deny_start("policy denied")
    assert rec.events == [("security.p2p_start_blocked", {"reason": "policy denied"})]


def test_tsk_is_read_late_through_context():
    rec = Recorder()
    network = P2PNetwork(make_context(rec))
    peer = SimpleNamespace(public_key="core-key")
    signer = {"node_id": "n", "public_key_fingerprint": "f"}

    # no TSK yet: binding must fail closed
    assert network._scp1_binding_matches("core-2", peer, signer) is False

    rec.tsk = object()  # replaced after construction: the context must see it
    assert network.context.get_tsk() is rec.tsk


def test_symbiont_wires_p2p_with_late_bound_context(tmp_path):
    sym = core.Symbiont(root=tmp_path / "runtime", show_recovery_phrase=False)
    assert not hasattr(sym.p2p, "node")
    assert isinstance(sym.p2p.context, P2PNetworkContext)
    assert sym.p2p.context.node_id() == sym.identity.id()
    assert sym.p2p.context.get_peers() is sym.peers

    sentinel = object()
    sym.tsk = sentinel
    assert sym.p2p.context.get_tsk() is sentinel

    sym.quests = SimpleNamespace(handle_incoming=lambda request: {"status": "STUB", "req": request})
    assert sym.p2p.context.handle_quest({"a": 1}) == {"status": "STUB", "req": {"a": 1}}
