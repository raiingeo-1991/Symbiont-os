"""SSS Active Immunity v0.1 — read-only risk discovery prototype.

This module does not modify source code or apply patches.
It reports candidate risks for subsequent isolated reproduction.
"""

from __future__ import annotations

import ast
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from experiments.active_immunity.candidate_lab import CandidateLab
except Exception:
    from candidate_lab import CandidateLab


try:
    from experiments.active_immunity.project_audit import scan_project
except Exception:
    from project_audit import scan_project

class ImmuneCycle:
    VERSION = "SSS-ACTIVE-IMMUNITY/0.2"

    def __init__(self, project_root: str | Path, report_dir: str | Path):
        self.root = Path(project_root).resolve()
        self.report_dir = Path(report_dir).resolve()

    @staticmethod
    def _sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def _canonical_hash(value: Any) -> str:
        return hashlib.sha256(
            json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
            .encode("utf-8")
        ).hexdigest()

    def _finding_identity(self, finding: dict[str, Any]) -> str:
        source_hash = str(finding.get("source_sha256", "")).lower()
        if len(source_hash) != 64 or any(ch not in "0123456789abcdef" for ch in source_hash):
            raise ValueError("Finding must include a valid source SHA-256")
        rule_id = str(finding.get("rule_id", "")).strip()
        path = str(finding.get("path", "")).strip()
        if not rule_id or not path:
            raise ValueError("Finding must identify its rule and source path")
        return self._canonical_hash({
            "rule_id": rule_id, "path": path,
            "line": finding.get("line"), "source_sha256": source_hash,
        })

    def record_scan_report(
        self, memory: Any, sis_integrity: Any, scan_report: dict[str, Any]
    ) -> dict[str, Any]:
        """Persist a scan summary and its unconfirmed candidates as anchored evidence.

        Candidate detections are stored as `suspicion`; the fact that a scan ran
        is stored separately as `fact`. Neither operation confirms a violation.
        """
        if not isinstance(scan_report, dict) or not scan_report.get("scanner"):
            raise ValueError("A versioned project scan report is required")
        if memory is None or sis_integrity is None:
            raise RuntimeError("ImmuneMemory and SISIntegrity are required for scan evidence")

        dependency = scan_report.get("dependency_discovery", {})
        invariant = scan_report.get("security_invariant_diagnostics", {})
        findings = list(scan_report.get("findings", []))
        invariant_findings = list(invariant.get("checks", []))
        candidate_rows = [
            (item, "immune.scan.finding.candidate") for item in findings
            if item.get("status") == "candidate"
        ] + [
            (item, "immune.scan.invariant.review_required")
            for item in invariant_findings if item.get("status") == "REVIEW_REQUIRED"
        ]
        candidate_fingerprints = sorted(
            self._finding_identity(item) for item, _event_type in candidate_rows
        )
        summary = {
            "scanner": scan_report.get("scanner"),
            "scan_complete": scan_report.get("scan_complete") is True,
            "files_scanned": scan_report.get("files_scanned", 0),
            "coverage": scan_report.get("coverage", {}),
            "finding_count": len(findings),
            "invariant_review_count": len(invariant_findings),
            "candidate_fingerprints": candidate_fingerprints,
            "risk_index": scan_report.get("risk_index"),
            "risk_assessment": scan_report.get("risk_assessment", {}),
            "dependency_discovery": {
                key: dependency.get(key) for key in (
                    "status", "source_module_count", "import_sites",
                    "resolved_local_import_sites", "edge_count",
                    "unresolved_count", "dynamic_import_count",
                    "parse_error_count", "files_excluded_by_scope",
                )
            },
        }
        scan_digest = self._canonical_hash(summary)
        scan_evidence_id = memory.record_evidence(
            source_event_id="immune-scan-run-" + scan_digest,
            source_event_type=(
                "immune.scan.completed" if summary["scan_complete"]
                else "immune.scan.incomplete"
            ),
            source_event_hash=scan_digest,
            evidence_kind="fact",
            summary=("Project scan completed" if summary["scan_complete"]
                     else "Project scan completed with coverage errors"),
            incident_id=scan_digest,
            details=summary,
        )
        scan_evidence = next(
            (item for item in memory.list_evidence(incident_id=scan_digest)
             if item.get("evidence_id") == scan_evidence_id), None
        )
        if scan_evidence is None:
            raise RuntimeError("Scan summary evidence could not be retrieved")
        sis_integrity.anchor_evidence(scan_evidence)

        recorded = 0
        anchored = 0
        for finding, event_type in candidate_rows:
            identity = self._finding_identity(finding)
            source_hash = str(finding["source_sha256"]).lower()
            details = {
                "status": "candidate",
                "scanner": scan_report.get("scanner"),
                "rule_id": finding.get("rule_id"),
                "path": finding.get("path"),
                "line": finding.get("line"),
                "severity": finding.get("severity", "review"),
                "confidence": finding.get("confidence", "pattern_match"),
                "evidence_type": finding.get("evidence_type", "ast_static"),
                "reason": finding.get("reason", ""),
                "source_sha256": source_hash,
                "scan_complete": summary["scan_complete"],
            }
            evidence_id = memory.record_evidence(
                source_event_id="immune-scan-candidate-" + identity,
                source_event_type=event_type,
                source_event_hash=source_hash,
                evidence_kind="suspicion",
                summary=f"Unconfirmed scan candidate: {details['rule_id']} in {details['path']}",
                incident_id=identity,
                details=details,
            )
            recorded += 1
            evidence = next(
                (item for item in memory.list_evidence(incident_id=identity)
                 if item.get("evidence_id") == evidence_id), None
            )
            if evidence is None:
                raise RuntimeError("Scan candidate evidence could not be retrieved")
            sis_integrity.anchor_evidence(evidence)
            anchored += 1

        return {
            "scan_digest": scan_digest,
            "summary_evidence_id": scan_evidence_id,
            "summary_anchored": True,
            "candidate_count": len(candidate_rows),
            "candidate_evidence_recorded": recorded,
            "candidate_evidence_anchored": anchored,
            "all_candidates_anchored": recorded == anchored,
            "candidate_status": "candidate_only",
        }

    def record_finding_status(
        self, memory: Any, sis_integrity: Any, finding: dict[str, Any],
        status: str, evidence: dict[str, Any],
    ) -> dict[str, str]:
        """Append a verified status transition; never infer it from AST alone."""
        if status not in {"confirmed_violation", "remediation_verified"}:
            raise ValueError("Unsupported finding status transition")
        if status == "confirmed_violation":
            if evidence.get("reproduction_confirmed") is not True or evidence.get("violation_confirmed") is not True:
                raise ValueError("A confirmed violation requires an explicit confirmed reproduction")
            evidence_kind = "fact"
        else:
            required = (
                evidence.get("accepted") is True,
                evidence.get("baseline_failures_resolved") is True,
                evidence.get("no_new_failures") is True,
                evidence.get("live_files_unchanged") is True,
                len(str(evidence.get("patch_sha256", ""))) == 64
                and all(ch in "0123456789abcdefABCDEF" for ch in str(evidence.get("patch_sha256", ""))),
            )
            if not all(required):
                raise ValueError("Remediation verification requires accepted isolated tests and unchanged live files")
            evidence_kind = "conclusion"

        identity = self._finding_identity(finding)
        evidence_digest = self._canonical_hash(evidence)
        payload = {
            "status": status,
            "finding_identity": identity,
            "rule_id": finding.get("rule_id"),
            "path": finding.get("path"),
            "line": finding.get("line"),
            "source_sha256": finding.get("source_sha256"),
            "verification": evidence,
        }
        evidence_id = memory.record_evidence(
            source_event_id=f"immune-finding-{status}-{identity}-{evidence_digest}",
            source_event_type=f"immune.finding.status.{status}",
            source_event_hash=evidence_digest,
            evidence_kind=evidence_kind,
            summary=f"Finding status verified: {status} ({finding.get('rule_id')})",
            incident_id=identity,
            details=payload,
        )
        item = next(
            (row for row in memory.list_evidence(incident_id=identity)
             if row.get("evidence_id") == evidence_id), None
        )
        if item is None:
            raise RuntimeError("Finding status evidence could not be retrieved")
        sis_integrity.anchor_evidence(item)
        return {"evidence_id": evidence_id, "incident_id": identity}

    # Economy moved out of symbiont_core.py during decomposition (2026-12-09).
    # Look where it lives now, then fall back to the old monolith.
    ECONOMY_SOURCE_CANDIDATES = ("core/economy.py", "symbiont_core.py")

    def _locate_class_source(self, class_name: str, candidates) -> str | None:
        for relative in candidates:
            path = (self.root / relative).resolve()
            if not path.is_relative_to(self.root) or not path.is_file():
                continue
            try:
                tree = ast.parse(path.read_bytes(), filename=str(path))
            except SyntaxError:
                continue
            if any(
                isinstance(node, ast.ClassDef) and node.name == class_name
                for node in ast.walk(tree)
            ):
                return relative
        return None

    def discover_economy_write_order(
        self, relative_path: str | None = None
    ) -> dict[str, Any]:
        """Find Economy methods that save state before appending an event.

        Without an explicit path, the file that actually defines Economy is
        located. If none does, the report says so instead of silently
        returning zero findings for a file that no longer holds the class.
        """
        if relative_path is None:
            relative_path = self._locate_class_source(
                "Economy", self.ECONOMY_SOURCE_CANDIDATES
            )
            if relative_path is None:
                return {
                    "rule_id": "ECONOMY-SAVE-BEFORE-JOURNAL",
                    "status": "class_not_found",
                    "source": None,
                    "source_sha256": "",
                    "findings": [],
                    "finding_count": 0,
                }
        path = (self.root / relative_path).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Source path must remain inside project root")

        raw = path.read_bytes()
        tree = ast.parse(raw, filename=str(path))
        findings = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or node.name != "Economy":
                continue

            for method in node.body:
                if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue

                calls = []
                for item in ast.walk(method):
                    if not isinstance(item, ast.Call):
                        continue
                    func = item.func
                    if isinstance(func, ast.Attribute):
                        if isinstance(func.value, ast.Name) and func.value.id == "self":
                            if func.attr in {"_save", "append"}:
                                calls.append((item.lineno, func.attr))
                        elif (
                            isinstance(func.value, ast.Attribute)
                            and isinstance(func.value.value, ast.Name)
                            and func.value.value.id == "self"
                            and func.value.attr == "journal"
                            and func.attr == "append"
                        ):
                            calls.append((item.lineno, "journal.append"))

                save_lines = [line for line, name in calls if name == "_save"]
                append_lines = [
                    line for line, name in calls if name == "journal.append"
                ]

                if save_lines and append_lines and min(save_lines) < max(append_lines):
                    findings.append({
                        "rule_id": "ECONOMY-SAVE-BEFORE-JOURNAL",
                        "method": method.name,
                        "line": min(save_lines),
                        "save_lines": sorted(save_lines),
                        "journal_append_lines": sorted(append_lines),
                        "severity": "review",
                        "status": "candidate",
                        "reason": (
                            "Persisted state may change before event append "
                            "succeeds; verify with a controlled failure test."
                        ),
                    })

        return {
            "rule_id": "ECONOMY-SAVE-BEFORE-JOURNAL",
            "status": "scanned",
            "source": str(path.relative_to(self.root)),
            "source_sha256": self._sha256(raw),
            "findings": findings,
            "finding_count": len(findings),
        }

    def discover_project_risks(self) -> dict[str, Any]:
        """Run read-only project-wide AST risk discovery."""
        return scan_project(self.root)

    def diagnose_integrity_components(
        self,
        memory_integrity: Any = None,
        immune_memory: Any = None,
        sis_integrity: Any = None,
    ) -> dict[str, Any]:
        """Read-only diagnostics for existing integrity components.

        Missing baselines are UNKNOWN, never silently initialized here.
        This method does not repair, create, or modify component state.
        """
        checks = []

        def add(name: str, status: str, details: dict[str, Any] | None = None):
            checks.append({
                "component": name,
                "status": status,
                "details": details or {},
            })

        # MemoryVault: verify only against an already-existing manifest.
        if memory_integrity is None:
            add("memory_integrity", "UNKNOWN", {
                "reason": "component_unavailable",
            })
        else:
            try:
                manifest_path = getattr(memory_integrity, "manifest_path", None)
                if manifest_path is not None and not Path(manifest_path).is_file():
                    add("memory_integrity", "UNKNOWN", {
                        "reason": "baseline_manifest_missing",
                        "baseline_created": False,
                    })
                elif callable(getattr(memory_integrity, "baseline_status", None)):
                    # Memory Integrity v2 reports its own owner-facing states.
                    state = memory_integrity.baseline_status()
                    status_name = str(state.get("status", ""))
                    if status_name == "BASELINE_OUTDATED":
                        add("memory_integrity", "UNKNOWN", {
                            "reason": "baseline_outdated",
                            "baseline_created": True,
                        })
                    elif status_name in {"VALID", "PENDING_CONFIRMATION"}:
                        # Records waiting for the owner are not a violation.
                        add("memory_integrity", "PASS", state)
                    elif state.get("valid") is False:
                        add("memory_integrity", "FAIL", state)
                    else:
                        add("memory_integrity", "UNKNOWN", state)
                else:
                    result = memory_integrity.verify()
                    if result.get("valid") is True:
                        status = "PASS"
                    elif result.get("valid") is False:
                        status = "FAIL"
                    else:
                        status = "UNKNOWN"
                    add("memory_integrity", status, result)
            except Exception as exc:
                add("memory_integrity", "ERROR", {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                })

        # SSS ImmuneMemory: verify the existing append-only hash chain.
        if immune_memory is None:
            add("immune_memory", "UNKNOWN", {
                "reason": "component_unavailable",
            })
        else:
            try:
                result = immune_memory.verify()
                if (
                    isinstance(result, tuple)
                    and len(result) == 2
                    and isinstance(result[0], bool)
                ):
                    valid, count = result
                    add("immune_memory", "PASS" if valid else "FAIL", {
                        "verified": valid,
                        "evidence_count": count,
                    })
                else:
                    add("immune_memory", "ERROR", {
                        "reason": "unexpected_verify_result",
                        "result_type": type(result).__name__,
                    })
            except Exception as exc:
                add("immune_memory", "ERROR", {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                })

        # SIS: verify Anchor Ledger and optional Witness through its API.
        if sis_integrity is None:
            add("sis_integrity", "UNKNOWN", {
                "reason": "component_unavailable",
            })
        else:
            try:
                result = sis_integrity.status()
                if not isinstance(result, dict):
                    add("sis_integrity", "ERROR", {
                        "reason": "unexpected_status_result",
                        "result_type": type(result).__name__,
                    })
                elif result.get("enabled") is False:
                    add("sis_integrity", "UNKNOWN", result)
                elif result.get("valid") is True:
                    add("sis_integrity", "PASS", result)
                elif result.get("valid") is False:
                    add("sis_integrity", "FAIL", result)
                else:
                    add("sis_integrity", "UNKNOWN", result)
            except Exception as exc:
                add("sis_integrity", "ERROR", {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                })

        # SSS is one chain: events -> Immune Memory -> SIS anchors. The keyed
        # anchors only protect evidence when compared with Immune Memory.
        cross_check = getattr(sis_integrity, "cross_check", None)
        if immune_memory is not None and callable(cross_check):
            try:
                result = cross_check(immune_memory)
                add(
                    "sss_anchor_cross_check",
                    "PASS" if result.get("valid") is True else "FAIL",
                    result,
                )
            except Exception as exc:
                add("sss_anchor_cross_check", "ERROR", {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                })
        summary = {
            "pass": sum(item["status"] == "PASS" for item in checks),
            "fail": sum(item["status"] == "FAIL" for item in checks),
            "unknown": sum(item["status"] == "UNKNOWN" for item in checks),
            "error": sum(item["status"] == "ERROR" for item in checks),
            "total": len(checks),
        }
        return {
            "read_only": True,
            "checks": checks,
            "summary": summary,
        }

    def run_pytest(
        self,
        test_paths: list[str],
        timeout_seconds: int = 120,
    ) -> dict[str, Any]:
        """Disabled: never execute tests with the live project as cwd."""
        raise RuntimeError(
            "Live-project pytest execution is disabled; use evaluate_candidate_patch()"
        )

    def evaluate_candidate_patch(
        self,
        patch_text: str,
        allowed_files: list[str],
        test_paths: list[str],
        support_files: list[str] | None = None,
        timeout_seconds: int = 120,
        allow_local_execution: bool = False,
    ) -> dict[str, Any]:
        """Evaluate explicitly trusted local code in disposable copies.

        This is not a security sandbox. Untrusted or remote candidate patches
        must not be executed until an OS-level sandbox is integrated.
        """
        return CandidateLab(self.root).evaluate_unified_diff(
            patch_text=patch_text,
            allowed_files=allowed_files,
            test_paths=test_paths,
            support_files=support_files,
            timeout_seconds=timeout_seconds,
            allow_local_execution=allow_local_execution,
        )

    def record_candidate_evaluation(
        self, memory: Any, finding: dict[str, Any], evaluation: dict[str, Any]
    ) -> dict[str, str]:
        """Record an observed candidate evaluation as a fact, accepted or not."""
        if evaluation.get("live_files_unchanged") is not True:
            raise ValueError("Candidate evaluation did not preserve live files")
        patch_hash = str(evaluation.get("patch_sha256", "")).lower()
        source_hashes = evaluation.get("original_sha256")
        baseline = evaluation.get("baseline_tests")
        candidate = evaluation.get("tests")
        if len(patch_hash) != 64 or not isinstance(source_hashes, dict):
            raise ValueError("Candidate evaluation is missing patch/source hashes")
        if not isinstance(baseline, dict) or not isinstance(candidate, dict):
            raise ValueError("Candidate evaluation is missing baseline/candidate results")
        if not source_hashes or any(
            len(str(value)) != 64 for value in source_hashes.values()
        ):
            raise ValueError("Candidate evaluation contains invalid source hashes")

        payload = {
            "rule_id": finding.get("rule_id"),
            "method": finding.get("method"),
            "patch_sha256": patch_hash,
            "original_sha256": source_hashes,
            "test_paths": evaluation.get("test_paths", []),
            "support_files": evaluation.get("support_files", []),
            "accepted": bool(evaluation.get("accepted")),
            "finding_status": "remediation_verified" if evaluation.get("accepted") is True else "candidate_evaluation_only",
            "reason": evaluation.get("reason"),
            "baseline_tests": baseline,
            "tests": candidate,
            "live_files_unchanged": True,
        }
        incident_digest = self._sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        )
        evidence_id = memory.record_evidence(
            source_event_id="immune-candidate-" + incident_digest,
            source_event_type="immune.candidate.evaluated",
            source_event_hash=patch_hash,
            evidence_kind="conclusion" if payload["accepted"] else "fact",
            summary=("Candidate patch remediation verified: " if payload["accepted"]
                     else "Candidate patch evaluation observed: ") +
                    ("accepted" if payload["accepted"] else "not accepted"),
            incident_id=incident_digest,
            details=payload,
        )
        return {"evidence_id": evidence_id, "incident_id": incident_digest}

    def save_report(self, report: dict[str, Any]) -> Path:
        """Write a new uniquely named report; never overwrite an existing report."""
        self.report_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        report = {
            "version": self.VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            **report,
        }
        path = self.report_dir / f"immune-report-{timestamp}.json"
        with path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return path

    def record_reproduction(
        self,
        memory: Any,
        finding: dict[str, Any],
        reproduction: dict[str, Any],
    ) -> str:
        """Record a confirmed reproduction as hash-chained immune evidence."""
        if reproduction.get("confirmed") is not True:
            raise ValueError("Only confirmed reproductions may be recorded as facts")

        source_hash = str(finding.get("source_sha256", "")).lower()
        if len(source_hash) != 64 or any(
            ch not in "0123456789abcdef" for ch in source_hash
        ):
            raise ValueError("Finding must include a valid source SHA-256")

        rule_id = str(finding.get("rule_id", "")).strip()
        method = str(finding.get("method", "")).strip()
        if not rule_id or not method:
            raise ValueError("Finding must identify its rule and method")

        reproduction_json = json.dumps(
            reproduction, sort_keys=True, ensure_ascii=False, default=str
        )
        incident_digest = self._sha256(
            (source_hash + "|" + rule_id + "|" + method + "|" +
             reproduction_json).encode("utf-8")
        )
        source_event_id = "immune-repro-" + incident_digest

        return memory.record_evidence(
            source_event_id=source_event_id,
            source_event_type="immune.reproduction.confirmed",
            source_event_hash=source_hash,
            evidence_kind="fact",
            summary=f"Confirmed reproduction: {rule_id} in Economy.{method}",
            incident_id=incident_digest,
            details={
                "rule_id": rule_id,
                "method": method,
                "finding": finding,
                "reproduction": reproduction,
            },
        )


    def reproduce_credit_journal_failure(self) -> dict[str, Any]:
        """Verify durable outbox recovery after an injected journal failure."""
        import tempfile

        from symbiont_core import Economy, EventJournal

        with tempfile.TemporaryDirectory(prefix="sym-immune-repro-") as temp:
            root = Path(temp)
            state_path = root / "state.json"
            journal_path = root / "events.log"
            journal = EventJournal(journal_path)
            economy = Economy(state_path, journal)

            def injected_failure(*args, **kwargs):
                raise OSError("SIMULATED_JOURNAL_FAILURE")

            journal.append = injected_failure
            economy.credit(10, "isolated immune outbox reproduction")
            error_text = economy.last_outbox_error or ""
            persisted = json.loads(state_path.read_text(encoding="utf-8"))
            persisted_balance = persisted["wallet"]["balance"]
            pending_before_restart = len(persisted.get("journal_outbox", []))

            restored_journal = EventJournal(journal_path)
            restored = Economy(state_path, restored_journal)
            journal_valid, event_count = restored_journal.verify()
            pending_after_restart = len(restored.journal_outbox)
            economy_event_count = sum(
                event.get("type") == "economy.credit"
                for event in restored_journal.all_events()
            )

            confirmed = (
                "OSError" in error_text
                and persisted_balance == 10.0
                and restored.wallet.balance == 10.0
                and pending_before_restart == 1
                and pending_after_restart == 0
                and journal_valid
                and event_count == 1
                and economy_event_count == 1
            )
            return {
                "confirmed": confirmed,
                "scenario": "credit_outbox_recovery_after_journal_failure",
                "failure": "SIMULATED_JOURNAL_FAILURE",
                "exception_type": "OSError" if "OSError" in error_text else None,
                "persisted_balance": persisted_balance,
                "balance_after_restart": restored.wallet.balance,
                "journal_valid": journal_valid,
                "journal_event_count": event_count,
                "economy_credit_event_count": economy_event_count,
                "outbox_pending_before_restart": pending_before_restart,
                "outbox_pending_after_restart": pending_after_restart,
                "isolation": "temporary_directory",
            }
