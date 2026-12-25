"""Isolated solution check (PGI specification, section 10).

Steps required by the specification and how they are covered:

1. reproduce the root cause  -> targeted tests must FAIL on an untouched copy;
2. apply the candidate       -> only inside a disposable copy (via an injected lab);
3. targeted tests            -> the same tests must PASS on the patched copy;
4. regression tests          -> a wider test set must pass before AND after;
5. security check            -> security tests must pass after; patches touching
                                protected paths need a security review reference;
6. compare with hypothesis   -> the tests that actually failed must be the ones
                                the hypothesis predicted;
7. the patch stays inside    -> a patched copy that reaches for files, network
                                or commands the untouched copy never wanted is
                                a deviation, even when every test passes.

The lab (Symbiont's CandidateLab) runs the tests in temporary copies inside the
cage (pgi.sandbox.cage). The code under test could still lie about its own
tests. Nothing here applies a patch to the live project, and the result never
grants permission: the owner decides.
"""
from __future__ import annotations

import fnmatch
from datetime import datetime, timezone
from typing import Any

from pgi.analytic.validation import PGISolutionValidator

SCHEMA = "PGI-SOLUTION-CHECK/1"
VERSION = "PGI-SOLUTION-CHECK/0.2"

DEFAULT_PROTECTED = (
    "tsk.py", "core/security*.py", "core/permission_gate.py", "core/sss/*",
    "core/continuity/*", "core/node_identity.py", "core/symbiont_identity.py",
    "core/recovery_phrase.py", "law/*", "docs/LAW.md",
)


def _test_ids(report: dict | None, outcome: set[str]) -> set[str]:
    cases = (report or {}).get("cases") or {}
    return {node for node, result in cases.items() if result in outcome}


class SolutionCheck:
    def __init__(self, lab, protected_paths=DEFAULT_PROTECTED):
        self.lab = lab
        self.protected = tuple(protected_paths)
        self.validator = PGISolutionValidator()

    def _run(self, patch, allowed, tests, support, timeout):
        return self.lab.evaluate_unified_diff(
            patch, allowed_files=allowed, test_paths=tests, support_files=support,
            timeout_seconds=timeout, allow_local_execution=True,
        )

    def check(self, proposal: dict, patch_text: str, *, allow_local_execution: bool = False,
              timeout_seconds: int = 300) -> dict[str, Any]:
        base = {
            "schema": SCHEMA, "version": VERSION,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "action": "NONE", "execution_permitted": False, "owner_approval_required": True,
            "limitations": [
                "Tests run in the cage; a hole in Python or in the kernel would be a hole in the cage too.",
                "Passing checks does not prove the change is safe; the owner decides.",
            ],
        }
        steps, reached = [], set()

        def reaches(run):
            """Куда исправленный код полез, а нетронутый — нет."""
            before, after = ((run.get(side) or {}).get("refused") or [] for side in ("baseline_tests", "tests"))
            reached.update(set(after) - set(before))

        def step(step_id, name, status, **extra):
            steps.append({"step": step_id, "name": name, "status": status, **extra})

        # 0. proposal metadata (existing PGI validator, unchanged)
        metadata = self.validator.validate(
            {k: v for k, v in proposal.items() if k not in ("patch_file", "hypothesis",
                                                             "allowed_files", "targeted_tests",
                                                             "regression_tests", "security_tests",
                                                             "support_files", "security_review_ref")}
        )
        step("S0", "PROPOSAL_METADATA",
             "PASS" if metadata["decision"] == "READY_FOR_OWNER_REVIEW" else
             ("DEVIATION" if metadata["decision"] == "NOT_READY" else "UNKNOWN"),
             issues=metadata.get("issues", []))

        allowed = list(proposal.get("allowed_files") or [])
        targeted = list(proposal.get("targeted_tests") or [])
        regression = list(proposal.get("regression_tests") or [])
        security = list(proposal.get("security_tests") or [])
        support = list(proposal.get("support_files") or [])
        hypothesis = proposal.get("hypothesis") or {}
        expected_failures = set(hypothesis.get("expected_failing_tests") or [])

        # 5a. protected paths need an explicit security review reference
        touched_protected = sorted(
            f for f in allowed if any(fnmatch.fnmatch(f, pattern) for pattern in self.protected)
        )
        if touched_protected and not str(proposal.get("security_review_ref") or "").strip():
            step("S5a", "PROTECTED_PATHS_REVIEW", "DEVIATION", protected_files=touched_protected,
                 reason="Protected files change without security_review_ref")
        else:
            step("S5a", "PROTECTED_PATHS_REVIEW", "PASS", protected_files=touched_protected)

        missing = [name for name, value in (("allowed_files", allowed), ("targeted_tests", targeted),
                                            ("regression_tests", regression),
                                            ("hypothesis.expected_failing_tests", expected_failures))
                   if not value]
        if missing:
            step("S1", "INPUTS", "UNKNOWN", missing=missing)
            return self._finish(base, steps)
        if not allow_local_execution:
            step("S1", "LOCAL_EXECUTION", "UNKNOWN",
                 reason="Running tests needs explicit owner consent (allow_local_execution).")
            return self._finish(base, steps)

        # 1-3. reproduce, apply in a copy, targeted tests
        try:
            targeted_run = self._run(patch_text, allowed, targeted, support, timeout_seconds)
        except Exception as exc:
            step("S1", "REPRODUCE_AND_APPLY", "UNKNOWN", error_type=type(exc).__name__, reason=str(exc)[:300])
            return self._finish(base, steps)
        reaches(targeted_run)
        base["walls"] = (targeted_run.get("baseline_tests") or {}).get("walls") or []
        baseline_failed = _test_ids(targeted_run.get("baseline_tests"), {"failed", "error"})
        candidate_passed = _test_ids(targeted_run.get("tests"), {"passed"})
        if not targeted_run.get("live_files_unchanged", False):
            step("S2", "LIVE_PROJECT_UNTOUCHED", "VIOLATION")
            return self._finish(base, steps)
        step("S2", "LIVE_PROJECT_UNTOUCHED", "PASS")
        step("S1", "ROOT_CAUSE_REPRODUCED", "PASS" if baseline_failed else "DEVIATION",
             failing_tests=sorted(baseline_failed))
        if targeted_run.get("tests") is None:
            step("S3", "TARGETED_TESTS_AFTER_PATCH", "UNKNOWN",
                 reason=targeted_run.get("reason") or "patch not applied")
        else:
            fixed = baseline_failed and baseline_failed <= candidate_passed
            step("S3", "TARGETED_TESTS_AFTER_PATCH",
                 "PASS" if targeted_run.get("accepted") and fixed else "DEVIATION",
                 lab_reason=targeted_run.get("reason"))

        # 6. compare with the hypothesis
        if baseline_failed == expected_failures:
            step("S6", "MATCHES_HYPOTHESIS", "PASS")
        else:
            step("S6", "MATCHES_HYPOTHESIS", "DEVIATION",
                 unexpected=sorted(baseline_failed - expected_failures),
                 not_reproduced=sorted(expected_failures - baseline_failed))

        # 4-5b. regression and security tests: must pass before and after
        for step_id, name, paths in (("S4", "REGRESSION_TESTS", regression),
                                     ("S5b", "SECURITY_TESTS", security)):
            if not paths:
                step(step_id, name, "UNKNOWN",
                     reason="no tests supplied")
                continue
            try:
                run = self._run(patch_text, allowed, paths, support, timeout_seconds)
            except Exception as exc:
                step(step_id, name, "UNKNOWN", error_type=type(exc).__name__, reason=str(exc)[:300])
                continue
            reaches(run)
            before_ok = bool((run.get("baseline_tests") or {}).get("passed"))
            after = run.get("tests") or {}
            after_ok = bool(after.get("passed")) and not after.get("timed_out")
            if not run.get("live_files_unchanged", False):
                step(step_id, name, "VIOLATION", reason="live project changed")
            elif not before_ok:
                step(step_id, name, "UNKNOWN", reason="tests already fail before the patch",
                     refused=(run.get("baseline_tests") or {}).get("refused") or [])
            elif not after_ok:
                step(step_id, name, "DEVIATION",
                     newly_failing=sorted(_test_ids(after, {"failed", "error"})))
            else:
                step(step_id, name, "PASS")

        # 7. a patch has no business outside the cage
        step("S7", "STAYED_INSIDE", "DEVIATION" if reached else "PASS", refused=sorted(reached))
        return self._finish(base, steps)

    @staticmethod
    def _finish(base, steps):
        statuses = [s["status"] for s in steps]
        if "VIOLATION" in statuses or "DEVIATION" in statuses:
            decision = "NOT_READY"
        elif "UNKNOWN" in statuses:
            decision = "INSUFFICIENT_INFORMATION"
        else:
            decision = "READY_FOR_OWNER_REVIEW"
        return {**base, "decision": decision, "steps": steps, "owner_decision": "PENDING"}
