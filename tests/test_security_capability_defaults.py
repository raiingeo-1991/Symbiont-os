from symbiont_core import PermissionGate
from core.security_bootstrap import SecurityBootstrap, SecurityBootstrapContext
from types import SimpleNamespace


def test_file_write_is_denied_by_default():
    gate = PermissionGate()
    assert gate.check("file_write") is False


def test_bootstrap_reports_explicitly_enabled_file_write():
    gate = PermissionGate()
    gate.allow("file_write")
    context = SecurityBootstrapContext(
        get_scp_identity=lambda: SimpleNamespace(node_id="node-a", public_key="pub"),
        get_permission_snapshot=gate.snapshot,
        check_permission=gate.check,
        get_memory_integrity=lambda: SimpleNamespace(
            baseline_status=lambda: {"status": "VALID"}
        ),
        get_smsa_state=lambda: (False, None, None, {}),
        has_p2p_security_guard=lambda: True,
        has_security_journal=lambda: True,
    )
    report = SecurityBootstrap(context).evaluate()
    assert any(
        item["code"] == "SENSITIVE_CAPABILITY_ENABLED"
        and "file_write" in item["message"]
        for item in report["findings"]
    )
