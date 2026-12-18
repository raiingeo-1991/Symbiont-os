"""SAR evaluator against the WP-SAR-01.6 transition table (section 7).

Includes the three fixes over the WP-SAR-02.0 prototype: requirements come from
the policy, RECOVERY -> NORMAL needs a post-check, SAFE_STOP only by a
deterministic trigger and a Navigator proposal never changes anything.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from core.sss.sar import (
    ACCEPT, CORE_POLICY, DEGRADED, DEVIATION, GATE_HOLD, GATE_OPEN, HOLD, ISOLATED,
    LATCH_CLEAR, LATCH_SAFE_STOP, NAVIGATOR, NO_CHANGE, NORMAL, OWNER, PASS, RECOVERY,
    REJECT, SAFE_STOP, SYSTEM_EVENT, UNKNOWN, VIOLATION, Evidence, OwnerApproval,
    ResilienceSnapshot, SARPolicy, TransitionRequest, evaluate, plan_request,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
POLICY = SARPolicy()
CRITICAL = ("event_journal", "immune_memory", "sis_ledger", "law")


def ev(source, status=PASS, critical=None, verified=True, age=0):
    return Evidence(source, status, NOW - timedelta(seconds=age),
                    critical=source in CRITICAL if critical is None else critical, verified=verified)


def clean(*extra):
    return tuple(ev(s) for s in CRITICAL) + tuple(extra)


def snap(state=NORMAL, evidence=None, gate=GATE_OPEN, latch=LATCH_CLEAR, **kw):
    return ResilienceSnapshot(state, gate, latch, clean() if evidence is None else evidence,
                              NOW, POLICY.version, **kw)


def ask(target, by=CORE_POLICY, trigger=""):
    return TransitionRequest(target, by, trigger=trigger)


def approval(snapshot, **changes):
    base = OwnerApproval("APPROVE", snapshot.plan_hash, snapshot.evidence_digest, snapshot.scope,
                         POLICY.version, NOW + timedelta(minutes=10), "d-1")
    return replace(base, **changes)


# ---------------------------------------------------------------- the three fixes

def test_fix1_request_cannot_waive_the_owner_for_isolated_to_recovery():
    decision = evaluate(snap(ISOLATED), ask(RECOVERY, CORE_POLICY), POLICY)
    assert decision.verdict == HOLD
    assert "OWNER_APPROVAL_REQUIRED" in decision.reason_codes
    assert decision.to_state == ISOLATED


def test_fix1_owner_approval_bound_to_the_snapshot_allows_recovery():
    base = snap(ISOLATED, plan_hash="p" * 64)
    with_approval = replace(base, owner_approval=approval(base))
    decision = evaluate(with_approval, ask(RECOVERY, OWNER), POLICY)
    assert decision.verdict == ACCEPT and decision.to_state == RECOVERY
    assert "OWNER" in decision.required_confirmations


@pytest.mark.parametrize("field,value,code", [
    ("decision", "DENY", "OWNER_APPROVAL_NOT_APPROVED"),
    ("plan_hash", "x" * 64, "OWNER_APPROVAL_PLAN_HASH_MISMATCH"),
    ("evidence_digest", "y" * 64, "OWNER_APPROVAL_EVIDENCE_DIGEST_MISMATCH"),
    ("scope", "OTHER", "OWNER_APPROVAL_SCOPE_MISMATCH"),
    ("policy_version", "OLD", "OWNER_APPROVAL_POLICY_VERSION_MISMATCH"),
    ("expires_at", NOW - timedelta(seconds=1), "OWNER_APPROVAL_EXPIRED_OR_INVALID_TIME"),
])
def test_fix1_owner_approval_must_match_exactly(field, value, code):
    base = snap(ISOLATED, plan_hash="p" * 64)
    decision = evaluate(replace(base, owner_approval=approval(base, **{field: value})),
                        ask(RECOVERY, OWNER), POLICY)
    assert decision.verdict == HOLD and code in decision.reason_codes


def test_fix2_recovery_to_normal_needs_a_post_check():
    base = snap(RECOVERY, plan_hash="p" * 64)
    decision = evaluate(replace(base, owner_approval=approval(base)), ask(NORMAL, OWNER), POLICY)
    assert decision.verdict == HOLD
    assert "POST_RECOVERY_CHECK_REQUIRED" in decision.reason_codes


def test_fix2_recovery_to_normal_with_post_check_and_owner():
    base = snap(RECOVERY, evidence=clean(ev("recovery_post_check", critical=False)),
                plan_hash="p" * 64)
    decision = evaluate(replace(base, owner_approval=approval(base)), ask(NORMAL, OWNER), POLICY)
    assert decision.verdict == ACCEPT and decision.to_state == NORMAL


def test_fix2_stale_or_failed_post_check_does_not_count():
    for item in (ev("recovery_post_check", critical=False, age=3600),
                 ev("recovery_post_check", DEVIATION, critical=False)):
        base = snap(RECOVERY, evidence=clean(item), plan_hash="p" * 64)
        decision = evaluate(replace(base, owner_approval=approval(base)), ask(NORMAL, OWNER), POLICY)
        assert "POST_RECOVERY_CHECK_REQUIRED" in decision.reason_codes


@pytest.mark.parametrize("by", [CORE_POLICY, SYSTEM_EVENT, OWNER, NAVIGATOR])
def test_fix3_no_request_alone_sets_safe_stop(by):
    decision = evaluate(snap(evidence=clean() + (ev("continuity", VIOLATION),)), ask(SAFE_STOP, by),
                        POLICY)
    assert decision.verdict == REJECT
    assert decision.safety_latch == LATCH_CLEAR and decision.to_state == NORMAL
    assert decision.decision_gate == GATE_OPEN  # a rejected request does not freeze anything


def test_fix3_safe_stop_only_by_a_policy_trigger_with_a_verified_violation():
    policy = replace(POLICY, safe_stop_triggers=frozenset({"CONTINUITY_LOST"}))
    violated = ResilienceSnapshot(NORMAL, GATE_OPEN, LATCH_CLEAR,
                                  clean() + (ev("continuity", VIOLATION),), NOW, policy.version)
    assert evaluate(violated, ask(SAFE_STOP, CORE_POLICY, "OTHER"), policy).verdict == REJECT
    decision = evaluate(violated, ask(SAFE_STOP, CORE_POLICY, "CONTINUITY_LOST"), policy)
    assert decision.verdict == ACCEPT and decision.safety_latch == LATCH_SAFE_STOP


@pytest.mark.parametrize("target", [NORMAL, DEGRADED, ISOLATED, RECOVERY, SAFE_STOP])
def test_fix3_navigator_never_changes_state_or_gate(target):
    for state, gate in ((NORMAL, GATE_OPEN), (DEGRADED, GATE_OPEN), (NORMAL, GATE_HOLD)):
        decision = evaluate(snap(state, gate=gate, evidence=clean() + (ev("continuity", VIOLATION),)),
                            ask(target, NAVIGATOR), POLICY)
        assert decision.verdict == REJECT
        assert (decision.to_state, decision.decision_gate) == (state, gate)
        assert "NAVIGATOR_PROPOSAL_IS_ADVICE_ONLY" in decision.reason_codes


@pytest.mark.parametrize("by", [CORE_POLICY, SYSTEM_EVENT, OWNER, NAVIGATOR])
@pytest.mark.parametrize("target", [NORMAL, DEGRADED, RECOVERY])
def test_latched_safe_stop_is_never_cleared_by_a_request(by, target):
    decision = evaluate(snap(SAFE_STOP, latch=LATCH_SAFE_STOP, gate=GATE_HOLD), ask(target, by), POLICY)
    assert decision.to_state == SAFE_STOP and decision.safety_latch == LATCH_SAFE_STOP


# ---------------------------------------------------------------- section 7 table

def test_normal_to_degraded_needs_a_finding():
    assert evaluate(snap(), ask(DEGRADED, SYSTEM_EVENT), POLICY).verdict == REJECT
    with_finding = snap(evidence=clean(ev("evidence_delivery", DEVIATION, critical=False)))
    decision = evaluate(with_finding, ask(DEGRADED, SYSTEM_EVENT), POLICY)
    assert decision.verdict == ACCEPT and decision.to_state == DEGRADED


@pytest.mark.parametrize("state", [NORMAL, DEGRADED])
def test_isolation_needs_a_verified_violation(state):
    assert evaluate(snap(state), ask(ISOLATED, SYSTEM_EVENT), POLICY).verdict == REJECT
    unverified = snap(state, evidence=clean(ev("continuity", VIOLATION, critical=False, verified=False)))
    assert evaluate(unverified, ask(ISOLATED, SYSTEM_EVENT), POLICY).verdict == REJECT
    violated = snap(state, evidence=tuple(ev(s) for s in CRITICAL if s != "immune_memory")
                    + (ev("immune_memory", VIOLATION),))
    decision = evaluate(violated, ask(ISOLATED, SYSTEM_EVENT), POLICY)
    assert decision.verdict == ACCEPT and decision.to_state == ISOLATED
    assert decision.decision_gate == GATE_HOLD


def test_degraded_to_normal_only_when_everything_is_clean():
    dirty = snap(DEGRADED, evidence=clean(ev("evidence_delivery", DEVIATION, critical=False)))
    assert evaluate(dirty, ask(NORMAL), POLICY).verdict == REJECT
    decision = evaluate(snap(DEGRADED), ask(NORMAL), POLICY)
    assert decision.verdict == ACCEPT and decision.to_state == NORMAL


@pytest.mark.parametrize("by", [CORE_POLICY, SYSTEM_EVENT, OWNER])
def test_isolated_never_returns_to_normal_directly(by):
    decision = evaluate(snap(ISOLATED), ask(NORMAL, by), POLICY)
    assert decision.verdict == REJECT and decision.to_state == ISOLATED


def test_isolated_stays_with_gate_held():
    decision = evaluate(snap(ISOLATED), ask(ISOLATED), POLICY)
    assert decision.verdict == NO_CHANGE and decision.decision_gate == GATE_HOLD
    assert "ISOLATED_AWAITS_OWNER_RECOVERY" in decision.reason_codes


@pytest.mark.parametrize("evidence,code", [
    (tuple(ev(s) for s in CRITICAL if s != "law"), "CRITICAL_EVIDENCE_MISSING:law"),
    (tuple(ev(s) for s in CRITICAL if s != "law") + (ev("law", UNKNOWN, verified=False),),
     "CRITICAL_EVIDENCE_UNCERTAIN:law:UNKNOWN"),
    (tuple(ev(s) for s in CRITICAL if s != "law") + (ev("law", age=3600),),
     "CRITICAL_EVIDENCE_STALE:law"),
    (tuple(ev(s) for s in CRITICAL if s != "law") + (ev("law", age=-60),),
     "CRITICAL_EVIDENCE_FUTURE_TIME:law"),
    (tuple(ev(s) for s in CRITICAL if s != "law") + (ev("law", verified=False),),
     "CRITICAL_EVIDENCE_UNVERIFIED:law"),
    (tuple(ev(s) for s in CRITICAL if s != "law") + (ev("law", DEVIATION),),
     "CRITICAL_EVIDENCE_DEVIATION:law"),
])
def test_critical_evidence_problems_hold_the_gate(evidence, code):
    decision = evaluate(snap(evidence=evidence), ask(NORMAL), POLICY)
    assert decision.verdict == HOLD and decision.decision_gate == GATE_HOLD
    assert code in decision.reason_codes


def test_hold_reopens_on_fresh_evidence_not_on_a_timer():
    held = snap(gate=GATE_HOLD)
    decision = evaluate(held, ask(NORMAL), POLICY)
    assert decision.verdict == NO_CHANGE and decision.decision_gate == GATE_OPEN


def test_snapshot_problems_fail_closed():
    assert evaluate(replace(snap(), policy_version="OLD"), ask(NORMAL), POLICY).decision_gate == GATE_HOLD
    assert evaluate(replace(snap(), now=datetime(2026, 1, 1)), ask(NORMAL), POLICY).verdict == HOLD
    decision = evaluate(replace(snap(), safety_latch="WHATEVER"), ask(NORMAL), POLICY)
    assert decision.safety_latch == LATCH_SAFE_STOP
    duplicated = snap(evidence=clean(ev("law")))
    assert evaluate(duplicated, ask(NORMAL), POLICY).verdict == HOLD


def test_decision_has_no_authority():
    decision = evaluate(snap(), ask(NORMAL), POLICY)
    assert decision.authority == "NONE" and decision.execution_command is None


# ---------------------------------------------------------------- the deterministic plan

def test_plan_requests_only_narrowing_or_rechecked_return():
    violated = snap(evidence=clean(ev("continuity", VIOLATION, critical=False)))
    assert plan_request(violated).target_state == ISOLATED
    finding = snap(evidence=clean(ev("evidence_delivery", DEVIATION, critical=False)))
    assert plan_request(finding).target_state == DEGRADED
    assert plan_request(snap(DEGRADED)).target_state == NORMAL
    assert plan_request(snap(ISOLATED)).target_state == ISOLATED     # never leaves by itself
    assert plan_request(snap(RECOVERY)).target_state == RECOVERY
