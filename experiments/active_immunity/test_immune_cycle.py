import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from immune_cycle import ImmuneCycle


def test_discovers_confirmed_economy_write_order_pattern(tmp_path):
    source = tmp_path / "symbiont_core.py"
    source.write_text(
        """
class Economy:
    def credit(self):
        self._save()
        self.journal.append("economy.credit", {})
""",
        encoding="utf-8",
    )

    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    report = cycle.discover_economy_write_order()

    assert report["finding_count"] == 1
    finding = report["findings"][0]
    assert finding["method"] == "credit"
    assert finding["status"] == "candidate"
    assert len(report["source_sha256"]) == 64


def test_does_not_flag_journal_before_save(tmp_path):
    source = tmp_path / "symbiont_core.py"
    source.write_text(
        """
class Economy:
    def credit(self):
        self.journal.append("economy.credit", {})
        self._save()
""",
        encoding="utf-8",
    )

    report = ImmuneCycle(
        tmp_path, tmp_path / "reports"
    ).discover_economy_write_order()

    assert report["finding_count"] == 0


def test_rejects_source_path_outside_project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("class Economy: pass", encoding="utf-8")

    cycle = ImmuneCycle(root, tmp_path / "reports")
    with pytest.raises(ValueError, match="inside project root"):
        cycle.discover_economy_write_order("../outside.py")


def test_report_creation_does_not_overwrite_existing_report(tmp_path):
    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    first = cycle.save_report({"result": "first"})
    second = cycle.save_report({"result": "second"})

    assert first != second
    assert first.exists() and second.exists()
    assert '"result": "first"' in first.read_text(encoding="utf-8")
    assert '"result": "second"' in second.read_text(encoding="utf-8")


def test_confirmed_reproduction_is_recorded_idempotently(tmp_path):
    from core.sss.immune_memory import ImmuneMemory

    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    memory = ImmuneMemory(tmp_path / "immune.sqlite3")
    finding = {
        "rule_id": "ECONOMY-SAVE-BEFORE-JOURNAL",
        "method": "credit",
        "source_sha256": "a" * 64,
        "status": "candidate",
    }
    reproduction = {
        "confirmed": True,
        "failure": "SIMULATED_JOURNAL_FAILURE",
        "persisted_balance": 10.0,
        "journal_event_count": 0,
    }

    try:
        first = cycle.record_reproduction(memory, finding, reproduction)
        second = cycle.record_reproduction(memory, finding, reproduction)

        assert first == second
        assert memory.verify() == (True, 1)
        evidence = memory.list_evidence()[0]
        assert evidence["evidence_kind"] == "fact"
        assert evidence["source_event_type"] == "immune.reproduction.confirmed"
        assert evidence["details"]["reproduction"]["persisted_balance"] == 10.0
    finally:
        memory.close()


def test_unconfirmed_reproduction_is_not_recorded(tmp_path):
    from core.sss.immune_memory import ImmuneMemory

    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    memory = ImmuneMemory(tmp_path / "immune.sqlite3")

    try:
        with pytest.raises(ValueError, match="Only confirmed reproductions"):
            cycle.record_reproduction(
                memory,
                {
                    "rule_id": "TEST",
                    "method": "credit",
                    "source_sha256": "a" * 64,
                },
                {"confirmed": False},
            )

        assert memory.list_evidence() == []
    finally:
        memory.close()


def test_runner_reproduces_economy_journal_failure_in_isolation(tmp_path):
    cycle = ImmuneCycle(
        Path(__file__).resolve().parents[2],
        tmp_path / "reports",
    )

    result = cycle.reproduce_credit_journal_failure()

    assert result["confirmed"] is True
    assert result["persisted_balance"] == 10.0
    assert result["balance_after_restart"] == 10.0
    assert result["journal_valid"] is True
    assert result["journal_event_count"] == 1
    assert result["economy_credit_event_count"] == 1
    assert result["outbox_pending_before_restart"] == 1
    assert result["outbox_pending_after_restart"] == 0
    assert result["scenario"] == "credit_outbox_recovery_after_journal_failure"
    assert result["isolation"] == "temporary_directory"


def test_runner_result_can_be_recorded_as_immune_evidence(tmp_path):
    from core.sss.immune_memory import ImmuneMemory

    cycle = ImmuneCycle(
        Path(__file__).resolve().parents[2],
        tmp_path / "reports",
    )
    finding = cycle.discover_economy_write_order()
    credit_finding = next(
        (item for item in finding["findings"] if item["method"] == "credit"),
        {
            "rule_id": "ECONOMY-OUTBOX-RECOVERY",
            "method": "credit",
            "source_sha256": finding["source_sha256"],
        },
    )
    credit_finding["source_sha256"] = finding["source_sha256"]

    reproduction = cycle.reproduce_credit_journal_failure()
    memory = ImmuneMemory(tmp_path / "immune.sqlite3")

    try:
        evidence_id = cycle.record_reproduction(
            memory, credit_finding, reproduction
        )
        evidence = memory.list_evidence()

        assert evidence_id
        assert len(evidence) == 1
        assert evidence[0]["evidence_kind"] == "fact"
        assert evidence[0]["details"]["reproduction"]["confirmed"] is True
        assert memory.verify() == (True, 1)
    finally:
        memory.close()


def test_candidate_evaluation_is_recorded_as_idempotent_fact(tmp_path):
    from core.sss.immune_memory import ImmuneMemory

    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    memory = ImmuneMemory(tmp_path / "immune.sqlite3")
    finding = {"rule_id": "RULE-X", "method": "credit"}
    evaluation = {
        "patch_sha256": "a" * 64,
        "original_sha256": {"app.py": "b" * 64},
        "test_paths": ["test_app.py"],
        "support_files": [],
        "accepted": False,
        "reason": "candidate_tests_failed_or_timed_out",
        "baseline_tests": {"returncode": 1, "passed": False, "timed_out": False},
        "tests": {"returncode": 1, "passed": False, "timed_out": False},
        "live_files_unchanged": True,
    }
    try:
        first = cycle.record_candidate_evaluation(memory, finding, evaluation)
        second = cycle.record_candidate_evaluation(memory, finding, evaluation)
        assert first == second
        item = memory.list_evidence(incident_id=first["incident_id"])[0]
        assert item["evidence_kind"] == "fact"
        assert item["source_event_type"] == "immune.candidate.evaluated"
        assert item["details"]["accepted"] is False
        assert memory.verify() == (True, 1)
    finally:
        memory.close()


def test_integrity_diagnostics_reports_missing_memory_baseline_as_unknown(tmp_path):
    class FakeMemoryIntegrity:
        manifest_path = tmp_path / "missing-manifest.json"

        def verify(self):
            raise AssertionError("verify must not run without a baseline")

    class FakeImmuneMemory:
        def verify(self):
            return True, 3

    class FakeSIS:
        def status(self):
            return {
                "enabled": True,
                "valid": True,
                "anchored_records": 3,
                "witness_enabled": False,
            }

    result = ImmuneCycle(tmp_path, tmp_path / "reports").diagnose_integrity_components(
        memory_integrity=FakeMemoryIntegrity(),
        immune_memory=FakeImmuneMemory(),
        sis_integrity=FakeSIS(),
    )

    by_name = {item["component"]: item for item in result["checks"]}
    assert result["read_only"] is True
    assert by_name["memory_integrity"]["status"] == "UNKNOWN"
    assert by_name["memory_integrity"]["details"]["reason"] == "baseline_manifest_missing"
    assert by_name["immune_memory"]["status"] == "PASS"
    assert by_name["sis_integrity"]["status"] == "PASS"
    assert result["summary"] == {
        "pass": 2, "fail": 0, "unknown": 1, "error": 0, "total": 3,
    }


def test_integrity_diagnostics_reports_tampering_and_component_errors(tmp_path):
    class FakeMemoryIntegrity:
        manifest_path = tmp_path / "manifest.json"

        def __init__(self):
            self.manifest_path.write_text("{}", encoding="utf-8")

        def verify(self):
            return {"valid": False, "changed": ["record-1"]}

    class FakeImmuneMemory:
        def verify(self):
            return False, 2

    class FakeSIS:
        def status(self):
            raise OSError("simulated SIS read failure")

    result = ImmuneCycle(tmp_path, tmp_path / "reports").diagnose_integrity_components(
        memory_integrity=FakeMemoryIntegrity(),
        immune_memory=FakeImmuneMemory(),
        sis_integrity=FakeSIS(),
    )

    by_name = {item["component"]: item for item in result["checks"]}
    assert by_name["memory_integrity"]["status"] == "FAIL"
    assert by_name["immune_memory"]["status"] == "FAIL"
    assert by_name["sis_integrity"]["status"] == "ERROR"
    assert result["summary"] == {
        "pass": 0, "fail": 2, "unknown": 0, "error": 1, "total": 3,
    }


def test_live_project_pytest_runner_is_disabled(tmp_path):
    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    with pytest.raises(RuntimeError, match="Live-project pytest execution is disabled"):
        cycle.run_pytest(["test_something.py"])


def test_scan_report_records_candidates_as_suspicion_and_anchors_them(tmp_path):
    from core.sss.immune_memory import ImmuneMemory
    from core.sss.sis_integrity import SISIntegrity

    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    memory = ImmuneMemory(tmp_path / "immune.sqlite3")
    sis = SISIntegrity(tmp_path / "sis")
    scan = {
        "scanner": "SSS-PROJECT-AUDIT/0.6",
        "scan_complete": True,
        "files_scanned": 2,
        "coverage": {"source_files_scanned": 1, "test_files_scanned": 1},
        "finding_count": 1,
        "risk_index": 8,
        "risk_assessment": {"score": 8, "is_probability": False},
        "dependency_discovery": {
            "status": "PARTIAL", "source_module_count": 1,
            "import_sites": 2, "resolved_local_import_sites": 1,
            "edge_count": 1, "unresolved_count": 0,
            "dynamic_import_count": 1, "parse_error_count": 0,
            "files_excluded_by_scope": 0,
        },
        "findings": [{
            "rule_id": "TEST-RULE", "path": "app.py", "line": 4,
            "severity": "high", "status": "candidate",
            "confidence": "pattern_match", "evidence_type": "ast_static",
            "reason": "test candidate", "source_sha256": "a" * 64,
        }],
        "security_invariant_diagnostics": {"checks": [{
            "rule_id": "TEST-INVARIANT", "path": "core/security.py",
            "line": 8, "severity": "review", "status": "REVIEW_REQUIRED",
            "confidence": "pattern_match", "evidence_type": "ast_static",
            "reason": "review this invariant", "source_sha256": "b" * 64,
        }]},
    }
    try:
        result = cycle.record_scan_report(memory, sis, scan)
        assert result["candidate_count"] == 2
        assert result["candidate_evidence_recorded"] == 2
        assert result["candidate_evidence_anchored"] == 2
        evidence = memory.list_evidence()
        assert sum(item["evidence_kind"] == "suspicion" for item in evidence) == 2
        assert sum(item["evidence_kind"] == "fact" for item in evidence) == 1
        assert all(item["details"].get("status") == "candidate"
                   for item in evidence if item["evidence_kind"] == "suspicion")
        assert sis.status()["valid"] is True
        assert sis.status()["anchored_records"] == 3
    finally:
        sis.close()
        memory.close()


def test_finding_status_requires_explicit_verification_evidence(tmp_path):
    from core.sss.immune_memory import ImmuneMemory
    from core.sss.sis_integrity import SISIntegrity

    cycle = ImmuneCycle(tmp_path, tmp_path / "reports")
    memory = ImmuneMemory(tmp_path / "immune.sqlite3")
    sis = SISIntegrity(tmp_path / "sis")
    finding = {
        "rule_id": "TEST-RULE", "path": "app.py", "line": 4,
        "source_sha256": "c" * 64,
    }
    try:
        with pytest.raises(ValueError, match="confirmed reproduction"):
            cycle.record_finding_status(
                memory, sis, finding, "confirmed_violation",
                {"reproduction_confirmed": True, "violation_confirmed": False},
            )
        confirmed = cycle.record_finding_status(
            memory, sis, finding, "confirmed_violation",
            {"reproduction_confirmed": True, "violation_confirmed": True,
             "scenario": "isolated-security-test"},
        )
        row = memory.list_evidence(incident_id=confirmed["incident_id"])[0]
        assert row["evidence_kind"] == "fact"
        assert row["details"]["status"] == "confirmed_violation"

        with pytest.raises(ValueError, match="Remediation verification"):
            cycle.record_finding_status(
                memory, sis, finding, "remediation_verified",
                {"accepted": True, "patch_sha256": "d" * 64},
            )
        verified = cycle.record_finding_status(
            memory, sis, finding, "remediation_verified",
            {"accepted": True, "baseline_failures_resolved": True,
             "no_new_failures": True, "live_files_unchanged": True,
             "patch_sha256": "d" * 64},
        )
        row = next(item for item in memory.list_evidence(incident_id=verified["incident_id"])
                   if item["evidence_id"] == verified["evidence_id"])
        assert row["evidence_kind"] == "conclusion"
        assert row["details"]["status"] == "remediation_verified"
        assert sis.status()["valid"] is True
    finally:
        sis.close()
        memory.close()
