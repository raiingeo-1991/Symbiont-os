from pgi.contracts import SolutionCheck

PROPOSAL = {
    "proposal_id": "p1", "title": "fix", "description": "d", "law_review_ref": "LAW-1",
    "rollback_ref": "git revert", "target_components": ["MemoryVault"],
    "change_summary": ["x"], "tests_planned": ["t"], "evidence_refs": ["e"],
    "impact_assessed": True, "law_compatibility_reviewed": True,
    "independent_verification_planned": True, "rollback_tested_or_test_planned": True,
    "allowed_files": ["core/memory_vault.py"], "targeted_tests": ["tests/test_bug.py"],
    "regression_tests": ["tests/test_all.py"], "security_tests": ["tests/test_sec.py"],
    "hypothesis": {"expected_failing_tests": ["tests.test_bug::test_it"]},
}


def run_report(baseline_cases, candidate_cases, accepted=True, live=True):
    def summary(cases):
        if cases is None:
            return None
        return {"cases": cases, "passed": all(v == "passed" for v in cases.values()) and bool(cases),
                "timed_out": False}
    return {"baseline_tests": summary(baseline_cases), "tests": summary(candidate_cases),
            "accepted": accepted, "live_files_unchanged": live, "reason": "x"}


class Lab:
    def __init__(self, reports):
        self.reports, self.calls = reports, []

    def evaluate_unified_diff(self, patch, **kw):
        self.calls.append(kw)
        assert kw["allow_local_execution"] is True
        return self.reports[tuple(kw["test_paths"])]


def good_lab():
    return Lab({
        ("tests/test_bug.py",): run_report({"tests.test_bug::test_it": "failed"}, {"tests.test_bug::test_it": "passed"}),
        ("tests/test_all.py",): run_report({"a": "passed"}, {"a": "passed"}, accepted=False),
        ("tests/test_sec.py",): run_report({"s": "passed"}, {"s": "passed"}, accepted=False),
    })


def steps(r):
    return {s["name"]: s["status"] for s in r["steps"]}


def test_full_good_candidate_is_ready_for_owner_only():
    r = SolutionCheck(good_lab()).check(PROPOSAL, "diff", allow_local_execution=True)
    assert r["decision"] == "READY_FOR_OWNER_REVIEW"
    assert r["execution_permitted"] is False and r["action"] == "NONE"
    assert set(steps(r).values()) == {"PASS"}


def test_without_consent_nothing_runs():
    lab = good_lab()
    r = SolutionCheck(lab).check(PROPOSAL, "diff")
    assert lab.calls == [] and r["decision"] == "INSUFFICIENT_INFORMATION"


def test_root_cause_must_be_reproduced():
    lab = good_lab()
    lab.reports[("tests/test_bug.py",)] = run_report({"tests.test_bug::test_it": "passed"},
                                                     {"tests.test_bug::test_it": "passed"}, accepted=False)
    r = SolutionCheck(lab).check(PROPOSAL, "diff", allow_local_execution=True)
    assert steps(r)["ROOT_CAUSE_REPRODUCED"] == "DEVIATION" and r["decision"] == "NOT_READY"


def test_hypothesis_mismatch_is_deviation():
    lab = good_lab()
    lab.reports[("tests/test_bug.py",)] = run_report(
        {"tests.test_bug::test_it": "failed", "tests.test_bug::other": "failed"},
        {"tests.test_bug::test_it": "passed", "tests.test_bug::other": "passed"})
    r = SolutionCheck(lab).check(PROPOSAL, "diff", allow_local_execution=True)
    assert steps(r)["MATCHES_HYPOTHESIS"] == "DEVIATION"


def test_regression_break_is_deviation():
    lab = good_lab()
    lab.reports[("tests/test_all.py",)] = run_report({"a": "passed"}, {"a": "failed"}, accepted=False)
    r = SolutionCheck(lab).check(PROPOSAL, "diff", allow_local_execution=True)
    assert steps(r)["REGRESSION_TESTS"] == "DEVIATION"


def test_missing_security_tests_is_unknown():
    p = dict(PROPOSAL, security_tests=[])
    r = SolutionCheck(good_lab()).check(p, "diff", allow_local_execution=True)
    assert steps(r)["SECURITY_TESTS"] == "UNKNOWN" and r["decision"] == "INSUFFICIENT_INFORMATION"


def test_protected_files_need_security_review():
    p = dict(PROPOSAL, allowed_files=["tsk.py"])
    r = SolutionCheck(good_lab()).check(p, "diff", allow_local_execution=True)
    assert steps(r)["PROTECTED_PATHS_REVIEW"] == "DEVIATION"
    p["security_review_ref"] = "review-2026-12-10"
    r = SolutionCheck(good_lab()).check(p, "diff", allow_local_execution=True)
    assert steps(r)["PROTECTED_PATHS_REVIEW"] == "PASS"


def test_live_project_change_is_violation():
    lab = good_lab()
    lab.reports[("tests/test_bug.py",)]["live_files_unchanged"] = False
    r = SolutionCheck(lab).check(PROPOSAL, "diff", allow_local_execution=True)
    assert steps(r)["LIVE_PROJECT_UNTOUCHED"] == "VIOLATION" and r["decision"] == "NOT_READY"


def test_incomplete_proposal_is_not_ready():
    p = dict(PROPOSAL); del p["rollback_ref"]
    r = SolutionCheck(good_lab()).check(p, "diff", allow_local_execution=True)
    assert steps(r)["PROPOSAL_METADATA"] == "UNKNOWN"


def test_lab_error_is_unknown():
    class Broken:
        def evaluate_unified_diff(self, *a, **k):
            raise ValueError("patch tool missing")
    r = SolutionCheck(Broken()).check(PROPOSAL, "diff", allow_local_execution=True)
    assert r["decision"] == "INSUFFICIENT_INFORMATION"
