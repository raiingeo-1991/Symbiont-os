"""Fail-closed security readiness checks for Symbiont Core.

This module deliberately does not create trust, grant capabilities, or enroll
Integrity baselines. Those are owner-controlled actions.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


@dataclass(frozen=True)
class SecurityFinding:
    code: str
    severity: str
    message: str


class SecurityBootstrap:
    VERSION = "SECURITY-BOOTSTRAP/1"

    # Capabilities that must never be enabled implicitly at startup.
    SENSITIVE_CAPABILITIES = (
        "microphone", "camera", "location_read", "sensor_read",
        "network_send", "network_receive", "payment_execute",
        "external_ai", "task_execution", "ambient_listen",
        "body_manage", "file_write",
    )

    def __init__(self, core: Any):
        self.core = core

    def evaluate(self) -> dict:
        findings: list[SecurityFinding] = []
        identity = getattr(self.core, "scp_identity", None)
        if identity is None or not getattr(identity, "node_id", None) or not getattr(identity, "public_key", None):
            findings.append(SecurityFinding(
                "NODE_IDENTITY_UNAVAILABLE", "critical",
                "SCP-1 node identity is unavailable; authenticated networking is disabled",
            ))

        gate = getattr(self.core, "permissions", None)
        if gate is None:
            findings.append(SecurityFinding(
                "PERMISSION_GATE_UNAVAILABLE", "critical",
                "Core permission gate is unavailable",
            ))
            permissions = {}
        else:
            permissions = gate.snapshot()
            for capability in self.SENSITIVE_CAPABILITIES:
                if permissions.get(capability, False):
                    findings.append(SecurityFinding(
                        "SENSITIVE_CAPABILITY_ENABLED", "warning",
                        f"Sensitive capability is enabled: {capability}",
                    ))

        integrity = getattr(self.core, "memory_integrity", None)
        if integrity is None:
            findings.append(SecurityFinding(
                "MEMORY_INTEGRITY_UNAVAILABLE", "warning",
                "Memory integrity verifier is unavailable",
            ))
        else:
            try:
                state = integrity.baseline_status()
                status = str(state.get("status", "UNKNOWN"))
                if status != "VALID":
                    findings.append(SecurityFinding(
                        "MEMORY_BASELINE_" + status, "warning",
                        "Memory integrity baseline is not verified; owner enrollment or repair is required",
                    ))
            except Exception as exc:
                findings.append(SecurityFinding(
                    "MEMORY_INTEGRITY_CHECK_FAILED", "warning",
                    f"Memory integrity check failed: {type(exc).__name__}",
                ))

        # SMSA is an optional compatibility facade, but when explicitly
        # requested its initialization and runtime mirror must be healthy.
        if getattr(self.core, "smsa_requested", False):
            smsa = getattr(self.core, "smsa", None)
            if smsa is None:
                findings.append(SecurityFinding(
                    "SMSA_INITIALIZATION_FAILED", "critical",
                    "SMSA was explicitly requested but is unavailable",
                ))
            else:
                bridge_error = getattr(self.core, "smsa_bridge_error", None)
                if bridge_error:
                    findings.append(SecurityFinding(
                        "SMSA_BRIDGE_FAILED", "critical",
                        "SMSA capability mirror reported an error",
                    ))
                else:
                    mapping = getattr(self.core, "smsa_permission_map", {})
                    try:
                        for core_capability, smsa_capability in mapping.items():
                            core_value = permissions.get(core_capability)
                            smsa_value = smsa.check(smsa_capability)
                            if not isinstance(core_value, bool) or bool(smsa_value) != core_value:
                                findings.append(SecurityFinding(
                                    "SMSA_PERMISSION_MISMATCH", "critical",
                                    "Core and SMSA capability states differ",
                                ))
                                break
                    except Exception as exc:
                        findings.append(SecurityFinding(
                            "SMSA_BRIDGE_CHECK_FAILED", "critical",
                            f"SMSA capability mirror check failed: {type(exc).__name__}",
                        ))

        network = getattr(self.core, "p2p", None)
        if network is None or not callable(
            getattr(network, "security_startup_guard", None)
        ):
            findings.append(SecurityFinding(
                "P2P_SECURITY_GUARD_UNAVAILABLE", "critical",
                "P2P network is not connected to a callable SecurityBootstrap guard",
            ))

        journal = getattr(self.core, "journal", None)
        if journal is None or not callable(getattr(journal, "append", None)):
            findings.append(SecurityFinding(
                "SECURITY_JOURNAL_UNAVAILABLE", "critical",
                "Security event journal is unavailable",
            ))

        critical = [item for item in findings if item.severity == "critical"]
        return {
            "version": self.VERSION,
            "status": "BLOCKED" if critical else ("WARNING" if findings else "READY"),
            "ready": not critical,
            "critical_count": len(critical),
            "warning_count": sum(item.severity == "warning" for item in findings),
            "findings": [asdict(item) for item in findings],
        }

    def authorize_p2p_start(self, network) -> tuple[bool, str]:
        report = self.evaluate()
        if not report["ready"]:
            return False, "Security bootstrap blocked: " + ", ".join(
                item["code"] for item in report["findings"]
                if item["severity"] == "critical"
            )
        if not getattr(network, "scp1_enabled", False):
            return False, "SCP-1 P2P is not enabled; refusing legacy network startup"
        if getattr(network, "scp1", None) is None:
            return False, "SCP-1 ZeroTrust is unavailable"
        network_identity = getattr(network, "scp_identity", None)
        core_identity = getattr(self.core, "scp_identity", None)
        if network_identity is None or core_identity is None:
            return False, "SCP-1 node identity is unavailable"
        if (
            getattr(network_identity, "node_id", None)
            != getattr(core_identity, "node_id", None)
            or getattr(network_identity, "public_key", None)
            != getattr(core_identity, "public_key", None)
        ):
            return False, "P2P identity does not match the Core node identity"
        gate = getattr(self.core, "permissions", None)
        if gate is None or not gate.check("network_send") or not gate.check("network_receive"):
            return False, "network_send and network_receive must both be explicitly granted"
        return True, "authorized"
