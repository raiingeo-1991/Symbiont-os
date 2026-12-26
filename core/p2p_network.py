"""Peers and P2P network (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from core.constants import (
    CURRENCY, P2P_BROADCAST_INTERVAL, P2P_PEER_TIMEOUT, P2P_TCP_PORT, P2P_UDP_PORT,
)
from core.utils import broadcast_targets, canonical_json, terminal_safe, unix_time
from core.provenance import PEER, UNKNOWN, acting_as
from core.doors import HOME, INTERNET, is_home_address

try:
    from core.crypto_protocol import SCP1
except Exception:
    SCP1 = None

try:
    from core.node_handshake import NodeHandshake
except Exception:
    NodeHandshake = None

try:
    from core.scp1_zerotrust import get_scp1_zerotrust
except Exception:
    get_scp1_zerotrust = None

try:
    from core.peer_security import get_peer_security
except Exception:
    get_peer_security = None


@dataclass
class Peer:
    peer_id: str
    public_key: str
    address: str
    tcp_port: int
    last_seen: float
    name: str = "?"
    role: str = "?"
    node_id: str = ""
    node_public_key_fingerprint: str = ""


NEW_DEVICES_A_DAY = 10  # столько новых устройств Сим запоминает и называет за сутки; каталог сети от этого не зависит
NAME_LENGTH = 40
PAUSE = 0.5             # секунд до новой попытки, если сокет отказал


class PeerDirectory:
    def __init__(self):
        self.lock = threading.RLock()
        self.peers: Dict[str, Peer] = {}

    # Маяки может рассылать любой узел в сети: каталог не растёт бесконечно.
    MAX_PEERS = 256
    STALE_AFTER = 3600.0

    def upsert(
        self, peer_id, public_key, address, tcp_port,
        name="?", role="?", node_id=None,
        node_public_key_fingerprint=None,
    ):
        """Добавить или обновить устройство. False — каталог полон."""
        with self.lock:
            previous = self.peers.get(peer_id)
            if previous is None and len(self.peers) >= self.MAX_PEERS:
                cutoff = unix_time() - self.STALE_AFTER
                for stale_id in [pid for pid, p in self.peers.items() if p.last_seen < cutoff]:
                    self.peers.pop(stale_id, None)
                if len(self.peers) >= self.MAX_PEERS:
                    return False
            if node_id is None:
                node_id = previous.node_id if previous else ""
            if node_public_key_fingerprint is None:
                node_public_key_fingerprint = (
                    previous.node_public_key_fingerprint if previous else ""
                )

            self.peers[peer_id] = Peer(
                peer_id,
                public_key,
                address,
                int(tcp_port),
                unix_time(),
                name,
                role,
                str(node_id or ""),
                str(node_public_key_fingerprint or ""),
            )
            return True

    def alive(self, max_age=P2P_PEER_TIMEOUT):
        cutoff = unix_time() - max_age
        with self.lock: return [p for p in self.peers.values() if p.last_seen >= cutoff]

    def get(self, peer_id):
        with self.lock: return self.peers.get(peer_id)

    def list_all(self):
        with self.lock: return list(self.peers.values())


# ============================================================
# P2P NETWORK
# ============================================================

@dataclass(frozen=True)
class P2PNetworkContext:
    """Narrow operation boundary exposed to P2PNetwork (no Core reference).

    Every field is a callable evaluated at use time, so objects that may be
    replaced after construction (TSK, peers, permissions, quests) keep their
    previous late-binding behaviour.
    """

    get_peers: Callable[[], Any]
    get_tsk: Callable[[], Any]
    node_id: Callable[[], str]
    node_public_key: Callable[[], Any]
    profile_name: Callable[[], str]
    profile_role: Callable[[], str]
    battery: Callable[[], Optional[float]]
    remember: Callable[..., Any]
    append_event: Callable[[str, Dict[str, Any]], Any]
    check_permission: Callable[[str], bool]
    handle_quest: Callable[[Dict[str, Any]], Any]
    receive_payment: Callable[..., Any]


class P2PNetwork:
    def __init__(
        self,
        context: P2PNetworkContext,
        udp_port=P2P_UDP_PORT,
        tcp_port=P2P_TCP_PORT,
        scp_identity=None,
    ):
        if not isinstance(context, P2PNetworkContext):
            raise TypeError("P2PNetwork requires P2PNetworkContext")
        self.context = context
        self.udp_port = udp_port
        self.tcp_port = tcp_port
        # "" listens on every interface (the network default). The fault drill
        # sets 127.0.0.1 so its attack targets are never reachable from outside.
        self.bind_host = os.getenv("SYMBIONT_P2P_BIND", "")
        # Door map (owner's decision): by default only home-network addresses
        # may even start talking. "internet" is an explicit owner choice for
        # when relays exist. Anything else is treated as "home" (fail closed).
        scope = os.getenv("SYMBIONT_P2P_SCOPE", HOME).strip().lower()
        self.scope = INTERNET if scope == INTERNET else HOME
        # Canary watch (core/canaries.py), set by the Core when SIS is up.
        self.canary_watch = None
        # Temporary immune blocks: host -> monotonic deadline (level-1 reflex).
        self._immune_blocks = {}
        self._immune_blocks_lock = threading.RLock()
        self.running = False
        self._lifecycle_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._threads = set()
        self._sockets = set()

        # SCP-1 identity is owned by the Symbiont root and injected into P2P.
        self.scp_identity = scp_identity

        trusted_raw = os.getenv(
            "SYMBIONT_SCP1_TRUSTED_NODES",
            "",
        )

        trusted_nodes = [
            item.strip()
            for item in trusted_raw.split(",")
            if item.strip()
        ]

        self._scp1_env_trusted_nodes = set(trusted_nodes)
        self.scp1 = (
            get_scp1_zerotrust(
                trusted_nodes=trusted_nodes
            )
            if get_scp1_zerotrust is not None
            else None
        )
        self._managed_scp1 = self.scp1
        self.peer_security = (
            get_peer_security(
                self.context.get_peers(),
                self.scp1,
                tsk=self.context.get_tsk(),
            )
            if get_peer_security is not None and self.scp1 is not None
            else None
        )
        self._sync_scp1_trust()

        # SCP-1 P2P transport remains opt-in for now.
        self.scp1_enabled = (
            os.getenv(
                "SYMBIONT_SCP1_P2P",
                "0",
            )
            .strip()
            .lower()
            in {"1", "true", "yes", "on"}
        )

        self._beacon_seen = {}
        self._beacon_seen_lock = threading.RLock()
        self._source_rate = {}
        self._source_rate_lock = threading.RLock()
        self._source_rate_max_entries = 2048
        self._tcp_slots = threading.BoundedSemaphore(
            max(1, int(os.getenv("SYMBIONT_P2P_MAX_CONNECTIONS", "32")))
        )
        self._tcp_rate_limit = max(1, int(os.getenv("SYMBIONT_P2P_TCP_RATE", "12")))
        self._udp_rate_limit = max(1, int(os.getenv("SYMBIONT_P2P_UDP_RATE", "60")))
        self._rate_window_seconds = 60.0
        # Whole-session deadline: a per-read timeout alone lets a peer that
        # trickles one byte at a time hold a slot forever (found by the P2P drill).
        self._tcp_session_seconds = max(
            1.0, float(os.getenv("SYMBIONT_P2P_SESSION_SECONDS", "12"))
        )
        # One address may not take every slot (found by the P2P drill).
        self._per_source_limit = max(1, int(os.getenv("SYMBIONT_P2P_PER_SOURCE", "4")))
        self._source_active = {}
        self._source_active_lock = threading.RLock()
        # Rejections are made visible to the immune system, but bounded so an
        # attacker cannot flood the journal: a burst per window, then a count.
        self._rejection_burst = max(1, int(os.getenv("SYMBIONT_P2P_REJECTION_EVENTS", "20")))
        self._rejection_window = {"started": 0.0, "logged": 0, "suppressed": {}}
        self._rejection_lock = threading.RLock()
        self._met = deque()                 # когда в память записаны новые устройства
        self.security_startup_guard = None

    def _canary_hit(self, data, where, direction):
        watch = self.canary_watch
        if watch is None:
            return False
        try:
            return bool(watch.check(data, where, direction))
        except Exception:
            return direction == "out"           # не проверили — наружу не отпускаем

    def block_source(self, host, seconds):
        """Temporarily refuse one address (immune reflex). Never this device."""
        host = str(host or "").strip()
        if not host or host.startswith("127.") or host in ("::1", "localhost"):
            return False
        seconds = max(1, min(int(seconds), 3600))
        with self._immune_blocks_lock:
            self._immune_blocks[host] = time.monotonic() + seconds
            if len(self._immune_blocks) > 4096:
                now = time.monotonic()
                for key in [k for k, until in self._immune_blocks.items() if until <= now]:
                    self._immune_blocks.pop(key, None)
        return True

    def unblock_source(self, host):
        with self._immune_blocks_lock:
            return self._immune_blocks.pop(str(host), None) is not None

    def blocked_sources(self):
        now = time.monotonic()
        with self._immune_blocks_lock:
            return {h: round(until - now) for h, until in self._immune_blocks.items() if until > now}

    def _source_in_scope(self, address, channel="tcp"):
        """Home scope and immune blocks: refuse before any parsing."""
        host = address[0] if isinstance(address, tuple) else address
        with self._immune_blocks_lock:
            until = self._immune_blocks.get(str(host))
        if until is not None:
            if until > time.monotonic():
                self._note_rejection("immune_block", address, channel=channel)
                return False
            with self._immune_blocks_lock:
                self._immune_blocks.pop(str(host), None)
        if self.scope == INTERNET:
            return True
        if is_home_address(host):
            return True
        self._note_rejection("outside_home_network", address, channel=channel)
        return False

    def _allow_source(self, address, channel="tcp"):
        """Bound unauthenticated work per source before protocol parsing."""
        host = str(address[0] if isinstance(address, tuple) else address or "unknown")
        limit = self._udp_rate_limit if channel == "udp" else self._tcp_rate_limit
        now = time.monotonic()
        key = (channel, host)
        with self._source_rate_lock:
            cutoff = now - self._rate_window_seconds
            hits = self._source_rate.get(key)
            if hits is None:
                # Never grow beyond the hard cap. Reclaim expired entries when
                # a new source needs a slot; unknown sources fail closed if full.
                if len(self._source_rate) >= self._source_rate_max_entries:
                    stale = [
                        stale_key for stale_key, values in self._source_rate.items()
                        if not values or values[-1] <= cutoff
                    ]
                    for stale_key in stale:
                        self._source_rate.pop(stale_key, None)
                if len(self._source_rate) >= self._source_rate_max_entries:
                    return False
                hits = deque()
                self._source_rate[key] = hits

            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def _note_rejection(self, reason, address=None, channel="tcp"):
        """Leave a trace of a refused connection for the immune system.

        At most ``_rejection_burst`` events per minute are written one by one;
        beyond that, refusals are only counted and reported with the next event.
        """
        host = str(address[0] if isinstance(address, tuple) else address or "unknown")
        now = time.monotonic()
        with self._rejection_lock:
            window = self._rejection_window
            if now - window["started"] >= self._rate_window_seconds:
                suppressed = window["suppressed"]
                window.update(started=now, logged=0, suppressed={})
            else:
                suppressed = None
            if window["logged"] >= self._rejection_burst:
                window["suppressed"][reason] = window["suppressed"].get(reason, 0) + 1
                return False
            window["logged"] += 1
        payload = {"reason": str(reason), "channel": channel, "source": host}
        if suppressed:
            payload["suppressed_in_previous_window"] = dict(suppressed)
        try:
            self.context.append_event("security.p2p_rejected", payload)
        except Exception:
            return False
        return True

    def rejection_stats(self):
        with self._rejection_lock:
            return {
                "logged_in_window": self._rejection_window["logged"],
                "suppressed_in_window": dict(self._rejection_window["suppressed"]),
            }

    def _acquire_source(self, address):
        host = str(address[0] if isinstance(address, tuple) else address or "unknown")
        with self._source_active_lock:
            active = self._source_active.get(host, 0)
            if active >= self._per_source_limit:
                return False
            self._source_active[host] = active + 1
            return True

    def _release_source(self, address):
        host = str(address[0] if isinstance(address, tuple) else address or "unknown")
        with self._source_active_lock:
            active = self._source_active.get(host, 0) - 1
            if active > 0:
                self._source_active[host] = active
            else:
                self._source_active.pop(host, None)

    @staticmethod
    def _reason_from_exception(exc):
        if isinstance(exc, (socket.timeout, TimeoutError)):
            return "session_timeout"
        if isinstance(exc, ConnectionError):
            return None  # the peer simply went away: not an attack
        if isinstance(exc, json.JSONDecodeError) or isinstance(exc, UnicodeDecodeError):
            return "malformed_json"
        if isinstance(exc, ValueError):
            text = str(exc)
            if "frame size" in text:
                return "bad_frame_size"
            if "JSON object" in text:
                return "frame_not_object"
            return "malformed_frame"
        return "handler_error:" + type(exc).__name__

    def _sync_scp1_trust(self):
        """Synchronize ENV trust and strictly validated TSK-derived trust."""
        if self.scp1 is None:
            return False

        # An explicitly injected adapter is externally managed.
        if self.scp1 is not self._managed_scp1:
            return False

        trusted_nodes = set(self._scp1_env_trusted_nodes)

        # TSK trust alone is insufficient. Each discovered peer must pass
        # PeerSecurity's CoreNodeBinding and trust-graph checks.
        if self.peer_security is not None:
            try:
                for peer in self.context.get_peers().list_all():
                    node_id = str(getattr(peer, "node_id", ""))
                    node_fingerprint = str(
                        getattr(peer, "node_public_key_fingerprint", "")
                    )
                    if not node_id or not node_fingerprint:
                        continue

                    if self.peer_security.register_trusted(
                        peer.peer_id,
                        node_id,
                        node_fingerprint,
                    ):
                        trusted_nodes.add(node_id)
            except Exception:
                # Fail closed for TSK-derived trust; ENV entries remain.
                pass

        self.scp1.set_trusted_nodes(trusted_nodes)
        return True

    def _deny_start(self, reason):
        """Record a denied P2P startup without weakening the fail-closed result."""
        self.last_start_denial = str(reason)
        try:
            self.context.append_event(
                "security.p2p_start_blocked", {"reason": str(reason)}
            )
        except Exception:
            pass
        return False

    def start(self):
        guard = self.security_startup_guard
        if not callable(guard):
            return self._deny_start(
                "Required security startup guard is unavailable"
            )

        try:
            decision = guard(self)
            if not isinstance(decision, tuple) or len(decision) != 2:
                return self._deny_start(
                    "Security startup guard returned an invalid decision"
                )
            allowed, reason = decision
        except Exception as exc:
            return self._deny_start(
                f"Security startup guard failed: {type(exc).__name__}"
            )

        if allowed is not True:
            return self._deny_start(
                reason or "Security startup guard denied the request"
            )

        with self._lifecycle_lock:
            if self.running:
                return False
            if any(thread.is_alive() for thread in self._threads):
                return False
            self._stop_event.clear()
            self.running = True

        try:
            for target, name in (
                (self._udp_listen, "Symbiont-P2P-UDP-Listener"),
                (self._udp_beacon, "Symbiont-P2P-UDP-Beacon"),
                (self._tcp_server, "Symbiont-P2P-TCP-Server"),
            ):
                if not self._spawn_worker(target, name=name):
                    self.stop()
                    return False
        except Exception:
            self.stop()
            raise

        self._lifecycle_event("network.p2p_started")
        return True

    def _lifecycle_event(self, kind):
        try:
            self.context.append_event(kind, {"udp_port": self.udp_port, "tcp_port": self.tcp_port})
        except Exception:
            pass

    def stop(self):
        with self._lifecycle_lock:
            was_running = self.running
            self.running = False
            self._stop_event.set()
            sockets = list(self._sockets)
            threads = list(self._threads)

        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass

        current = threading.current_thread()
        for thread in threads:
            if thread is not current:
                thread.join(timeout=3.0)

        if was_running:
            self._lifecycle_event("network.p2p_stopped")
        with self._lifecycle_lock:
            return not any(
                thread.is_alive()
                for thread in self._threads
                if thread is not current
            )

    def _spawn_worker(self, target, args=(), name=None):
        with self._lifecycle_lock:
            if not self.running or self._stop_event.is_set():
                return False

            def run():
                try:
                    target(*args)
                finally:
                    with self._lifecycle_lock:
                        self._threads.discard(threading.current_thread())

            thread = threading.Thread(
                target=run,
                name=name,
                daemon=True,
            )
            self._threads.add(thread)
            try:
                thread.start()
            except Exception:
                self._threads.discard(thread)
                raise

            return True

    def _register_socket(self, sock):
        with self._lifecycle_lock:
            if not self.running or self._stop_event.is_set():
                try:
                    sock.close()
                except OSError:
                    pass
                return False

            self._sockets.add(sock)
            return True

    def _unregister_socket(self, sock):
        lock = getattr(self, "_lifecycle_lock", None)
        sockets = getattr(self, "_sockets", None)

        if lock is None or sockets is None:
            return

        with lock:
            sockets.discard(sock)

    # Length-prefixed TCP framing for multi-message SCP-1 sessions.
    _TCP_FRAME_HEADER = struct.Struct("!I")
    _TCP_FRAME_MAX = 1024 * 1024

    @classmethod
    def _recv_exact(cls, conn, size, deadline=None):
        if type(size) is not int or size < 0:
            raise ValueError("Invalid TCP frame size")

        chunks = []
        remaining = size

        while remaining:
            if deadline is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("TCP session deadline exceeded")
                conn.settimeout(min(8.0, left))
            chunk = conn.recv(remaining)
            if not chunk:
                raise ConnectionError("Incomplete TCP frame")
            chunks.append(chunk)
            remaining -= len(chunk)

        return b"".join(chunks)

    @classmethod
    def _send_tcp_frame(cls, conn, payload):
        raw = canonical_json(payload).encode("utf-8")
        if not raw or len(raw) > cls._TCP_FRAME_MAX:
            raise ValueError("TCP frame size out of range")

        header = cls._TCP_FRAME_HEADER.pack(len(raw))
        conn.sendall(header + raw)

    @classmethod
    def _recv_tcp_frame(cls, conn, deadline=None):
        header = cls._recv_exact(conn, cls._TCP_FRAME_HEADER.size, deadline)
        size = cls._TCP_FRAME_HEADER.unpack(header)[0]

        if size < 1 or size > cls._TCP_FRAME_MAX:
            raise ValueError("TCP frame size out of range")

        raw = cls._recv_exact(conn, size, deadline)
        value = json.loads(raw.decode("utf-8"))

        if not isinstance(value, dict):
            raise ValueError("TCP frame must contain a JSON object")

        return value

    def _scp1_wrap(self, payload, message_type="P2P"):
        if (
            not self.scp1_enabled
            or self.scp_identity is None
            or SCP1 is None
        ):
            return None

        packet = SCP1.build_payload(
            node_id=self.scp_identity.node_id,
            public_key=self.scp_identity.public_key,
            payload=payload,
            capability="network.send",
            message_type=message_type,
        )

        packet = SCP1.sign(
            self.scp_identity.private_key,
            packet,
        )

        return {"scp1": packet}

    def _scp1_unwrap(self, wire, expected_peer_id=None, return_identity=False):
        if (
            not self.scp1_enabled
            or self.scp1 is None
            or SCP1 is None
        ):
            return None

        if not isinstance(wire, dict):
            return None

        packet = wire.get("scp1")

        if not isinstance(packet, dict):
            return None

        self._sync_scp1_trust()
        if not self.scp1.verify(packet):
            return None

        if (
            expected_peer_id is not None
            and str(packet.get("node_id", "")) != str(expected_peer_id)
        ):
            return None

        payload = packet.get("payload")

        if not isinstance(payload, dict):
            return None

        if return_identity:
            try:
                public_pem = base64.b64decode(
                    packet["public_key"], validate=True
                )
            except Exception:
                return None
            return payload, {
                "node_id": str(packet.get("node_id", "")),
                "public_key_fingerprint": hashlib.sha256(public_pem).hexdigest(),
            }

        return payload

    def _scp1_receive_checked(
        self, wire, expected_type, expected_peer_id=None
    ):
        """Verify one SCP-1 packet exactly once, then enforce its envelope."""
        unwrapped = self._scp1_unwrap(
            wire,
            expected_peer_id=expected_peer_id,
            return_identity=True,
        )
        if unwrapped is None:
            return None

        packet = wire.get("scp1") if isinstance(wire, dict) else None
        if not isinstance(packet, dict):
            return None

        if packet.get("type") != expected_type:
            return None

        if packet.get("capability") != "network.send":
            return None

        return unwrapped

    def _scp1_verified_peer(self, core_id, signer):
        """Resolve a peer only when its stored Node identity and TSK binding match."""
        if not isinstance(core_id, str) or not core_id.strip():
            return None
        if not isinstance(signer, dict):
            return None

        peer = self.context.get_peers().get(core_id)
        if peer is None:
            return None

        stored_node_id = str(getattr(peer, "node_id", ""))
        stored_fingerprint = str(
            getattr(peer, "node_public_key_fingerprint", "")
        )

        if not stored_node_id or not stored_fingerprint:
            return None

        if signer.get("node_id") != stored_node_id:
            return None

        if signer.get("public_key_fingerprint") != stored_fingerprint:
            return None

        if not self._scp1_binding_matches(core_id, peer, signer):
            return None

        return peer

    def _scp1_binding_matches(self, sender, peer, signer):
        """Require a persisted owner-confirmed Core ID <-> SCP-1 key binding."""
        if not sender or peer is None or not isinstance(signer, dict):
            return False
        tsk = self.context.get_tsk()
        if tsk is None:
            return False
        try:
            core_fp = hashlib.sha256(
                str(peer.public_key).encode("utf-8")
            ).hexdigest()
            node_id = str(signer.get("node_id", ""))
            node_fp = str(signer.get("public_key_fingerprint", ""))
            return any(
                item.get("identity_type") == "CoreNodeBinding"
                and item.get("status") == "owner_confirmed"
                and item.get("core_id") == str(sender)
                and item.get("core_public_key_fingerprint") == core_fp
                and item.get("node_id") == node_id
                and item.get("node_public_key_fingerprint") == node_fp
                for item in tsk.list_identity_bindings()
            )
        except Exception:
            return False

    def _verify_beacon_wire(self, wire):
        """Authenticate discovery announcements without granting peer trust."""
        if SCP1 is None or not isinstance(wire, dict):
            return None

        packet = wire.get("scp1")
        if not isinstance(packet, dict):
            return None

        try:
            if not SCP1.verify(packet):
                return None

            if packet.get("type") != "BEACON":
                return None
            if packet.get("capability") != "network.discovery":
                return None

            payload = packet.get("payload")
            if not isinstance(payload, dict):
                return None

            core_id = payload.get("core_id")
            core_public_key = payload.get("core_public_key")
            tcp_port = payload.get("tcp_port")

            if not isinstance(core_id, str) or not core_id.strip():
                return None
            if not isinstance(core_public_key, str) or not core_public_key.strip():
                return None
            if type(tcp_port) is not int or not 1 <= tcp_port <= 65535:
                return None

            node_id = str(packet.get("node_id", ""))
            packet_id = str(packet.get("packet_id", ""))
            if not node_id or not packet_id:
                return None

            now = unix_time()
            replay_key = (node_id, packet_id)

            with self._beacon_seen_lock:
                self._beacon_seen = {
                    key: seen_at
                    for key, seen_at in self._beacon_seen.items()
                    if now - seen_at <= 300
                }

                if replay_key in self._beacon_seen:
                    return None

                if len(self._beacon_seen) >= 4096:
                    oldest = min(
                        self._beacon_seen,
                        key=self._beacon_seen.get,
                    )
                    self._beacon_seen.pop(oldest, None)

                self._beacon_seen[replay_key] = now

            return payload, node_id

        except Exception:
            return None

    def _udp_beacon(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if not self._register_socket(sock):
                return

            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

            while self.running and not self._stop_event.is_set():
                try:
                    # Маяк — тоже отправка: без разрешения владельца имя и заряд в сеть не уходят.
                    if (self.scp_identity is not None and SCP1 is not None
                            and self.context.check_permission("network_send")):
                        payload = {
                            "core_id": self.context.node_id(),
                            "core_public_key": self.context.node_public_key(),
                            "name": self.context.profile_name(),
                            "role": self.context.profile_role(),
                            "tcp_port": self.tcp_port,
                            "battery": self.context.battery(),
                        }

                        packet = SCP1.build_payload(
                            node_id=self.scp_identity.node_id,
                            public_key=self.scp_identity.public_key,
                            payload=payload,
                            capability="network.discovery",
                            message_type="BEACON",
                        )
                        packet = SCP1.sign(
                            self.scp_identity.private_key,
                            packet,
                        )

                        raw = canonical_json({"scp1": packet}).encode("utf-8")

                        for target in broadcast_targets():
                            if self._stop_event.is_set():
                                break
                            try:
                                sock.sendto(raw, (target, self.udp_port))
                            except OSError:
                                if self._stop_event.is_set():
                                    break
                            except Exception:
                                pass

                except Exception:
                    pass

                if self._stop_event.wait(P2P_BROADCAST_INTERVAL):
                    break

        finally:
            self._unregister_socket(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _accept_beacon(self, wire, addr):
        # Door: an unauthenticated UDP beacon from anyone on the network.
        with acting_as(UNKNOWN):
            return self._accept_beacon_unknown(wire, addr)

    def _accept_beacon_unknown(self, wire, addr):
        """Проверить маяк и обновить каталог устройств. True — запись обновлена.

        Маяк может подписать любой узел в сети, поэтому он не даёт доверия и не
        может переписать уже доверенное устройство чужой личностью: иначе узел
        из той же Wi-Fi сети выбивает доверенное устройство владельца из сети.
        """
        verified = self._verify_beacon_wire(wire)
        if verified is None:
            return False

        payload, node_id = verified

        if (
            self.scp_identity is not None
            and node_id == self.scp_identity.node_id
        ):
            return False

        peer_id = payload["core_id"]
        if peer_id == self.context.node_id():
            return False

        # SCP1.verify() has authenticated this beacon signer.
        # Store the signer's Node identity separately from Core ID.
        try:
            packet = wire["scp1"]
            if str(packet.get("node_id", "")) != str(node_id):
                return False

            signer_public_key = base64.b64decode(
                packet["public_key"], validate=True
            )
            node_fingerprint = hashlib.sha256(
                signer_public_key
            ).hexdigest()
        except Exception:
            return False

        public_key = payload["core_public_key"]
        peers = self.context.get_peers()
        previous = peers.get(peer_id)
        was_new = previous is None

        if previous is not None and not self._beacon_may_replace(
            previous, public_key, node_id, node_fingerprint
        ):
            self._note_rejection("beacon_identity_conflict", addr, channel="udp")
            return False

        if not peers.upsert(
            peer_id,
            public_key,
            addr[0],
            payload["tcp_port"],
            payload.get("name", "?"),
            payload.get("role", "?"),
            node_id=node_id,
            node_public_key_fingerprint=node_fingerprint,
        ):
            self._note_rejection("peer_directory_full", addr, channel="udp")
            return False

        # Discovery alone grants no trust. This sync admits the
        # Node only if PeerSecurity validates its TSK binding.
        self._sync_scp1_trust()

        if was_new and self._may_introduce():
            name = terminal_safe(str(payload.get("name", "?")))[:NAME_LENGTH]
            self.context.remember(
                f"Обнаружен Symbiont: {name} ({peer_id[:12]})",
                kind="network",
                importance=4,
                source="p2p",
            )
            print(
                f"\n[P2P] 🎯 {name} "
                f"[{terminal_safe(str(payload.get('role', '?')))[:NAME_LENGTH]}] @ {addr[0]}"
            )
        elif was_new:
            self._note_rejection("too_many_new_devices", addr, channel="udp")
        return True

    def _may_introduce(self):
        """Записать ли новое устройство в память. Незнакомец в сети придумывает их сколько угодно, а память — владельца."""
        now = time.monotonic()
        while self._met and now - self._met[0] > 86400:
            self._met.popleft()
        if len(self._met) >= NEW_DEVICES_A_DAY:
            return False
        self._met.append(now)
        return True

    def _beacon_may_replace(self, previous, core_public_key, node_id, node_fingerprint):
        """Та же личность (адрес мог смениться) — можно. Чужая — только если
        прежняя запись не доверенная. При ошибке проверки доверия — нельзя."""
        if (
            str(previous.public_key) == str(core_public_key)
            and str(previous.node_id) == str(node_id)
            and str(previous.node_public_key_fingerprint) == str(node_fingerprint)
        ):
            return True
        if not previous.node_id:
            return True
        if self.peer_security is None:
            return True
        try:
            return not self.peer_security.is_trusted(previous.peer_id, previous.node_id)
        except Exception:
            return False

    def _udp_listen(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if not self._register_socket(sock):
                return

            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.bind_host, self.udp_port))
            sock.settimeout(1.0)

            while self.running and not self._stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(4096)
                    if not self.context.check_permission("network_receive"):
                        continue
                    if not self._source_in_scope(addr, channel="udp"):
                        continue
                    if not self._allow_source(addr, channel="udp"):
                        continue
                    if self._canary_hit(data, "p2p.udp_beacon", "in"):
                        # Someone is using this Symbiont's stolen files.
                        self._note_rejection("canary_trap", addr, channel="udp")
                        continue
                    wire = json.loads(data.decode("utf-8"))

                    self._accept_beacon(wire, addr)

                except socket.timeout:
                    continue
                except OSError:
                    # Кончились файлы или пропала сеть: ждать, а не крутиться вхолостую.
                    if self._stop_event.wait(PAUSE):
                        break
                except Exception:
                    pass

        except OSError:
            if not self._stop_event.is_set():
                self.context.append_event(
                    "p2p.udp_listener_failed",
                    {"error_type": "OSError"},
                )
        finally:
            self._unregister_socket(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _tcp_server(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if not self._register_socket(sock):
                return

            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.bind_host, self.tcp_port))
            sock.listen(8)
            sock.settimeout(1.0)

            while self.running and not self._stop_event.is_set():
                try:
                    conn, addr = sock.accept()

                    if not self._source_in_scope(addr, channel="tcp"):
                        conn.close()
                        continue
                    if not self._allow_source(addr, channel="tcp"):
                        conn.close()
                        self._note_rejection("rate_limited", addr)
                        continue
                    if not self._acquire_source(addr):
                        conn.close()
                        self._note_rejection("too_many_connections_from_source", addr)
                        continue
                    if not self._tcp_slots.acquire(blocking=False):
                        self._release_source(addr)
                        conn.close()
                        self._note_rejection("all_slots_busy", addr)
                        continue
                    if not self._register_socket(conn):
                        self._tcp_slots.release()
                        self._release_source(addr)
                        conn.close()
                        continue

                    if not self._spawn_worker(
                        self._handle_tcp,
                        args=(conn, addr, True),
                        name="Symbiont-P2P-TCP-Client",
                    ):
                        self._unregister_socket(conn)
                        self._tcp_slots.release()
                        self._release_source(addr)
                        conn.close()

                except socket.timeout:
                    continue
                except OSError:
                    # Кончились файлы или пропала сеть: ждать, а не крутиться вхолостую.
                    if self._stop_event.wait(PAUSE):
                        break
                except Exception:
                    pass

        except OSError:
            if not self._stop_event.is_set():
                self.context.append_event(
                    "p2p.tcp_server_failed",
                    {"error_type": "OSError"},
                )
        finally:
            self._unregister_socket(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _scp1_server_handshake(self, conn, deadline=None, reasons=None):
        """Complete mutual SCP-1 authentication on the current TCP connection."""
        if NodeHandshake is None or self.scp_identity is None:
            return None

        def refuse(reason):
            if reasons is not None:
                reasons.append(reason)
            return None

        try:
            # Phase 1: receive and authenticate HELLO exactly once.
            hello_wire = self._recv_tcp_frame(conn, deadline)
            if self._canary_hit(hello_wire, "p2p.tcp.hello", "in"):
                return refuse("canary_trap")
            received = self._scp1_receive_checked(
                hello_wire, expected_type="HANDSHAKE"
            )
            if received is None:
                return refuse("hello_not_verified")

            hello_payload, hello_signer = received
            core_id = hello_payload.get("core_id")
            peer = self._scp1_verified_peer(core_id, hello_signer)
            if peer is None:
                return refuse("hello_unknown_or_unbound_peer")

            peer_node_id = str(getattr(peer, "node_id", ""))
            if not peer_node_id:
                return refuse("hello_peer_without_node")

            handshake = NodeHandshake(
                self.scp_identity,
                scp=SCP1,
                expected_peer_node_id=peer_node_id,
            )

            challenge = handshake.create_challenge(
                hello_payload, peer_node_id
            )
            if challenge is None:
                return refuse("hello_replayed_or_invalid")

            self._send_tcp_frame(conn, {"scp1": challenge})

            # Phase 2: authenticate FINISH from the same bound peer.
            finish_wire = self._recv_tcp_frame(conn, deadline)
            received = self._scp1_receive_checked(
                finish_wire,
                expected_type="HANDSHAKE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return refuse("finish_not_verified")

            finish_payload, finish_signer = received
            if finish_payload.get("core_id") != core_id:
                return refuse("finish_core_mismatch")

            if not self._scp1_verified_peer(core_id, finish_signer):
                return refuse("finish_unknown_or_unbound_peer")

            if not handshake.accept_finish(
                finish_payload, peer_node_id
            ):
                return refuse("finish_rejected")

            # The server sends ESTABLISHED only after validating FINISH.
            established = handshake.established()
            self._send_tcp_frame(conn, {"scp1": established})

            return peer, handshake

        except Exception as exc:
            reason = self._reason_from_exception(exc)
            if reason is not None:
                refuse(reason)
            return None

    def _handle_tcp(self, conn, addr, slot_acquired=False):
        # Door: a TCP session is another node. Even after SCP-1 proves who it
        # is, a peer's packet is information or a proposal, never the owner's
        # order (provenance). Runs in its own worker thread, so label it here.
        with acting_as(PEER):
            return self._handle_tcp_as_peer(conn, addr, slot_acquired)

    def _handle_tcp_as_peer(self, conn, addr, slot_acquired=False):
        try:
            if not self.scp1_enabled:
                conn.sendall(canonical_json({
                    "status": "UNAUTHORIZED",
                    "reason": "scp1_required",
                }).encode("utf-8"))
                return

            conn.settimeout(8.0)
            deadline = time.monotonic() + self._tcp_session_seconds

            # Mutual authentication is mandatory before any operation.
            reasons = []
            result = self._scp1_server_handshake(conn, deadline, reasons)
            if result is None:
                if reasons:
                    self._note_rejection(reasons[-1], addr)
                return

            peer, handshake = result
            peer_id = str(peer.peer_id)
            peer_node_id = str(getattr(peer, "node_id", ""))

            wire = self._recv_tcp_frame(conn, deadline)
            if self._canary_hit(wire, "p2p.tcp", "in"):
                self._note_rejection("canary_trap", addr)
                return
            received = self._scp1_unwrap(
                wire,
                expected_peer_id=peer_node_id,
                return_identity=True,
            )
            if received is None:
                self._note_rejection("operation_not_verified", addr)
                return

            req, signer = received
            envelope = wire.get("scp1", {}) if isinstance(wire, dict) else {}
            action = req.get("action")

            valid = (
                isinstance(action, str)
                and bool(action)
                and envelope.get("type") == action
                and envelope.get("capability") == "network.send"
                and self.context.check_permission("network_receive")
                and req.get("sender") == peer_id
                and req.get("session_id") == handshake.session_id
                and self._scp1_verified_peer(peer_id, signer) is not None
            )

            if not valid:
                self._note_rejection("operation_unauthorized", addr)
                response = {"status": "UNAUTHORIZED"}
            elif action == "QUEST_OFFER":
                response = self.context.handle_quest(req)
            elif action == "QUEST_PAYMENT":
                quest_id = req.get("quest_id")
                creator = req.get("creator")
                worker = req.get("worker")
                reward = req.get("reward")
                currency = req.get("currency")

                if creator != peer_id:
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "creator_sender_mismatch",
                    }
                elif worker != self.context.node_id():
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "worker_mismatch",
                    }
                elif not quest_id:
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "missing_quest_id",
                    }
                elif (
                    not isinstance(reward, (int, float))
                    or isinstance(reward, bool)
                    or reward <= 0
                ):
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "invalid_reward",
                    }
                elif currency != CURRENCY:
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "invalid_currency",
                    }
                else:
                    received_payment = self.context.receive_payment(
                        quest_id,
                        float(reward),
                        creator,
                        worker,
                        currency,
                    )
                    if received_payment:
                        response = {
                            "status": "PAYMENT_RECEIVED",
                            "quest_id": quest_id,
                            "worker": worker,
                            "reward": float(reward),
                            "currency": currency,
                        }
                    else:
                        response = {
                            "status": "PAYMENT_REJECTED",
                            "reason": "duplicate_or_invalid_payment",
                            "quest_id": quest_id,
                        }
            elif action == "PING":
                response = {
                    "status": "PONG",
                    "sender": self.context.node_id(),
                }
            else:
                response = {"status": "UNKNOWN"}

            if not isinstance(response, dict):
                return
            if response.get("status") == "PAYMENT_REJECTED":
                self._note_rejection(
                    "payment_rejected:" + str(response.get("reason", "unknown")), addr
                )

            response["session_id"] = handshake.session_id
            wrapped = self._scp1_wrap(
                response,
                message_type="RESPONSE",
            )
            if wrapped is not None:
                self._send_tcp_frame(conn, wrapped)

        except Exception as exc:
            reason = self._reason_from_exception(exc)
            if reason is not None:
                self._note_rejection(reason, addr)
        finally:
            self._unregister_socket(conn)
            try:
                conn.close()
            except Exception:
                pass
            if slot_acquired:
                try:
                    self._tcp_slots.release()
                except ValueError:
                    pass
                self._release_source(addr)

    def send_to(self, peer_id, packet):
        if (
            not self.scp1_enabled
            or self.scp_identity is None
            or NodeHandshake is None
            or not isinstance(packet, dict)
        ):
            return None

        if not self.context.check_permission("network_send"):
            return None
        if self._canary_hit(packet, "p2p.send", "out"):
            return None

        peer = self.context.get_peers().get(peer_id)
        if peer is None:
            return None

        peer_node_id = str(getattr(peer, "node_id", ""))
        peer_fingerprint = str(
            getattr(peer, "node_public_key_fingerprint", "")
        )
        action = packet.get("action")

        if not peer_node_id or not peer_fingerprint:
            return None
        if not isinstance(action, str) or not action:
            return None

        expected_signer = {
            "node_id": peer_node_id,
            "public_key_fingerprint": peer_fingerprint,
        }
        if not self._scp1_binding_matches(
            peer_id, peer, expected_signer
        ):
            return None

        conn = None
        try:
            conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            conn.settimeout(8.0)
            conn.connect((peer.address, peer.tcp_port))

            local_core_id = self.context.node_id()
            handshake = NodeHandshake(
                self.scp_identity,
                scp=SCP1,
                expected_peer_node_id=peer_node_id,
            )

            # HELLO
            hello = handshake.hello(core_id=local_core_id)
            self._send_tcp_frame(conn, {"scp1": hello})

            # CHALLENGE
            challenge_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                challenge_wire,
                expected_type="HANDSHAKE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            challenge_payload, challenge_signer = received
            if self._scp1_verified_peer(
                peer_id, challenge_signer
            ) is None:
                return None
            if not handshake.accept_challenge(
                challenge_payload, peer_node_id
            ):
                return None

            # FINISH
            finish = handshake.finish(core_id=local_core_id)
            self._send_tcp_frame(conn, {"scp1": finish})

            # ESTABLISHED
            established_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                established_wire,
                expected_type="HANDSHAKE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            established_payload, established_signer = received
            if self._scp1_verified_peer(
                peer_id, established_signer
            ) is None:
                return None
            if not handshake.accept_established(
                established_payload, peer_node_id
            ):
                return None
            if handshake.state != NodeHandshake.ESTABLISHED:
                return None

            # Preserve caller data; add transport fields to a copy.
            request = dict(packet)
            request["sender"] = local_core_id
            request["session_id"] = handshake.session_id

            wire = self._scp1_wrap(
                request,
                message_type=action,
            )
            if wire is None:
                return None
            self._send_tcp_frame(conn, wire)

            # RESPONSE
            response_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                response_wire,
                expected_type="RESPONSE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            response_payload, response_signer = received
            if self._scp1_verified_peer(
                peer_id, response_signer
            ) is None:
                return None
            if response_payload.get("session_id") != handshake.session_id:
                return None

            result = dict(response_payload)
            result.pop("session_id", None)
            return result

        except Exception:
            return None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
