"""P2P hardening found by the P2P drill: visible rejections, session deadline, per-source limit."""
import json
import socket
import struct
import threading
import time
from types import SimpleNamespace

import pytest

import symbiont_core as core
from p2p_context_helpers import build_network


class Node:
    def __init__(self):
        self.events = []
        self.peers = core.PeerDirectory()
        self.permissions = core.PermissionGate()
        self.identity = SimpleNamespace(id=lambda: "core-X", public_key=lambda: "pk")
        self.journal = SimpleNamespace(append=lambda t, p: self.events.append((t, p)))


def network(**env):
    node = Node()
    net = build_network(node)
    return net, node


def test_rejections_are_journaled_up_to_a_burst_then_counted():
    net, node = network()
    net._rejection_burst = 3
    for _ in range(5):
        net._note_rejection("bad_frame_size", ("10.0.0.9", 1))
    assert [t for t, _ in node.events] == ["security.p2p_rejected"] * 3
    assert node.events[0][1] == {"reason": "bad_frame_size", "channel": "tcp", "source": "10.0.0.9"}
    assert net.rejection_stats()["suppressed_in_window"] == {"bad_frame_size": 2}


def test_suppressed_counts_are_reported_in_the_next_window():
    net, node = network()
    net._rejection_burst = 1
    net._note_rejection("a", "h")
    net._note_rejection("a", "h")
    net._rejection_window["started"] -= net._rate_window_seconds + 1
    net._note_rejection("b", "h")
    assert node.events[-1][1]["suppressed_in_previous_window"] == {"a": 1}


def test_benign_disconnect_is_not_an_attack():
    assert core.P2PNetwork._reason_from_exception(ConnectionError("gone")) is None
    assert core.P2PNetwork._reason_from_exception(ValueError("TCP frame size out of range")) == "bad_frame_size"
    assert core.P2PNetwork._reason_from_exception(TimeoutError()) == "session_timeout"


def test_session_deadline_cuts_a_trickling_peer():
    server, client = socket.socketpair()
    body = json.dumps({"x": "y" * 32}).encode()
    data = struct.pack("!I", len(body)) + body

    def trickle():
        for i in range(len(data)):
            try:
                client.sendall(data[i:i + 1])
            except OSError:
                return
            time.sleep(0.2)

    threading.Thread(target=trickle, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        core.P2PNetwork._recv_tcp_frame(server, deadline=time.monotonic() + 1.0)
    assert time.monotonic() - started < 2.5
    server.close(); client.close()


def test_frames_without_deadline_still_work():
    server, client = socket.socketpair()
    body = json.dumps({"ok": True}).encode()
    client.sendall(struct.pack("!I", len(body)) + body)
    assert core.P2PNetwork._recv_tcp_frame(server) == {"ok": True}
    server.close(); client.close()


def test_one_address_cannot_take_every_slot():
    net, _ = network()
    net._per_source_limit = 4
    assert all(net._acquire_source(("10.0.0.5", i)) for i in range(4))
    assert net._acquire_source(("10.0.0.5", 9)) is False
    assert net._acquire_source(("10.0.0.6", 1)) is True   # another address is fine
    net._release_source(("10.0.0.5", 0))
    assert net._acquire_source(("10.0.0.5", 9)) is True
