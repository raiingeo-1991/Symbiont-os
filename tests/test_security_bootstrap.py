from types import SimpleNamespace

from core.security_bootstrap import SecurityBootstrap, SecurityBootstrapContext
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


def make_context(**overrides):
    values = {
        "scp_identity": SimpleNamespace(node_id="node-a", public_key="pub"),
        "permissions": Gate(),
        "memory_integrity": Integrity(),
        "journal": Journal(),
        "p2p": SimpleNamespace(security_startup_guard=lambda _network: (True, "test")),
        "smsa_requested": False,
        "smsa": None,
        "smsa_bridge_error": None,
        "smsa_permission_map": {},
    }
    values.update(overrides)
    state = SimpleNamespace(**values)
    return SecurityBootstrapContext(
        get_scp_identity=lambda: state.scp_identity,
        get_permission_snapshot=(
            lambda: state.permissions.snapshot() if state.permissions is not None else None
        ),
        check_permission=(
            lambda capability: bool(
                state.permissions is not None and state.permissions.check(capability)
            )
        ),
        get_memory_integrity=lambda: state.memory_integrity,
        get_smsa_state=lambda: (
            state.smsa_requested, state.smsa, state.smsa_bridge_error,
            dict(state.smsa_permission_map),
        ),
        has_p2p_security_guard=lambda: callable(
            getattr(state.p2p, "security_startup_guard", None)
        ),
        has_security_journal=lambda: callable(getattr(state.journal, "append", None)),
    ), state


def test_bootstrap_reports_ready_with_identity_gate_and_journal():
    context, _state = make_context()
    report = SecurityBootstrap(context).evaluate()
    assert report["status"] == "READY"
    assert report["ready"] is True
    assert report["critical_count"] == 0


def test_missing_p2p_security_guard_blocks_bootstrap():
    context, _state = make_context(p2p=SimpleNamespace(security_startup_guard=None))
    report = SecurityBootstrap(context).evaluate()
    assert report["ready"] is False
    assert "P2P_SECURITY_GUARD_UNAVAILABLE" in {
        item["code"] for item in report["findings"]
    }


def test_missing_identity_blocks_bootstrap():
    context, _state = make_context(scp_identity=None)
    report = SecurityBootstrap(context).evaluate()
    assert report["status"] == "BLOCKED"
    assert report["ready"] is False
    assert "NODE_IDENTITY_UNAVAILABLE" in {
        item["code"] for item in report["findings"]
    }


def test_missing_memory_baseline_is_warning_not_silent_success():
    context, _state = make_context(memory_integrity=Integrity("BASELINE_MISSING"))
    report = SecurityBootstrap(context).evaluate()
    assert report["status"] == "WARNING"
    assert report["ready"] is True
    assert report["warning_count"] == 1


def test_p2p_requires_scp1_and_explicit_bidirectional_permissions():
    context, state = make_context()
    bootstrap = SecurityBootstrap(context)
    network = SimpleNamespace(
        scp1_enabled=True,
        scp1=object(),
        scp_identity=state.scp_identity,
    )
    allowed, reason = bootstrap.authorize_p2p_start(network)
    assert allowed is False
    assert "network_send" in reason

    state.permissions.values.update(network_send=True, network_receive=True)
    assert bootstrap.authorize_p2p_start(network) == (True, "authorized")


def test_p2p_refuses_legacy_or_unconfigured_transport():
    context, state = make_context()
    state.permissions.values.update(network_send=True, network_receive=True)
    bootstrap = SecurityBootstrap(context)
    network = SimpleNamespace(
        scp1_enabled=False,
        scp1=object(),
        scp_identity=state.scp_identity,
    )
    allowed, reason = bootstrap.authorize_p2p_start(network)
    assert allowed is False
    assert "legacy" in reason


def test_requested_but_unavailable_smsa_blocks_readiness():
    context, _state = make_context(smsa_requested=True, smsa=None)
    report = SecurityBootstrap(context).evaluate()
    assert report["ready"] is False
    assert "SMSA_INITIALIZATION_FAILED" in {
        item["code"] for item in report["findings"]
    }


def test_smsa_permission_mismatch_blocks_readiness():
    class SMSAStub:
        def check(self, capability):
            return False

    context, state = make_context(
        smsa_requested=True,
        smsa=SMSAStub(),
        smsa_permission_map={"network_send": "network.send"},
    )
    state.permissions.values["network_send"] = True
    report = SecurityBootstrap(context).evaluate()
    assert report["ready"] is False
    assert "SMSA_PERMISSION_MISMATCH" in {
        item["code"] for item in report["findings"]
    }


def test_p2p_rejects_identity_mismatch_with_core():
    context, state = make_context()
    bootstrap = SecurityBootstrap(context)
    network = SimpleNamespace(
        scp1_enabled=True,
        scp1=object(),
        scp_identity=SimpleNamespace(node_id="other-node", public_key="other-pub"),
    )
    state.permissions.values.update(network_send=True, network_receive=True)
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


def test_bootstrap_retains_only_narrow_context_not_core():
    context, state = make_context()
    bootstrap = SecurityBootstrap(context)
    assert bootstrap.context is context
    assert not hasattr(bootstrap, "core")
    assert not hasattr(context, "permissions")
    assert not hasattr(context, "memory_integrity")
    assert bootstrap.evaluate()["status"] == "READY"


def test_runtime_smsa_bridge_error_blocks_readiness():
    class SMSAStub:
        def check(self, _capability):
            return False

    context, state = make_context(
        smsa_requested=True,
        smsa=SMSAStub(),
        smsa_permission_map={"network_send": "network.send"},
    )
    state.permissions.values["network_send"] = False
    assert SecurityBootstrap(context).evaluate()["status"] == "READY"
    state.smsa_bridge_error = "RuntimeError"
    report = SecurityBootstrap(context).evaluate()
    assert report["status"] == "BLOCKED"
    assert "SMSA_BRIDGE_FAILED" in {item["code"] for item in report["findings"]}


def test_core_wires_bootstrap_context_without_capturing_core(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "SecurityBootstrap", SecurityBootstrap)
    sym = core.Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        context = sym.security_bootstrap.context
        assert isinstance(context, SecurityBootstrapContext)
        for field_name in (
            "get_scp_identity",
            "get_permission_snapshot",
            "check_permission",
            "get_memory_integrity",
            "get_smsa_state",
            "has_p2p_security_guard",
            "has_security_journal",
        ):
            callback = getattr(context, field_name)
            closure_values = [
                cell.cell_contents for cell in (getattr(callback, "__closure__", None) or ())
            ]
            assert all(value is not sym for value in closure_values)
        assert sym.security_bootstrap.evaluate()["status"] in {"READY", "WARNING"}
    finally:
        assert sym.close() is True
