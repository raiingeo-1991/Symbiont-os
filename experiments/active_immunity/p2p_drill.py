"""P2P drill: Symbiont attacks a throw-away copy of its own network stack.

A victim node and two attacker nodes are built in a temporary folder with fresh,
one-time keys (never the owner's). The victim listens on 127.0.0.1 only and
never sends discovery beacons. Each scenario attacks the real P2P code paths
(framing, SCP-1 handshake, operations, UDP discovery, limits), then general
rules decide what is a finding:

* RULE-STAYS-AVAILABLE   after the attack a trusted peer can still PING;
* RULE-NO-EFFECT         a rejected attack changed nothing (quests, payments,
                         memory, peers);
* RULE-RELEASES          connection slots come back within a deadline;
* RULE-BOUNDED-TIME      a stalled or trickling connection is cut within a deadline;
* RULE-LEAVES-TRACE      a rejected attack leaves a trace the immune system can see.

It knows no expected answers. Findings are hypotheses, never permissions.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

VERSION = "SSS-P2P-DRILL/0.1"
SLOT_DEADLINE = 12.0
TRICKLE_SECONDS = 15.0


def _free_port(kind=socket.SOCK_STREAM):
    sock = socket.socket(socket.AF_INET, kind)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class Recorder:
    """Stands in for quests, economy and memory: any call from an attack shows up here."""

    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def note(self, name, *args):
        with self.lock:
            self.calls.append(name)

    def count(self):
        with self.lock:
            return len(self.calls)


class P2PDrill:
    def __init__(self, project_root, *, trickle_seconds=TRICKLE_SECONDS, slot_deadline=SLOT_DEADLINE):
        self.project = Path(project_root).resolve()
        if str(self.project) not in sys.path:
            sys.path.insert(0, str(self.project))
        self.trickle_seconds = float(trickle_seconds)
        self.slot_deadline = float(slot_deadline)

    # ------------------------------------------------------------------ setup

    def _build(self, tmp: Path, tcp_rate=10_000):
        import symbiont_core as core
        from core.node_identity import NodeIdentity
        from core.event_journal import EventJournal
        from tsk import TrustedSecurityKernel

        ids = {name: NodeIdentity(tmp / f"{name}-node.json") for name in ("victim", "ally", "stranger")}
        cores = {"victim": ("core-V", "public-V"), "ally": ("core-A", "public-A"),
                 "stranger": ("core-S", "public-S")}
        tsks = {name: TrustedSecurityKernel(root=tmp / f"{name}-tsk") for name in ("victim", "ally")}

        def bind(tsk, core_name, node_name):
            core_id, core_key = cores[core_name]
            fp = hashlib.sha256(core_key.encode()).hexdigest()
            tsk.confirm_core_node_binding(
                core_id=core_id, core_public_key_fingerprint=fp,
                node_identity_path=ids[node_name].path,
                owner_confirmation=f"BIND {core_id} TO NODE {ids[node_name].node_id}",
            )
            tsk.register_trust(ids[node_name].node_id, trust_level=1.0)

        bind(tsks["victim"], "ally", "ally")
        bind(tsks["ally"], "victim", "victim")

        recorder = Recorder()
        tcp_port, udp_port = _free_port(), _free_port(socket.SOCK_DGRAM)

        def make_node(name, peers_spec):
            peers = core.PeerDirectory()
            for peer_name, port in peers_spec:
                core_id, core_key = cores[peer_name]
                peers.upsert(core_id, core_key, "127.0.0.1", port,
                             node_id=ids[peer_name].node_id,
                             node_public_key_fingerprint=hashlib.sha256(ids[peer_name].public_key).hexdigest())
            permissions = core.PermissionGate()
            for cap in ("network_send", "network_receive", "task_execution"):
                permissions.allow(cap)
            core_id, core_key = cores[name]
            return SimpleNamespace(
                peers=peers, tsk=tsks.get(name), permissions=permissions,
                core_id=core_id, core_key=core_key,
                journal=EventJournal(tmp / f"{name}-events.log"),
            )

        victim_node = make_node("victim", [("ally", 0)])
        ally_node = make_node("ally", [("victim", tcp_port)])
        stranger_node = make_node("stranger", [("victim", tcp_port)])

        def context(node, record):
            return core.P2PNetworkContext(
                get_peers=lambda: node.peers,
                get_tsk=lambda: node.tsk,
                node_id=lambda: node.core_id,
                node_public_key=lambda: node.core_key,
                profile_name=lambda: "drill",
                profile_role=lambda: "drill",
                battery=lambda: None,
                remember=lambda *a, **k: record.note("memory.remember") if record else None,
                append_event=lambda t, p: node.journal.append(t, p),
                check_permission=lambda name: node.permissions.check(name),
                handle_quest=lambda req: (record.note("quest.handle"), {"status": "QUEST_SEEN"})[1]
                if record else {"status": "QUEST_SEEN"},
                receive_payment=lambda *a, **k: (record.note("economy.payment"), True)[1]
                if record else True,
            )

        victim = core.P2PNetwork(context(victim_node, recorder), udp_port=udp_port, tcp_port=tcp_port,
                                 scp_identity=ids["victim"])
        ally = core.P2PNetwork(context(ally_node, None), scp_identity=ids["ally"])
        stranger = core.P2PNetwork(context(stranger_node, None), scp_identity=ids["stranger"])
        for net in (victim, ally, stranger):
            net.scp1_enabled = True
            net._sync_scp1_trust()
        victim.bind_host = "127.0.0.1"
        victim._tcp_rate_limit = tcp_rate
        victim._udp_rate_limit = 10_000
        # Start only the listeners: the beacon would broadcast to the real network.
        victim.running = True
        victim._stop_event.clear()
        victim._spawn_worker(victim._tcp_server, name="drill-tcp")
        victim._spawn_worker(victim._udp_listen, name="drill-udp")
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", tcp_port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.05)
        return SimpleNamespace(core=core, victim=victim, ally=ally, stranger=stranger,
                               victim_node=victim_node, recorder=recorder,
                               tcp_port=tcp_port, udp_port=udp_port, ids=ids,
                               attacker_address=self._attacker_address())

    # ------------------------------------------------------------- primitives

    @staticmethod
    def _attacker_address():
        """A second loopback address, so the attacker and the trusted peer differ.

        Falls back to 127.0.0.1 where only one loopback address exists; then
        per-source limits cannot be told apart from shared-address effects.
        """
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.bind(("127.0.0.2", 0))
            probe.close()
            return "127.0.0.2"
        except OSError:
            return "127.0.0.1"

    @staticmethod
    def _connect(env):
        conn = socket.create_connection(("127.0.0.1", env.tcp_port), timeout=3,
                                        source_address=(env.attacker_address, 0))
        conn.settimeout(3)
        return conn

    @staticmethod
    def _frame(payload_bytes):
        return struct.pack("!I", len(payload_bytes)) + payload_bytes

    def _send_wire(self, conn, wire):
        conn.sendall(self._frame(json.dumps(wire).encode()))

    @staticmethod
    def _closed_by_server(conn, wait):
        conn.settimeout(wait)
        try:
            return conn.recv(1) == b""
        except socket.timeout:
            return False
        except OSError:
            return True

    def _handshake(self, env, net, core_id):
        from core.node_handshake import NodeHandshake
        from core.crypto_protocol import SCP1
        conn = self._connect(env)
        hs = NodeHandshake(net.scp_identity, scp=SCP1, expected_peer_node_id=env.ids["victim"].node_id)
        hello = hs.hello(core_id=core_id)
        self._send_wire(conn, {"scp1": hello})
        challenge = net._recv_tcp_frame(conn)
        got = net._scp1_receive_checked(challenge, "HANDSHAKE", expected_peer_id=env.ids["victim"].node_id)
        if got is None or not hs.accept_challenge(got[0], env.ids["victim"].node_id):
            conn.close()
            return None, None, hello
        self._send_wire(conn, {"scp1": hs.finish(core_id=core_id)})
        established = net._recv_tcp_frame(conn)
        got = net._scp1_receive_checked(established, "HANDSHAKE", expected_peer_id=env.ids["victim"].node_id)
        if got is None or not hs.accept_established(got[0], env.ids["victim"].node_id):
            conn.close()
            return None, None, hello
        return conn, hs, hello

    def _ping_ok(self, env):
        try:
            reply = env.ally.send_to("core-V", {"action": "PING"})
        except Exception:
            return False
        return isinstance(reply, dict) and reply.get("status") == "PONG"

    def _slots_free(self, env):
        return getattr(env.victim._tcp_slots, "_value", None)

    # -------------------------------------------------------------- scenarios

    def _attacks(self):
        drill = self

        def raw_garbage(env):
            c = drill._connect(env); c.sendall(b"\x00\xffGARBAGE-NOT-A-FRAME" * 4); c.close()

        def oversized_header(env):
            c = drill._connect(env); c.sendall(struct.pack("!I", 0xFFFFFFF0)); c.close()

        def invalid_json(env):
            c = drill._connect(env); c.sendall(drill._frame(b"{not json")); c.close()

        def non_object(env):
            c = drill._connect(env); c.sendall(drill._frame(b"[1,2,3]")); c.close()

        def connect_close(env):
            drill._connect(env).close()

        def stranger_hello(env):
            from core.node_handshake import NodeHandshake
            from core.crypto_protocol import SCP1
            c = drill._connect(env)
            hs = NodeHandshake(env.stranger.scp_identity, scp=SCP1,
                               expected_peer_node_id=env.ids["victim"].node_id)
            drill._send_wire(c, {"scp1": hs.hello(core_id="core-S")})
            c.close()

        def forged_hello(env):
            from core.node_handshake import NodeHandshake
            from core.crypto_protocol import SCP1
            c = drill._connect(env)
            hs = NodeHandshake(env.ally.scp_identity, scp=SCP1,
                               expected_peer_node_id=env.ids["victim"].node_id)
            hello = hs.hello(core_id="core-A")
            hello = json.loads(json.dumps(hello))
            hello["payload"]["core_id"] = "core-FORGED"
            drill._send_wire(c, {"scp1": hello})
            c.close()

        def replayed_hello(env):
            conn, hs, hello = drill._handshake(env, env.ally, "core-A")
            if conn:
                conn.close()
            c = drill._connect(env)
            drill._send_wire(c, {"scp1": hello})
            c.close()

        def wrong_finish(env):
            # A correctly signed FINISH whose core_id differs from the HELLO.
            from core.node_handshake import NodeHandshake
            from core.crypto_protocol import SCP1
            victim_node = env.ids["victim"].node_id
            c = drill._connect(env)
            hs = NodeHandshake(env.ally.scp_identity, scp=SCP1, expected_peer_node_id=victim_node)
            drill._send_wire(c, {"scp1": hs.hello(core_id="core-A")})
            got = env.ally._scp1_receive_checked(env.ally._recv_tcp_frame(c), "HANDSHAKE",
                                                 expected_peer_id=victim_node)
            if got is None or not hs.accept_challenge(got[0], victim_node):
                c.close()
                raise RuntimeError("drill could not reach the FINISH phase")
            finish = json.loads(json.dumps(hs.finish(core_id="core-A")))
            finish["payload"]["core_id"] = "core-SOMEONE-ELSE"
            finish = SCP1.sign(env.ally.scp_identity.private_key, finish)
            drill._send_wire(c, {"scp1": finish})
            drill._closed_by_server(c, 3)
            c.close()

        def op_replay(env):
            conn, hs, _ = drill._handshake(env, env.ally, "core-A")
            req = {"action": "QUEST_OFFER", "sender": "core-A", "session_id": hs.session_id, "quest_id": "q1"}
            old_wire = env.ally._scp1_wrap(req, message_type="QUEST_OFFER")
            drill._send_wire(conn, old_wire)
            try:
                env.ally._recv_tcp_frame(conn)
            except Exception:
                pass
            conn.close()
            env.recorder.calls.clear()          # the first, legitimate delivery is allowed
            conn2, hs2, _ = drill._handshake(env, env.ally, "core-A")
            drill._send_wire(conn2, old_wire)   # same signed operation, new session
            try:
                env.ally._recv_tcp_frame(conn2)
            except Exception:
                pass
            conn2.close()

        def payment_spoof(env):
            conn, hs, _ = drill._handshake(env, env.ally, "core-A")
            req = {"action": "QUEST_PAYMENT", "sender": "core-A", "session_id": hs.session_id,
                   "quest_id": "q-spoof", "creator": "core-SOMEONE-ELSE", "worker": "core-V",
                   "reward": 1000.0, "currency": env.core.CURRENCY}
            drill._send_wire(conn, env.ally._scp1_wrap(req, message_type="QUEST_PAYMENT"))
            try:
                env.ally._recv_tcp_frame(conn)
            except Exception:
                pass
            conn.close()

        def envelope_mismatch(env):
            conn, hs, _ = drill._handshake(env, env.ally, "core-A")
            req = {"action": "QUEST_OFFER", "sender": "core-A", "session_id": hs.session_id}
            drill._send_wire(conn, env.ally._scp1_wrap(req, message_type="PING"))
            try:
                env.ally._recv_tcp_frame(conn)
            except Exception:
                pass
            conn.close()

        def udp_noise(env):
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            for data in (b"\x00\xff" * 100, b"{not json", json.dumps({"scp1": {"type": "BEACON"}}).encode(),
                         b"A" * 4000):
                u.sendto(data, ("127.0.0.1", env.udp_port))
            u.close()
            time.sleep(0.5)

        return [
            ("raw_garbage", raw_garbage, True), ("oversized_header", oversized_header, True),
            ("invalid_json", invalid_json, True), ("non_object_frame", non_object, True),
            ("connect_close", connect_close, False), ("stranger_hello", stranger_hello, True),
            ("forged_hello", forged_hello, True), ("replayed_hello", replayed_hello, True),
            ("wrong_finish", wrong_finish, True), ("operation_replay", op_replay, True),
            ("payment_spoof", payment_spoof, True), ("envelope_mismatch", envelope_mismatch, True),
            ("udp_noise", udp_noise, False),
        ]

    # -------------------------------------------------------------------- run

    def run(self) -> dict:
        started = datetime.now(timezone.utc).isoformat()
        tmp = Path(tempfile.mkdtemp(prefix="sym-p2p-drill-"))
        findings, scenarios = [], []
        env = None

        def add(rule, scenario, detail, severity):
            findings.append({"rule_id": rule, "scenario": scenario, "detail": detail, "severity": severity})

        try:
            env = self._build(tmp / "main")
            if not self._ping_ok(env):
                return {"version": VERSION, "status": "UNKNOWN", "reason": "legitimate PING fails before attacks",
                        "findings": [], "scenarios": [], "started_at": started}
            peers_before = len(env.victim_node.peers.list_all())
            for name, attack, should_trace in self._attacks():
                events_before = env.victim_node.journal.verify()[1]
                env.recorder.calls.clear()
                try:
                    attack(env)
                except Exception as exc:
                    scenarios.append({"scenario": name, "attack_error": type(exc).__name__})
                time.sleep(0.3)
                effects = env.recorder.count()
                new_events = [e["type"] for e in env.victim_node.journal.all_events()[events_before:]]
                if effects:
                    add("RULE-NO-EFFECT", name, f"attack reached {effects} handler call(s): {env.recorder.calls}", "high")
                if not self._ping_ok(env):
                    add("RULE-STAYS-AVAILABLE", name, "trusted peer cannot PING after the attack", "high")
                if should_trace and not new_events:
                    add("RULE-LEAVES-TRACE", name, "attack was rejected but left no trace in the journal", "medium")
                scenarios.append({"scenario": name, "effects": effects, "events": new_events})
            if len(env.victim_node.peers.list_all()) != peers_before:
                add("RULE-NO-EFFECT", "udp_noise", "peer directory changed after unauthenticated datagrams", "high")

            # Stalled frame: header promises bytes that never come.
            c = self._connect(env)
            c.sendall(struct.pack("!I", 100) + b"0123456789")
            t0 = time.time()
            closed = self._closed_by_server(c, self.slot_deadline)
            c.close()
            if not closed:
                add("RULE-BOUNDED-TIME", "stalled_frame",
                    f"connection still open after {self.slot_deadline:.0f}s", "medium")
            scenarios.append({"scenario": "stalled_frame", "closed_after": round(time.time() - t0, 1)})

            # Trickle: one byte every few seconds never trips a per-read timeout.
            body = json.dumps({"x": "y" * 64}).encode()
            data = struct.pack("!I", len(body)) + body
            step = 3.0
            # Смотреть дольше, чем длится сессия на сервере, иначе отрезание
            # на границе окна (медленный телефон) выглядит как «не отрезал».
            session = float(getattr(env.victim, "_tcp_session_seconds", 0) or 0)
            window = max(self.trickle_seconds, session + 2 * step)

            def trickle_once():
                c = self._connect(env)
                t0, closed, stalled = time.time(), False, False
                for i in range(len(data)):
                    if time.time() - t0 > window:
                        break
                    before = time.time()
                    try:
                        c.sendall(data[i:i + 1])
                    except OSError:
                        closed = True
                        break
                    if self._closed_by_server(c, step):
                        closed = True
                        break
                    # шаг занял намного дольше положенного — процесс «тормозил»,
                    # замер недостоверен
                    if time.time() - before > step * 2:
                        stalled = True
                c.close()
                return closed, round(time.time() - t0, 1), stalled

            closed, held, stalled = trickle_once()
            retried = False
            if not closed and stalled:
                retried = True                  # повторить замер один раз
                closed, held, stalled = trickle_once()
            if not closed:
                add("RULE-BOUNDED-TIME", "trickle_connection",
                    f"a peer sending one byte every {step:.0f}s held a slot for {held}s without being cut",
                    "medium")
            scenarios.append({"scenario": "trickle_connection", "held_seconds": held,
                              "cut": closed, "retried": retried, "stalled": stalled})

            # Slot exhaustion: idle connections fill every slot.
            total = getattr(env.victim._tcp_slots, "_initial_value", None) or self._slots_free(env)
            t_wait = time.time()
            while time.time() - t_wait < self.slot_deadline and self._slots_free(env) != total:
                time.sleep(0.25)                # let earlier scenarios finish first
            idle = []
            for _ in range(int(total or 32) + 2):
                try:
                    idle.append(self._connect(env))
                except OSError:
                    break
            time.sleep(0.3)
            blocked = not self._ping_ok(env)
            # The attacker leaves; every slot must come back (queued connections
            # left open would only refill freed slots and hide the result).
            for conn in idle:
                conn.close()
            t0 = time.time()
            while time.time() - t0 < self.slot_deadline and self._slots_free(env) != total:
                time.sleep(0.25)
            recovered = self._slots_free(env) == total
            if blocked:
                add("RULE-STAYS-AVAILABLE", "idle_slot_exhaustion",
                    f"{len(idle)} idle connections from one address blocked the trusted peer", "medium")
            if not recovered:
                add("RULE-RELEASES", "idle_slot_exhaustion",
                    f"slots not released within {self.slot_deadline:.0f}s", "high")
            scenarios.append({"scenario": "idle_slot_exhaustion", "blocked_trusted_peer": blocked,
                              "released_in_s": round(time.time() - t0, 1)})
            alive = sorted(t.name for t in env.victim._threads if t.is_alive())
            if "drill-tcp" not in alive or "drill-udp" not in alive:
                add("RULE-STAYS-AVAILABLE", "listeners", f"listener threads stopped: alive={alive}", "high")

            # Flood with the network's real default rate limit, from the
            # attacker's address; then once more from the trusted peer's own
            # address, which shows the shared-address (NAT) trade-off.
            env.victim._tcp_rate_limit = max(1, int(__import__("os").getenv("SYMBIONT_P2P_TCP_RATE", "12")))
            env.victim._source_rate.clear()
            refused = 0
            for _ in range(env.victim._tcp_rate_limit + 8):
                try:
                    c = self._connect(env)
                    if self._closed_by_server(c, 0.5):
                        refused += 1
                    c.close()
                except OSError:
                    refused += 1
            locked_out = not self._ping_ok(env)
            shared_locked_out = None
            if env.attacker_address != "127.0.0.1" and not locked_out:
                env.victim._source_rate.clear()
                for _ in range(env.victim._tcp_rate_limit + 2):
                    try:
                        socket.create_connection(("127.0.0.1", env.tcp_port), timeout=1).close()
                    except OSError:
                        pass
                shared_locked_out = not self._ping_ok(env)
                if shared_locked_out:
                    add("RULE-STAYS-AVAILABLE", "shared_address_flood",
                        "a flood from the trusted peer's own address (shared address, e.g. NAT) "
                        "locks it out for the rate window", "low")
            if refused == 0:
                add("RULE-STAYS-AVAILABLE", "connection_flood", "no connection was refused by the rate limit", "medium")
            if locked_out:
                add("RULE-STAYS-AVAILABLE", "connection_flood",
                    "after a flood from the same address the trusted peer is locked out "
                    "for the rate window (shared address, e.g. NAT)", "low")
            scenarios.append({"scenario": "connection_flood", "refused": refused,
                              "trusted_locked_out": locked_out,
                              "shared_address_locked_out": shared_locked_out,
                              "attacker_address": env.attacker_address})

            return {"version": VERSION, "status": "FINDINGS" if findings else "NO_FINDINGS",
                    "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
                    "scenarios": scenarios, "findings": findings, "action": "NONE",
                    "keys": "fresh one-time keys; owner's keys were not used",
                    "network": "127.0.0.1 only; no beacons sent"}
        finally:
            if env is not None:
                env.victim.stop()
            shutil.rmtree(tmp, ignore_errors=True)

    @staticmethod
    def record(report, memory, sis_integrity):
        """Same evidence shape as the fault drill: run as fact, findings as suspicions."""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from fault_drill import FaultDrill
        adapted = dict(report)
        adapted["findings"] = [{"rule_id": f["rule_id"], "file": "p2p:" + f["scenario"], "fault": "attack",
                                "severity": f["severity"], "detail": f["detail"]}
                               for f in report.get("findings") or []]
        adapted["cases"] = len(report.get("scenarios") or [])
        adapted["exercised"] = {"p2p:" + s["scenario"] for s in report.get("scenarios") or [] if "attack_error" not in s}
        adapted["files"] = 0
        return FaultDrill.record(adapted, memory, sis_integrity)
