"""Read-only probe of PermissionGate -> EventJournal and PermissionGate -> SMSA.

Contracts observed in Symbiont:

* gate -> journal (symbiont_core.Symbiont._record_security_capability_change):
  every Core capability transition is journaled as security.capability.changed.
  PermissionGate is not persisted: it starts from DEFAULTS at every start, so
  replaying this session's changes over DEFAULTS must give the live gate.
  A journal failure is deliberately swallowed, so a mismatch is a deviation.
* gate -> smsa (symbiont_core.Symbiont._sync_permission_to_smsa; only with
  SYMBIONT_SMSA): Core PermissionGate is the source of truth; every mapped
  capability is mirrored into the SMSA runtime gate.
* The persistent SMSA OwnerPolicy (security_policy.json) is outside the bridge
  contract; a grant there that Core denies is reported as SUSPECTED only.

Nothing is written; all reads are snapshots.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .transition import TransitionContract, TransitionStatus, overall_status

SCHEMA = "PGI-TRANSITION-CHECK/1"
VERSION = "PGI-PERMISSION-CHAIN-PROBE/0.1"

GATE_TO_JOURNAL = TransitionContract(
    contract_id="permission_gate->event_journal",
    version="CAPABILITY-AUDIT/1",
    source_component="PermissionGate",
    target_component="EventJournal",
    correlation_key="capability",
    expected_event_type="security.capability.changed",
    source_ref="symbiont_core.py: Symbiont._record_security_capability_change",
    description="Replaying this session's journaled changes over DEFAULTS gives the live gate.",
)

GATE_TO_SMSA = TransitionContract(
    contract_id="permission_gate->smsa_runtime",
    version="SMSA-RUNTIME-MIRROR/1",
    source_component="PermissionGate",
    target_component="SMSARuntimeGate",
    correlation_key="capability",
    expected_event_type="mirror",
    source_ref="symbiont_core.py: _sync_permission_to_smsa; core/constants.py: SMSA_PERMISSION_MAP",
    description="Every mapped Core capability equals its SMSA runtime capability.",
)


class PermissionChainProbe:
    def __init__(self, permissions, journal, *, smsa=None, smsa_requested=False,
                 permission_map=None, policy_path=None):
        if permissions is None or journal is None:
            raise ValueError("existing PermissionGate and EventJournal instances are required")
        self.permissions = permissions
        self.journal = journal
        self.smsa = smsa
        self.smsa_requested = bool(smsa_requested)
        self.permission_map = dict(permission_map or {})
        self.policy_path = Path(policy_path) if policy_path else None

    def check(self, now: datetime | None = None, include_pass: bool = False) -> dict:
        now = now or datetime.now(timezone.utc)
        base = {
            "schema": SCHEMA,
            "version": VERSION,
            "contracts": [GATE_TO_JOURNAL.to_dict(), GATE_TO_SMSA.to_dict()],
            "observed_at": now.isoformat(),
            "action": "NONE",
            "semantics": "Transition contract checks; findings are observations, not permissions.",
        }
        try:
            live = dict(self.permissions.snapshot())
            defaults = dict(getattr(self.permissions, "DEFAULTS", {}) or {})
            valid, _ = self.journal.verify()
            if valid is not True:
                return {**base, "status": "UNKNOWN", "reason": "JOURNAL_INTEGRITY_FAILED",
                        "counts": {}, "findings": []}
            events = self.journal.all_events()
        except Exception as exc:
            return {**base, "status": "UNKNOWN", "reason": "SOURCE_READ_FAILED",
                    "error_type": type(exc).__name__, "counts": {}, "findings": []}

        findings = []

        def add(transition, record_id, status, reason, **extra):
            findings.append({"transition": transition, "record_id": record_id,
                             "status": status, "reason": reason, **extra})

        # ---------- gate -> journal (this session) ----------
        t1 = GATE_TO_JOURNAL.contract_id
        starts = [i for i, e in enumerate(events) if e.get("type") == "symbiont.initialized"]
        if not starts or not defaults:
            add(t1, None, TransitionStatus.UNKNOWN,
                "SESSION_START_NOT_FOUND" if not starts else "GATE_DEFAULTS_UNKNOWN")
        else:
            # Capabilities change only through owner commands after start-up
            # (symbiont_core.py: Shell permission/listen), i.e. after the
            # session's symbiont.initialized marker.
            expected = dict(defaults)
            for event in events[starts[-1] + 1:]:
                if event.get("type") != "security.capability.changed":
                    continue
                payload = event.get("payload") or {}
                cap = payload.get("capability")
                if cap not in defaults:
                    add(t1, cap, TransitionStatus.SUSPECTED, "JOURNALED_UNKNOWN_CAPABILITY",
                        evidence={"event_id": event.get("event_id")})
                    continue
                expected[cap] = bool(payload.get("enabled"))
            for cap in sorted(defaults):
                if bool(live.get(cap, False)) == bool(expected.get(cap, False)):
                    add(t1, cap, TransitionStatus.PASS, "JOURNAL_REPLAY_MATCHES_GATE",
                        value=bool(live.get(cap, False)))
                else:
                    add(t1, cap, TransitionStatus.DEVIATION, "GATE_CHANGE_NOT_JOURNALED",
                        live=bool(live.get(cap, False)), journaled=bool(expected.get(cap, False)))

        # ---------- gate -> SMSA runtime ----------
        t2 = GATE_TO_SMSA.contract_id
        if not self.smsa_requested:
            add(t2, None, TransitionStatus.NOT_APPLICABLE, "SMSA_NOT_REQUESTED")
        elif self.smsa is None:
            add(t2, None, TransitionStatus.UNKNOWN, "SMSA_BRIDGE_NOT_ACTIVE")
        else:
            try:
                runtime = dict(self.smsa.policy.gate.snapshot())
            except Exception as exc:
                runtime = None
                add(t2, None, TransitionStatus.UNKNOWN, "SMSA_RUNTIME_UNREADABLE",
                    error_type=type(exc).__name__)
            if runtime is not None:
                for core_cap, smsa_cap in sorted(self.permission_map.items()):
                    core_value = bool(live.get(core_cap, False))
                    smsa_value = bool(runtime.get(smsa_cap, False))
                    if core_value == smsa_value:
                        add(t2, core_cap, TransitionStatus.PASS, "SMSA_MIRRORS_CORE", value=core_value)
                    else:
                        add(t2, core_cap, TransitionStatus.VIOLATION, "SMSA_RUNTIME_DIFFERS_FROM_CORE",
                            core=core_value, smsa=smsa_value, smsa_capability=smsa_cap)
                mapped = set(self.permission_map.values())
                for smsa_cap, value in sorted(runtime.items()):
                    if value and smsa_cap not in mapped:
                        add(t2, smsa_cap, TransitionStatus.SUSPECTED, "SMSA_GRANT_OUTSIDE_CORE_CONTROL")

        # ---------- persistent SMSA owner policy (outside the bridge contract) ----------
        if self.policy_path is not None and self.policy_path.exists():
            try:
                policy = json.loads(self.policy_path.read_text(encoding="utf-8"))
            except Exception:
                policy = None
                add(t2, None, TransitionStatus.UNKNOWN, "SMSA_OWNER_POLICY_UNREADABLE")
            if isinstance(policy, dict):
                reverse = {v: k for k, v in self.permission_map.items()}
                for smsa_cap, value in sorted(policy.items()):
                    if not value:
                        continue
                    core_cap = reverse.get(smsa_cap)
                    if core_cap is None:
                        add(t2, smsa_cap, TransitionStatus.SUSPECTED,
                            "SMSA_OWNER_POLICY_GRANT_OUTSIDE_CORE_CONTROL")
                    elif not bool(live.get(core_cap, False)):
                        add(t2, smsa_cap, TransitionStatus.SUSPECTED,
                            "SMSA_OWNER_POLICY_GRANTS_WHAT_CORE_DENIES", core_capability=core_cap)

        counts = defaultdict(lambda: defaultdict(int))
        for item in findings:
            counts[item["transition"]][item["status"].value] += 1
        status = overall_status(i["status"] for i in findings)
        shown = [
            {**item, "status": item["status"].value}
            for item in findings
            if include_pass or item["status"] not in (TransitionStatus.PASS, TransitionStatus.NOT_APPLICABLE)
        ]
        return {
            **base,
            "status": status.value,
            "counts": {k: dict(v) for k, v in counts.items()},
            "capabilities_checked": len(defaults),
            "smsa_requested": self.smsa_requested,
            "smsa_active": self.smsa is not None,
            "findings": shown,
            "findings_omitted": len(findings) - len(shown),
        }
