from types import SimpleNamespace

from core.security_bootstrap import SecurityBootstrap
import symbiont_core as core


class Gate:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def snapshot(self):
        return dict(self.values)

    def check(self, capability):
        return bool(self.values.get(capability, False))


class Journal:
    def append(self, *_args, **_kwargs):
        return True


class Integrity:
    def __init__(self, status="VALID"):
        self.status = status

    def baseline_status(self):
        return {"status": self.status}


def make_core(**overrides):
    values = {
        "scp_identity": SimpleNamespace(node_id="node-a", public_key="pub"),
        "permissions": Gate(),
        "memory_integrity": Integrity(),
        "journal": Journal(),
        "p2p": SimpleNamespace(security_startup_guard=lambda _network: (True, "test")),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_bootstrap_reports_ready_with_identity_gate_and_journal():
    report = SecurityBootstrap(make_core()).evaluate()
    assert report["status"] == "READY"
    assert report["ready"] is True
    assert report["critical_count"] == 0


def test_missing_p2p_security_guard_blocks_bootstrap():
    core = make_core(p2p=SimpleNamespace(security_startup_guard=None))
    report = SecurityBootstrap(core).evaluate()
    assert report["ready"] is False
    assert "P2P_SECURITY_GUARD_UNAVAILABLE" in {
        item["code"] for item in report["findings"]
    }


def test_missing_identity_blocks_bootstrap():
    report = SecurityBootstrap(make_core(scp_identity=None)).evaluate()
    assert report["status"] == "BLOCKED"
    assert report["ready"] is False
    assert "NODE_IDENTITY_UNAVAILABLE" in {
        item["code"] for item in report["findings"]
    }


def test_missing_memory_baseline_is_warning_not_silent_success():
    report = SecurityBootstrap(make_core(memory_integrity=Integrity("BASELINE_MISSING"))).evaluate()
    assert report["status"] == "WARNING"
    assert report["ready"] is True
    assert report["warning_count"] == 1


def test_p2p_requires_scp1_and_explicit_bidirectional_permissions():
    core = make_core()
    bootstrap = SecurityBootstrap(core)
    network = SimpleNamespace(
        scp1_enabled=True,
        scp1=object(),
        scp_identity=core.scp_identity,
    )
    allowed, reason = bootstrap.authorize_p2p_start(network)
    assert allowed is False
    assert "network_send" in reason

    core.permissions.values.update(network_send=True, network_receive=True)
    assert bootstrap.authorize_p2p_start(network) == (True, "authorized")


def test_p2p_refuses_legacy_or_unconfigured_transport():
    core = make_core()
    core.permissions.values.update(network_send=True, network_receive=True)
    bootstrap = SecurityBootstrap(core)
    network = SimpleNamespace(
        scp1_enabled=False,
        scp1=object(),
        scp_identity=core.scp_identity,
    )
    allowed, reason = bootstrap.authorize_p2p_start(network)
    assert allowed is False
    assert "legacy" in reason


def test_requested_but_unavailable_smsa_blocks_readiness():
    core = make_core(smsa_requested=True, smsa=None)
    report = SecurityBootstrap(core).evaluate()
    assert report["ready"] is False
    assert "SMSA_INITIALIZATION_FAILED" in {
        item["code"] for item in report["findings"]
    }


def test_smsa_permission_mismatch_blocks_readiness():
    class SMSAStub:
        def check(self, capability):
            return False

    core = make_core(
        smsa_requested=True,
        smsa=SMSAStub(),
        smsa_permission_map={"network_send": "network.send"},
    )
    core.permissions.values["network_send"] = True
    report = SecurityBootstrap(core).evaluate()
    assert report["ready"] is False
    assert "SMSA_PERMISSION_MISMATCH" in {
        item["code"] for item in report["findings"]
    }


def test_p2p_rejects_identity_mismatch_with_core():
    core = make_core()
    bootstrap = SecurityBootstrap(core)
    network = SimpleNamespace(
        scp1_enabled=True,
        scp1=object(),
        scp_identity=SimpleNamespace(node_id="other-node", public_key="other-pub"),
    )
    core.permissions.values.update(network_send=True, network_receive=True)
    allowed, reason = bootstrap.authorize_p2p_start(network)
    assert allowed is False
    assert "does not match" in reason


def test_core_missing_security_bootstrap_fails_closed_for_p2p(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "SecurityBootstrap", None)
    sym = core.Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert sym.security_bootstrap is None
        assert not callable(sym.p2p.security_startup_guard)
        assert sym.p2p.start() is False
        events = sym.journal.all_events()
        assert events[-1]["type"] == "security.p2p_start_blocked"
    finally:
        assert sym.close() is True
