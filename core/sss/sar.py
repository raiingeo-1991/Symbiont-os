"""SAR — Symbiont Autonomous Resilience: the pure evaluator (WP-SAR-01.6, 02.0).

(snapshot, request, policy) -> decision. No I/O and no authority: a decision is
advice with authority "NONE" and no execution command. Evidence comes from the
checks the Core already has (core/sss/sar_shadow.py); this file only decides.

Ported from the WP-SAR-02.0 prototype with three fixes against WP-SAR-01.6:

1. Requirements come from the policy for the (from, to) pair. The prototype took
   ``requires_owner`` from the request, so a request could skip the owner for
   ISOLATED -> RECOVERY.
2. RECOVERY -> NORMAL needs a verified post-recovery check (and the owner). The
   prototype allowed it on clean evidence alone.
3. Every request names who asked. SAFE_STOP is entered only by a deterministic
   trigger named in the policy, never by a request as such; a Navigator proposal
   is advice and never changes the state. In the prototype any request for
   SAFE_STOP set the sticky latch that only the owner can clear.

A request that cannot be accepted (wrong requester, not allow-listed, SAFE_STOP
without a trigger) is REJECTed without touching the gate, so a bad proposal can
neither widen nor freeze the system.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any, FrozenSet, Mapping, Optional, Tuple

# Trust state of the system (operational_state). Ordered for display only.
NORMAL = "NORMAL"
DEGRADED = "DEGRADED"
ISOLATED = "ISOLATED"
RECOVERY = "RECOVERY"
SAFE_STOP = "SAFE_STOP"
STATES = (NORMAL, DEGRADED, ISOLATED, RECOVERY, SAFE_STOP)

GATE_OPEN = "OPEN"
GATE_HOLD = "HOLD"
LATCH_CLEAR = "CLEAR"
LATCH_SAFE_STOP = "SAFE_STOP"

# Who asked for a transition. NAVIGATOR proposals are advice only: a transition
# is never made on a Navigator proposal alone (WP-SAR-01.6, section 7).
CORE_POLICY = "CORE_POLICY"
SYSTEM_EVENT = "SYSTEM_EVENT"
OWNER = "OWNER"
NAVIGATOR = "NAVIGATOR"
REQUESTERS = (CORE_POLICY, SYSTEM_EVENT, OWNER, NAVIGATOR)

# Verdicts (section 8.3).
ACCEPT = "ACCEPT"
REJECT = "REJECT"
HOLD = "HOLD"
NO_CHANGE = "NO_CHANGE"

# Evidence statuses: the PGI TransitionStatus vocabulary.
PASS = "PASS"
DELAYED = "DELAYED"
DEVIATION = "DEVIATION"
VIOLATION = "VIOLATION"
SUSPECTED = "SUSPECTED"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"
EVIDENCE_STATUSES = (PASS, DELAYED, DEVIATION, VIOLATION, SUSPECTED, UNKNOWN, NOT_APPLICABLE)

# Availability: what the system can reach, a separate axis from trust.
ONLINE = "ONLINE"          # external AI configured and last use did not fail
LIMITED = "LIMITED"        # external AI configured, but its last use failed
AUTONOMOUS = "AUTONOMOUS"  # no external AI: local functions only
AVAILABILITY = (ONLINE, LIMITED, AUTONOMOUS)


@dataclass(frozen=True)
class Evidence:
    source: str
    status: str
    observed_at: Optional[datetime]
    critical: bool = False
    verified: bool = False
    detail: str = ""


@dataclass(frozen=True)
class OwnerApproval:
    decision: str            # "APPROVE" or anything else
    plan_hash: str
    evidence_digest: str
    scope: str
    policy_version: str
    expires_at: datetime
    decision_id: str


@dataclass(frozen=True)
class ResilienceSnapshot:
    operational_state: str
    decision_gate: str
    safety_latch: str
    evidence: Tuple[Evidence, ...]
    now: datetime
    policy_version: str
    scope: str = "GLOBAL"
    plan_hash: str = ""
    witness_state: str = "UNAVAILABLE"
    witness_class: str = "NONE"
    owner_approval: Optional[OwnerApproval] = None

    @property
    def evidence_digest(self) -> str:
        return digest([
            {"source": e.source, "status": e.status, "critical": e.critical,
             "verified": e.verified,
             "observed_at": e.observed_at.isoformat() if e.observed_at else None}
            for e in sorted(self.evidence, key=lambda item: item.source)
        ])

    @property
    def snapshot_digest(self) -> str:
        return digest({
            "operational_state": self.operational_state,
            "decision_gate": self.decision_gate,
            "safety_latch": self.safety_latch,
            "policy_version": self.policy_version,
            "scope": self.scope,
            "witness": [self.witness_state, self.witness_class],
            "evidence_digest": self.evidence_digest,
            "now": self.now.isoformat() if self.now else None,
        })


@dataclass(frozen=True)
class TransitionRequest:
    """What is asked for. It carries no requirements of its own: those come
    from the policy for the (from, to) pair, so a request cannot waive them."""
    target_state: str
    requested_by: str
    reason: str = ""
    # For SAFE_STOP only: the deterministic trigger from policy.safe_stop_triggers.
    trigger: str = ""


@dataclass(frozen=True)
class TransitionDecision:
    verdict: str
    from_state: str
    to_state: str
    decision_gate: str
    safety_latch: str
    reason_codes: Tuple[str, ...]
    requested_by: str
    policy_version: str
    snapshot_digest: str
    required_confirmations: Tuple[str, ...] = field(default_factory=tuple)
    authority: str = "NONE"
    execution_command: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["reason_codes"] = list(self.reason_codes)
        data["required_confirmations"] = list(self.required_confirmations)
        return data


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- policy

POLICY_VERSION = "SAR-POLICY/1"


@dataclass(frozen=True)
class Requirements:
    automatic: bool = False            # may CORE_POLICY/SYSTEM_EVENT make it alone?
    owner: bool = False                # a valid owner approval bound to this snapshot
    independent_witness: bool = False  # a witness outside this device
    post_check: bool = False           # a verified post-recovery check (source below)
    needs_violation: bool = False      # a verified critical violation must be present
    needs_finding: bool = False        # a deterministic degradation finding must be present
    needs_clean: bool = False          # every source clean: no findings left


def _transitions():
    return MappingProxyType({
        (NORMAL, DEGRADED): Requirements(automatic=True, needs_finding=True),
        (NORMAL, ISOLATED): Requirements(automatic=True, needs_violation=True),
        (DEGRADED, ISOLATED): Requirements(automatic=True, needs_violation=True),
        (DEGRADED, NORMAL): Requirements(automatic=True, needs_clean=True),
        (RECOVERY, ISOLATED): Requirements(automatic=True, needs_violation=True),
        (ISOLATED, RECOVERY): Requirements(owner=True),
        (RECOVERY, NORMAL): Requirements(owner=True, post_check=True, needs_clean=True),
    })


@dataclass(frozen=True)
class SARPolicy:
    version: str = POLICY_VERSION
    critical_sources: FrozenSet[str] = frozenset({
        "event_journal", "immune_memory", "sis_ledger", "law",
    })
    # Seconds an observation stays fresh. A critical source without a TTL is a
    # policy gap and holds the gate (section 6).
    ttl_seconds: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({
        "event_journal": 600, "immune_memory": 600, "sis_ledger": 600, "law": 600,
        "evidence_delivery": 600, "continuity": 600, "immunity_worker": 86400,
        "evidence_listener": 600, "recovery_post_check": 900,
    }))
    transitions: Mapping[tuple, Requirements] = field(default_factory=_transitions)
    # SAFE_STOP is entered only by a deterministic fail-safe rule named here.
    # Version 1 names none: nothing in the shadow phase may set the sticky latch.
    safe_stop_triggers: FrozenSet[str] = frozenset()
    independent_witness_classes: FrozenSet[str] = frozenset({
        "REMOTE_DEVICE", "INDEPENDENT_NODE", "INDEPENDENT_OPERATOR",
    })
    post_check_source: str = "recovery_post_check"


# ---------------------------------------------------------------- evaluator

CLOCK_SKEW_SECONDS = 5


def _aware(moment) -> bool:
    return moment is not None and moment.tzinfo is not None and moment.utcoffset() is not None


@dataclass(frozen=True)
class Assessment:
    hard: tuple          # reasons that hold the gate (critical evidence problems)
    findings: tuple      # non-critical findings: grounds for DEGRADED
    violations: tuple    # sources with a verified violation: grounds for ISOLATED
    duplicates: tuple


def assess(snapshot: ResilienceSnapshot, policy: SARPolicy) -> Assessment:
    hard, findings, violations, duplicates = [], [], [], []
    by_source = {}
    for item in snapshot.evidence:
        if item.source in by_source:
            duplicates.append("DUPLICATE_EVIDENCE_SOURCE:" + item.source)
        by_source[item.source] = item
    now = snapshot.now

    def age_problem(source, item, critical):
        if not _aware(item.observed_at):
            return "INVALID_TIME" if critical else "STALE"
        ttl = policy.ttl_seconds.get(source)
        if ttl is None or ttl < 0:
            return "TTL_UNDEFINED" if critical else None
        age = (now - item.observed_at).total_seconds()
        if age < -CLOCK_SKEW_SECONDS:
            return "FUTURE_TIME"
        if age > ttl:
            return "STALE"
        return None

    for source in sorted(policy.critical_sources):
        item = by_source.get(source)
        if item is None:
            hard.append("CRITICAL_EVIDENCE_MISSING:" + source)
            continue
        status = item.status if item.status in EVIDENCE_STATUSES else UNKNOWN
        if status == VIOLATION and item.verified:
            violations.append(source)
            hard.append("CRITICAL_VERIFIED_VIOLATION:" + source)
        elif status == VIOLATION:
            hard.append("CRITICAL_EVIDENCE_UNVERIFIED:" + source)
        elif status in (UNKNOWN, SUSPECTED, NOT_APPLICABLE):
            hard.append(f"CRITICAL_EVIDENCE_UNCERTAIN:{source}:{status}")
        elif status == DEVIATION:
            hard.append("CRITICAL_EVIDENCE_DEVIATION:" + source)
        elif status == DELAYED:
            findings.append("DELAYED:" + source)
        elif status == PASS and not item.verified:
            hard.append("CRITICAL_EVIDENCE_UNVERIFIED:" + source)
        problem = age_problem(source, item, True)
        if problem:
            hard.append(f"CRITICAL_EVIDENCE_{problem}:{source}")

    for source, item in sorted(by_source.items()):
        if source in policy.critical_sources or source == policy.post_check_source:
            continue
        status = item.status if item.status in EVIDENCE_STATUSES else UNKNOWN
        if status == VIOLATION and item.verified:
            violations.append(source)
        if status not in (PASS, NOT_APPLICABLE):
            findings.append(f"{status}:{source}")
        elif status == PASS and age_problem(source, item, False) == "STALE":
            findings.append("STALE:" + source)

    return Assessment(tuple(hard), tuple(findings), tuple(violations), tuple(duplicates))


def _owner_reasons(snapshot: ResilienceSnapshot, policy: SARPolicy) -> list:
    approval = snapshot.owner_approval
    if approval is None:
        return ["OWNER_APPROVAL_REQUIRED"]
    reasons = []
    if approval.decision != "APPROVE":
        reasons.append("OWNER_APPROVAL_NOT_APPROVED")
    if approval.plan_hash != snapshot.plan_hash:
        reasons.append("OWNER_APPROVAL_PLAN_HASH_MISMATCH")
    if approval.evidence_digest != snapshot.evidence_digest:
        reasons.append("OWNER_APPROVAL_EVIDENCE_DIGEST_MISMATCH")
    if approval.scope != snapshot.scope:
        reasons.append("OWNER_APPROVAL_SCOPE_MISMATCH")
    if approval.policy_version != policy.version:
        reasons.append("OWNER_APPROVAL_POLICY_VERSION_MISMATCH")
    if not _aware(approval.expires_at) or approval.expires_at <= snapshot.now:
        reasons.append("OWNER_APPROVAL_EXPIRED_OR_INVALID_TIME")
    return reasons


def _post_check_ok(snapshot: ResilienceSnapshot, policy: SARPolicy) -> bool:
    for item in snapshot.evidence:
        if item.source != policy.post_check_source:
            continue
        if item.status != PASS or not item.verified or not _aware(item.observed_at):
            return False
        ttl = policy.ttl_seconds.get(item.source)
        age = (snapshot.now - item.observed_at).total_seconds()
        return ttl is not None and -CLOCK_SKEW_SECONDS <= age <= ttl
    return False


def evaluate(snapshot: ResilienceSnapshot, request: TransitionRequest,
             policy: Optional[SARPolicy] = None) -> TransitionDecision:
    """Evaluate one proposed transition. Pure: no side effects, no authority."""
    policy = policy or SARPolicy()
    current = snapshot.operational_state
    gate = snapshot.decision_gate
    latch = snapshot.safety_latch
    try:
        snapshot_digest = snapshot.snapshot_digest
    except Exception:
        snapshot_digest = ""

    def decide(verdict, to_state, new_gate, new_latch, reasons, confirmations=()):
        return TransitionDecision(
            verdict=verdict, from_state=current, to_state=to_state,
            decision_gate=new_gate, safety_latch=new_latch,
            reason_codes=tuple(sorted(set(reasons))),
            requested_by=str(request.requested_by), policy_version=policy.version,
            snapshot_digest=snapshot_digest,
            required_confirmations=tuple(confirmations),
        )

    # The snapshot itself must be sound, otherwise nothing is decided (fail closed).
    if snapshot.policy_version != policy.version:
        return decide(HOLD, current, GATE_HOLD, latch, ["POLICY_VERSION_MISMATCH"])
    if current not in STATES:
        return decide(HOLD, current, GATE_HOLD, latch, ["INVALID_OPERATIONAL_STATE"])
    if gate not in (GATE_OPEN, GATE_HOLD):
        return decide(HOLD, current, GATE_HOLD, latch, ["INVALID_DECISION_GATE"])
    if latch not in (LATCH_CLEAR, LATCH_SAFE_STOP):
        return decide(HOLD, current, GATE_HOLD, LATCH_SAFE_STOP, ["INVALID_SAFETY_LATCH"])
    if not _aware(snapshot.now):
        return decide(HOLD, current, GATE_HOLD, latch, ["INVALID_EVALUATION_TIME"])

    # The sticky latch: no request of any kind clears SAFE_STOP.
    if latch == LATCH_SAFE_STOP or current == SAFE_STOP:
        return decide(HOLD, SAFE_STOP, GATE_HOLD, LATCH_SAFE_STOP, ["SAFE_STOP_LATCHED"])

    # A request that cannot be accepted leaves the gate exactly as it was.
    if request.requested_by not in REQUESTERS:
        return decide(REJECT, current, gate, latch, ["INVALID_REQUESTER"])
    if request.target_state not in STATES:
        return decide(REJECT, current, gate, latch, ["INVALID_TARGET_STATE"])
    if request.requested_by == NAVIGATOR:
        return decide(REJECT, current, gate, latch, ["NAVIGATOR_PROPOSAL_IS_ADVICE_ONLY"])

    found = assess(snapshot, policy)
    if found.duplicates:
        return decide(HOLD, current, GATE_HOLD, latch, found.duplicates)

    if request.target_state == SAFE_STOP:
        if (request.requested_by in (CORE_POLICY, SYSTEM_EVENT)
                and request.trigger in policy.safe_stop_triggers and found.violations):
            return decide(ACCEPT, SAFE_STOP, GATE_HOLD, LATCH_SAFE_STOP,
                          ["SAFE_STOP_TRIGGER:" + request.trigger], ("MACHINE",))
        return decide(REJECT, current, gate, latch, ["SAFE_STOP_REQUIRES_DETERMINISTIC_TRIGGER"])

    if request.target_state == current:
        if current == ISOLATED:
            return decide(NO_CHANGE, current, GATE_HOLD, latch,
                          list(found.hard) + ["ISOLATED_AWAITS_OWNER_RECOVERY"])
        if found.hard:
            return decide(HOLD, current, GATE_HOLD, latch, found.hard)
        return decide(NO_CHANGE, current, GATE_OPEN, latch,
                      list(found.findings) or ["EVIDENCE_ACCEPTABLE"])

    requirements = policy.transitions.get((current, request.target_state))
    if requirements is None:
        return decide(REJECT, current, gate, latch, ["TRANSITION_NOT_ALLOWLISTED"])
    if not requirements.automatic and not requirements.owner:
        return decide(REJECT, current, gate, latch, ["POLICY_INCOMPLETE"])

    # Isolation narrows the system: a verified violation is enough, whatever else is wrong.
    if requirements.needs_violation:
        if found.violations:
            return decide(ACCEPT, request.target_state, GATE_HOLD, latch,
                          ["VERIFIED_VIOLATION:" + s for s in found.violations], ("MACHINE",))
        return decide(REJECT, current, gate, latch, ["ISOLATION_REQUIRES_VERIFIED_VIOLATION"])

    # Anything that does not narrow needs sound critical evidence first.
    if found.hard:
        return decide(HOLD, current, GATE_HOLD, latch, found.hard)

    confirmations = ["MACHINE"]
    unmet = []
    if requirements.owner:
        confirmations.append("OWNER")
        unmet += _owner_reasons(snapshot, policy)
    if requirements.independent_witness:
        confirmations.append("INDEPENDENT_WITNESS")
        if (snapshot.witness_state != "VALID"
                or snapshot.witness_class not in policy.independent_witness_classes):
            unmet.append("INDEPENDENT_WITNESS_REQUIRED")
    if requirements.post_check and not _post_check_ok(snapshot, policy):
        unmet.append("POST_RECOVERY_CHECK_REQUIRED")
    if unmet:
        return decide(HOLD, current, GATE_HOLD, latch, unmet, confirmations)

    if requirements.needs_clean and found.findings:
        return decide(REJECT, current, GATE_OPEN, latch,
                      list(found.findings) + ["REQUIRES_CLEAN_EVIDENCE"], confirmations)
    if requirements.needs_finding and not found.findings:
        return decide(REJECT, current, GATE_OPEN, latch, ["DEGRADATION_REQUIRES_FINDING"],
                      confirmations)

    reasons = list(found.findings) if found.findings else ["POLICY_CHECKS_PASSED"]
    return decide(ACCEPT, request.target_state, GATE_OPEN, latch, reasons, confirmations)


def plan_request(snapshot: ResilienceSnapshot, policy: Optional[SARPolicy] = None) -> TransitionRequest:
    """The deterministic rule: which transition the evidence itself calls for.

    Only narrowing moves and the re-checked return DEGRADED -> NORMAL are
    planned automatically. ISOLATED and RECOVERY are left only by the owner.
    """
    policy = policy or SARPolicy()
    current = snapshot.operational_state
    found = assess(snapshot, policy)
    if found.violations and current in (NORMAL, DEGRADED, RECOVERY):
        return TransitionRequest(ISOLATED, SYSTEM_EVENT, "verified violation")
    if current == NORMAL and found.findings and not found.hard:
        return TransitionRequest(DEGRADED, SYSTEM_EVENT, "non-critical finding")
    if current == DEGRADED and not found.findings and not found.hard:
        return TransitionRequest(NORMAL, CORE_POLICY, "re-check is clean")
    return TransitionRequest(current, CORE_POLICY, "re-evaluate")
