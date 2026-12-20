"""Укрепление защиты: тесты на SMSA, PeerSecurity, фразу восстановления,
SIS-якоря, журнал и отзыв external_ai.

Тесты с пометкой xfail(strict=True) описывают найденные дыры. Сейчас они
«ожидаемо падают», и весь набор остаётся зелёным. Когда дыру исправят, такой
тест пройдёт, strict превратит это в ошибку, и пометку нужно будет снять:
тест станет обычной защитой от возврата дыры.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import time
from types import SimpleNamespace

import pytest

from core.peer_security import PeerSecurity
from core.recovery_phrase import (
    WORDLIST,
    derive_identity,
    derive_master_seed,
    generate_recovery_phrase,
    validate_recovery_phrase,
)
from core.security import (
    SMSA,
    CapabilityGate,
    IntegrityMonitor,
    MessageSigner,
    OwnerPolicy,
    ReplayGuard,
    SecurityError,
    SecurityManager,
    ZeroTrustNetwork,
)
from core.sss.sis_anchor_ledger import AnchorLedger, IntegrityError


# ============================================================ CapabilityGate

def test_capability_gate_denies_by_default_and_unknown():
    gate = CapabilityGate()
    assert all(value is False for value in gate.snapshot().values())
    assert not gate.allowed("payment.execute")
    assert not gate.allowed("no.such.capability")
    with pytest.raises(SecurityError):
        gate.require("payment.execute")


def test_capability_gate_revoke_takes_effect():
    gate = CapabilityGate()
    gate.grant("network.send")
    assert gate.require("network.send")
    gate.revoke("network.send")
    with pytest.raises(SecurityError):
        gate.require("network.send")


# ============================================================ ReplayGuard

def test_replay_guard_rejects_repeated_nonce():
    guard = ReplayGuard(ttl=300)
    assert guard.check("n-1", time.time())
    assert not guard.check("n-1", time.time())


@pytest.mark.parametrize("timestamp", [0, time.time() - 10_000, time.time() + 10_000])
def test_replay_guard_rejects_stale_or_future(timestamp):
    assert not ReplayGuard(ttl=300).check("n", timestamp)


@pytest.mark.parametrize("timestamp", ["yesterday", [], object()])
def test_replay_guard_rejects_garbage_timestamp(timestamp):
    assert not ReplayGuard(ttl=300).check("n", timestamp)


@pytest.mark.xfail(strict=True, reason="ДЫРА: NaN проходит проверку свежести (abs(now - nan) > ttl == False)")
@pytest.mark.parametrize("timestamp", [float("nan"), "nan", "NaN"])
def test_replay_guard_rejects_nan_timestamp(timestamp):
    assert not ReplayGuard(ttl=300).check("n", timestamp)


# ============================================================ MessageSigner

def test_signer_key_is_private_and_verifies(tmp_path):
    signer = MessageSigner(tmp_path / "security.key")
    mode = stat.S_IMODE(os.stat(tmp_path / "security.key").st_mode)
    assert mode == 0o600
    signature = signer.sign(b"payload")
    assert signer.verify(b"payload", signature)
    assert not signer.verify(b"payload!", signature)
    assert not signer.verify(b"payload", "0" * 64)


def test_signer_quarantines_short_key_instead_of_overwriting(tmp_path):
    key = tmp_path / "security.key"
    key.write_bytes(b"short")
    signer = MessageSigner(key)
    assert signer.quarantined
    assert open(signer.quarantined, "rb").read() == b"short"
    assert len(key.read_bytes()) == 32


def test_signer_key_survives_restart(tmp_path):
    first = MessageSigner(tmp_path / "security.key").sign(b"x")
    assert MessageSigner(tmp_path / "security.key").verify(b"x", first)


# ============================================================ SecurityManager packets

@pytest.fixture
def manager(tmp_path, monkeypatch):
    # SecurityManager хранит ключ и аудит по относительному пути symbiont_data/.
    monkeypatch.chdir(tmp_path)
    return SecurityManager()


def test_signed_packet_roundtrip(manager):
    packet = manager.signed_packet({"amount": 5})
    assert manager.verify_packet(packet)


def test_signed_packet_replay_rejected(manager):
    packet = manager.signed_packet({"amount": 5})
    assert manager.verify_packet(packet)
    assert not manager.verify_packet(packet)


@pytest.mark.parametrize("field,value", [
    ("payload", {"amount": 500}),
    ("nonce", "other-nonce"),
    ("timestamp", 1.0),
    ("version", "SMSA/0"),
    ("signature", "0" * 64),
])
def test_signed_packet_tamper_rejected(manager, field, value):
    packet = manager.signed_packet({"amount": 5})
    packet[field] = value
    assert not manager.verify_packet(packet)


@pytest.mark.parametrize("missing", ["payload", "nonce", "timestamp", "version", "signature"])
def test_signed_packet_missing_field_rejected(manager, missing):
    packet = manager.signed_packet({"amount": 5})
    del packet[missing]
    assert not manager.verify_packet(packet)


def test_packet_from_another_key_rejected(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    monkeypatch.chdir(tmp_path / "a")
    alice = SecurityManager()
    monkeypatch.chdir(tmp_path / "b")
    mallory = SecurityManager()
    assert not alice.verify_packet(mallory.signed_packet({"amount": 5}))


def test_authorize_is_audited_and_denied_by_default(manager):
    with pytest.raises(SecurityError):
        manager.authorize("payment.execute")
    manager.capabilities.grant("payment.execute")
    assert manager.authorize("payment.execute")
    lines = manager.audit.path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["event"] == "capability.authorized"


# ============================================================ IntegrityMonitor

def test_integrity_monitor_detects_change(tmp_path):
    target = tmp_path / "law.json"
    target.write_text("{}", encoding="utf-8")
    monitor = IntegrityMonitor()
    assert monitor.register(target)
    assert monitor.verify(target)
    target.write_text('{"changed": true}', encoding="utf-8")
    assert not monitor.verify(target)


def test_integrity_monitor_unknown_or_deleted_file_fails(tmp_path):
    monitor = IntegrityMonitor()
    assert not monitor.verify(tmp_path / "never-registered")
    target = tmp_path / "f"
    target.write_text("x", encoding="utf-8")
    monitor.register(target)
    target.unlink()
    assert not monitor.verify(target)
    assert not monitor.register(tmp_path / "missing")


# ============================================================ ZeroTrust (SMSA)

def test_zero_trust_rejects_unknown_and_removed_sender(manager):
    network = ZeroTrustNetwork(manager)
    assert not network.verify_packet(network.create_packet("node-a", {"x": 1}))
    network.register_node("node-a")
    assert network.verify_packet(network.create_packet("node-a", {"x": 1}))
    network.remove_node("node-a")
    assert not network.verify_packet(network.create_packet("node-a", {"x": 1}))
    assert not network.register_node("   ")


def test_zero_trust_sender_cannot_be_swapped(manager):
    network = ZeroTrustNetwork(manager)
    network.register_node("node-a")
    packet = network.create_packet("node-evil", {"x": 1})
    packet["payload"]["sender"] = "node-a"
    assert not network.verify_packet(packet)


# ============================================================ OwnerPolicy / SMSA

def test_owner_policy_persists_and_is_private(tmp_path):
    path = tmp_path / "security_policy.json"
    OwnerPolicy(path).grant("network.send")
    assert OwnerPolicy(path).allowed("network.send")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    OwnerPolicy(path).revoke("network.send")
    assert not OwnerPolicy(path).allowed("network.send")


def test_corrupt_owner_policy_fails_closed(tmp_path):
    path = tmp_path / "security_policy.json"
    path.write_text("{not json", encoding="utf-8")
    assert OwnerPolicy(path).snapshot() == {}
    assert not OwnerPolicy(path).allowed("payment.execute")


@pytest.fixture
def smsa(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return SMSA(policy_path=tmp_path / "security_policy.json")


def test_smsa_module_needs_every_capability(smsa):
    smsa.register_module("mod", "1", ["memory.read", "network.send"])
    assert not smsa.enable_module("mod")
    smsa.allow("memory.read")
    assert not smsa.enable_module("mod")
    smsa.allow("network.send")
    assert smsa.enable_module("mod")
    assert not smsa.enable_module("missing")


def test_smsa_and_security_manager_share_one_gate(smsa):
    smsa.allow("payment.execute")
    assert smsa.security.authorize("payment.execute")
    smsa.deny("payment.execute")
    with pytest.raises(SecurityError):
        smsa.security.authorize("payment.execute")


@pytest.mark.xfail(strict=True, reason="ДЫРА: модуль остаётся «разрешён» после отзыва права владельцем")
def test_smsa_module_loses_capability_when_owner_revokes(smsa):
    smsa.allow("memory.read")
    smsa.register_module("mod", "1", ["memory.read"])
    assert smsa.enable_module("mod")
    smsa.deny("memory.read")
    assert not smsa.modules.allowed("mod", "memory.read")


@pytest.mark.xfail(strict=True, reason="ДЫРА: ключ SMSA пишется в текущую папку, а не рядом с security_policy.json")
def test_smsa_keeps_its_key_next_to_its_policy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    elsewhere = tmp_path / "elsewhere"
    home.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    SMSA(policy_path=home / "security_policy.json")
    assert not (elsewhere / "symbiont_data").exists()


# ============================================================ PeerSecurity

CORE_KEY = "core-public-key"
CORE_FP = hashlib.sha256(CORE_KEY.encode("utf-8")).hexdigest()


class FakeRegistry:
    def __init__(self, peers):
        self.peers = {p.peer_id: p for p in peers}

    def get(self, peer_id):
        return self.peers.get(peer_id)

    def list_all(self):
        return list(self.peers.values())


class FakeZeroTrust:
    def __init__(self):
        self.nodes = set()

    def register_node(self, node_id):
        self.nodes.add(node_id)
        return True

    def is_trusted(self, node_id):
        return node_id in self.nodes

    def remove_node(self, node_id):
        self.nodes.discard(node_id)
        return True


class FakeTSK:
    def __init__(self, bindings=None, trusted=True, explode=False):
        self.bindings = bindings or []
        self.trusted = trusted
        self.explode = explode

    def list_identity_bindings(self):
        if self.explode:
            raise RuntimeError("tsk storage broken")
        return self.bindings

    def is_trusted(self, node_id, min_level=1.0):
        return self.trusted


def peer(**overrides):
    values = dict(peer_id="core-1", node_id="node-1", public_key=CORE_KEY,
                  node_public_key_fingerprint="node-fp")
    values.update(overrides)
    return SimpleNamespace(**values)


def binding(**overrides):
    values = {
        "identity_type": "CoreNodeBinding",
        "status": "owner_confirmed",
        "core_id": "core-1",
        "core_public_key_fingerprint": CORE_FP,
        "node_id": "node-1",
        "node_public_key_fingerprint": "node-fp",
    }
    values.update(overrides)
    return values


def make_security(peers=None, bindings=None, **tsk_kwargs):
    registry = FakeRegistry(peers if peers is not None else [peer()])
    tsk = FakeTSK(bindings if bindings is not None else [binding()], **tsk_kwargs)
    return PeerSecurity(registry, FakeZeroTrust(), tsk)


def test_peer_security_accepts_owner_confirmed_binding():
    sec = make_security()
    assert sec.register_trusted("core-1", "node-1", "node-fp")
    assert sec.is_trusted("core-1", "node-1")
    assert sec.status()["known_peers"] == 1


@pytest.mark.parametrize("args", [
    ("", "node-1", "node-fp"),
    ("core-1", "", "node-fp"),
    ("core-1", "node-1", ""),
    ("core-unknown", "node-1", "node-fp"),
    ("core-1", "node-other", "node-fp"),
    ("core-1", "node-1", "fp-other"),
])
def test_peer_security_rejects_mismatched_identity(args):
    assert not make_security().register_trusted(*args)


@pytest.mark.parametrize("change", [
    {"status": "pending"},
    {"identity_type": "SomethingElse"},
    {"core_public_key_fingerprint": "0" * 64},
    {"node_public_key_fingerprint": "fp-other"},
    {"core_id": "core-2"},
])
def test_peer_security_rejects_unconfirmed_or_foreign_binding(change):
    assert not make_security(bindings=[binding(**change)]).register_trusted("core-1", "node-1", "node-fp")


def test_peer_security_rejects_when_core_key_changes():
    sec = make_security()
    assert sec.register_trusted("core-1", "node-1", "node-fp")
    sec.registry.peers["core-1"].public_key = "attacker-key"
    assert not sec.is_trusted("core-1", "node-1")


def test_peer_security_requires_tsk_trust_level():
    assert not make_security(trusted=False).register_trusted("core-1", "node-1", "node-fp")


def test_peer_security_without_tsk_trusts_nobody():
    sec = PeerSecurity(FakeRegistry([peer()]), FakeZeroTrust(), tsk=None)
    assert not sec.register_trusted("core-1", "node-1", "node-fp")
    assert not sec.is_trusted("core-1", "node-1")


def test_peer_security_fails_closed_when_tsk_breaks():
    assert not make_security(explode=True).register_trusted("core-1", "node-1", "node-fp")


def test_peer_security_removed_node_is_not_trusted():
    sec = make_security()
    sec.register_trusted("core-1", "node-1", "node-fp")
    assert sec.remove_trusted("node-1")
    assert not sec.is_trusted("core-1", "node-1")
    assert not sec.remove_trusted("  ")


# ============================================================ Recovery phrase

def test_recovery_phrase_shape_and_checksum():
    phrase = generate_recovery_phrase()
    words = phrase.split()
    assert len(words) == 13
    assert all(w in WORDLIST for w in words[:-1])
    assert validate_recovery_phrase(phrase)
    assert validate_recovery_phrase("  " + phrase.upper() + "  ")


def test_recovery_phrase_typo_is_caught():
    words = generate_recovery_phrase().split()
    words[3] = next(w for w in WORDLIST if w != words[3])
    assert not validate_recovery_phrase(" ".join(words))


def test_recovery_phrase_too_short_is_rejected():
    assert not validate_recovery_phrase("alpha beta gamma")
    assert not validate_recovery_phrase("")


def test_recovery_phrase_never_shrinks_below_eight_words():
    assert len(generate_recovery_phrase(words=3).split()) == 9


def test_identity_is_deterministic_and_phrase_bound():
    phrase = generate_recovery_phrase()
    one = derive_identity(derive_master_seed(phrase))
    two = derive_identity(derive_master_seed("  " + phrase.upper()))
    other = derive_identity(derive_master_seed(generate_recovery_phrase()))
    assert one == two
    assert one["symbiont_id"] != other["symbiont_id"]
    assert one["secret_key"] != one["public_key"]


# ============================================================ SIS anchor ledger

def ledger_paths(tmp_path):
    return tmp_path / "anchors.sqlite3", tmp_path / "checkpoint.json", tmp_path / "anchor.key"


def test_anchor_ledger_detects_edited_record(tmp_path):
    db, cp, key = ledger_paths(tmp_path)
    ledger = AnchorLedger(db, cp, key)
    ledger.append("e1", "first")
    ledger.append("e2", "second")
    ledger.close()
    con = sqlite3.connect(db)
    con.execute("UPDATE evidence SET summary='forged' WHERE sequence=1")
    con.commit()
    con.close()
    with pytest.raises(IntegrityError):
        AnchorLedger(db, cp, key)


def test_anchor_ledger_detects_deleted_tail(tmp_path):
    db, cp, key = ledger_paths(tmp_path)
    ledger = AnchorLedger(db, cp, key)
    ledger.append("e1", "first")
    ledger.append("e2", "second")
    ledger.close()
    con = sqlite3.connect(db)
    con.execute("DELETE FROM evidence WHERE sequence=2")
    con.commit()
    con.close()
    with pytest.raises(IntegrityError):
        AnchorLedger(db, cp, key)


def test_anchor_ledger_detects_forged_checkpoint(tmp_path):
    db, cp, key = ledger_paths(tmp_path)
    ledger = AnchorLedger(db, cp, key)
    ledger.append("e1", "first")
    ledger.close()
    doc = json.loads(cp.read_text(encoding="utf-8"))
    doc["sequence"] = 0
    cp.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(IntegrityError):
        AnchorLedger(db, cp, key)


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_anchor_ledger_refuses_partial_state(tmp_path, missing):
    paths = ledger_paths(tmp_path)
    AnchorLedger(*paths).close()
    paths[missing].unlink()
    with pytest.raises(IntegrityError):
        AnchorLedger(*paths)


def test_anchor_ledger_rejects_duplicate_event(tmp_path):
    ledger = AnchorLedger(*ledger_paths(tmp_path))
    ledger.append("e1", "first")
    with pytest.raises(Exception):
        ledger.append("e1", "again")
    assert ledger.verify() == (True, 1)
    ledger.close()


# ============================================================ Symbiont Core

@pytest.fixture
def core_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "sym"
    root.mkdir()
    return root


def open_core(root):
    from symbiont_core import Symbiont
    return Symbiont(root=root, show_recovery_phrase=False)


def make_history(root):
    sym = open_core(root)
    sym.permissions.allow("body_manage")
    sym.permissions.deny("body_manage")
    sym.close()


def test_edited_journal_event_stops_core(core_root):
    from core.event_journal import JournalIntegrityError
    make_history(core_root)
    log = core_root / "events.log"
    lines = log.read_text(encoding="utf-8").splitlines()
    idx = max(i for i, line in enumerate(lines) if "body_manage" in line)
    lines[idx] = lines[idx].replace("false", "true", 1)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(JournalIntegrityError):
        open_core(core_root)


def test_cut_journal_tail_stops_core(core_root):
    from core.event_journal import JournalIntegrityError
    make_history(core_root)
    log = core_root / "events.log"
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(JournalIntegrityError):
        open_core(core_root)


def cut_security_tail_and_high_water(root):
    log = root / "events.log"
    lines = log.read_text(encoding="utf-8").splitlines()
    idx = max(i for i, line in enumerate(lines) if "body_manage" in line)
    log.write_text("\n".join(lines[:idx]) + "\n", encoding="utf-8")
    (root / "events.log.highwater").unlink()


def test_lost_high_water_leaves_a_trace(core_root):
    make_history(core_root)
    cut_security_tail_and_high_water(core_root)
    open_core(core_root).close()
    events = [json.loads(line) for line in (core_root / "events.log").read_text(encoding="utf-8").splitlines()]
    assert "security.journal_anchor_created" in [e.get("type") for e in events]


def test_rollback_never_regrants_a_revoked_permission(core_root):
    make_history(core_root)
    cut_security_tail_and_high_water(core_root)
    sym = open_core(core_root)
    try:
        assert not sym.permissions.check("body_manage")
    finally:
        sym.close()


@pytest.mark.xfail(strict=True, reason="ДЫРА: обрезка журнала вместе с .highwater даёт «healthy», хотя иммунная память хранит доказательства исчезнувших событий")
def test_journal_rollback_is_not_reported_healthy(core_root):
    make_history(core_root)
    cut_security_tail_and_high_water(core_root)
    sym = open_core(core_root)
    try:
        assert sym.sss_status()["state"] != "healthy"
    finally:
        sym.close()


def test_deleted_sis_ledger_is_rebuilt_from_evidence(core_root):
    make_history(core_root)
    shutil.rmtree(core_root / "sis_integrity")
    sym = open_core(core_root)
    try:
        status = sym.sss_status()
        assert status["anchor_cross_check"]["valid"]
        assert status["sis_integrity"]["anchored_records"] == status["immune_memory"]["evidence_count"]
    finally:
        sym.close()


# ============================================================ external_ai revoke

@pytest.mark.xfail(strict=True, reason="ДЫРА: сбой слушателя при отзыве external_ai глотается, мышление остаётся на удалённой модели")
def test_external_ai_revoke_survives_listener_fault(core_root, monkeypatch):
    from core.llm_openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: True)
    sym = open_core(core_root)
    try:
        sym.permissions.allow("external_ai")
        ok, msg = sym.llm_enable("https://api.example.com", "gpt-x")
        assert ok, msg
        original = sym.mind.connect_llm

        def faulty(provider):
            if provider is None:
                raise RuntimeError("simulated fault")
            return original(provider)

        sym.mind.connect_llm = faulty
        sym.permissions.deny("external_ai")
        assert not sym.permissions.check("external_ai")
        assert getattr(sym.mind, "llm", None) is None
    finally:
        sym.close()


def test_external_ai_revoke_detaches_remote_model(core_root, monkeypatch):
    from core.llm_openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: True)
    sym = open_core(core_root)
    try:
        sym.permissions.allow("external_ai")
        ok, msg = sym.llm_enable("https://api.example.com", "gpt-x")
        assert ok, msg
        sym.permissions.deny("external_ai")
        assert sym.llm_provider is None
        assert getattr(sym.mind, "llm", None) is None
    finally:
        sym.close()


def test_remote_model_refused_without_permission(core_root, monkeypatch):
    from core.llm_openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: True)
    sym = open_core(core_root)
    try:
        ok, msg = sym.llm_enable("https://api.example.com", "gpt-x")
        assert not ok
        assert "external_ai" in msg
        assert sym.llm_provider is None
    finally:
        sym.close()
