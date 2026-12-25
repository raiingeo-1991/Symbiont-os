"""Isolated candidate-patch evaluation for SSS Active Immunity.

The evaluator never applies candidate patches to the live project tree. The
patch and its tests are somebody's code, so they run only in the cage
(pgi.sandbox.cage): no network, no commands, no files or keys of the owner. No
cage on this system means the code is not run at all.

The patch is applied here, by apply_diff(), and not by the ``patch`` program:
that one also understands renames and other formats, so a patch could touch
files that nobody allowed.

A cage is not proof of honesty: the candidate runs in the same process as its
tests and could lie about them. The owner decides.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from pgi.sandbox import cage
except ModuleNotFoundError:             # запущен как скрипт из своей папки
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    from pgi.sandbox import cage

HUNK = re.compile(r"@@ -(\d{1,9})(?:,(\d{1,9}))? \+(\d{1,9})(?:,(\d{1,9}))? @@")
NOT_AN_EDIT = re.compile(r"(rename|copy|similarity|dissimilarity) |(new|deleted) file mode|(old|new) mode|GIT binary patch|Binary files ")


class CandidateRejected(ValueError):
    """A candidate is invalid or cannot be safely evaluated."""


def read_diff(patch_text: str) -> list[tuple[str, str, list]]:
    """[(old name, new name, [(old start, old lines, new lines)])] of a unified diff; anything unclear is rejected."""
    lines, files, at = patch_text.removesuffix("\n").split("\n"), [], 0
    while at < len(lines):
        line = lines[at]
        at += 1
        if line.startswith("--- "):
            if at == len(lines) or not lines[at].startswith("+++ "):
                raise CandidateRejected("Diff has an unmatched old-file header")
            files.append((line[4:], lines[at][4:], []))
            at += 1
        elif line.startswith("+++ "):
            raise CandidateRejected("Diff has a new-file header without an old-file header")
        elif line.startswith("@@"):
            head = HUNK.match(line)
            if head is None or not files:
                raise CandidateRejected(f"Unreadable hunk header: {line[:60]}")
            start, left, _, right = (int(value) if value else 1 for value in head.groups())
            old, new, last = [], [], ()
            while left or right or lines[at:at + 1] and lines[at].startswith("\\"):
                line = lines[at] if at < len(lines) else "?"
                at += 1
                sign, text = line[:1] or " ", line[1:] + "\n"
                if sign == "\\":                                         # «нет перевода строки в конце файла»
                    for side in last:
                        side[-1] = side[-1].removesuffix("\n")
                    continue
                last = {" ": (old, new), "-": (old,), "+": (new,)}.get(sign, ())
                left, right = left - (sign in " -"), right - (sign in " +")
                if not last or left < 0 or right < 0:
                    raise CandidateRejected("Hunk does not match its own line counts")
                for side in last:
                    side.append(text)
            files[-1][2].append((start, old, new))
        elif NOT_AN_EDIT.match(line):
            raise CandidateRejected("Creating, deleting, renaming files and changing modes is not allowed")
        elif files and line[:1] in ("+", "-") and line.rstrip() != "--":
            raise CandidateRejected("Hunk does not match its own line counts")
    if any(not hunks for _, _, hunks in files):
        raise CandidateRejected("Diff has a file without changes")
    return files


def read_report(report: str) -> tuple[dict[str, str], bool]:
    """({test: outcome}, whether something went wrong before the tests) from a junit report written inside the cage."""
    if not report:
        return {}, False
    cases: dict[str, str] = {}
    try:
        if "<!DOCTYPE" in report or "<!ENTITY" in report:           # pytest такого не пишет, а разбор может съесть память
            raise ET.ParseError("not a pytest report")
        root = ET.fromstring(report)
    except (ET.ParseError, ValueError):
        return {}, True
    for case in root.iter("testcase"):
        outcomes = [name for tag, name in (("failure", "failed"), ("error", "error"), ("skipped", "skipped"))
                    if case.find(tag) is not None]
        cases[f"{case.get('classname', '')}::{case.get('name', '')}"] = (outcomes or ["passed"])[0]
    return cases, any(suite.get("errors", "0") not in ("0", "") for suite in root.iter("testsuite"))


def apply_diff(text: str, hunks: list) -> str | None:
    """Text with the hunks applied, or None when the lines they expect are not there."""
    lines, done, shift = re.findall(r"[^\n]*\n|[^\n]+", text), 0, 0
    for start, old, new in hunks:
        wanted = start + shift - (1 if old else 0)
        places = [at for at in range(done, len(lines) - len(old) + 1) if lines[at:at + len(old)] == old] if old else [wanted]
        if not places or not done <= wanted <= len(lines) and not old:
            return None
        at = min(places, key=lambda place: abs(place - wanted))
        lines[at:at + len(old)] = new
        done, shift = at + len(new), at - (start - (1 if old else 0)) + len(new) - len(old)
    return "".join(lines)


class CandidateLab:
    VERSION = "SSS-CANDIDATE-LAB/0.2"

    def __init__(self, project_root: str | Path):
        self.root = Path(project_root).resolve()
        if not self.root.is_dir():
            raise ValueError("Project root must be an existing directory")

    @staticmethod
    def _sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def _safe_project_file(self, relative_path: str) -> Path:
        path = (self.root / relative_path).resolve()
        if not path.is_relative_to(self.root):
            raise CandidateRejected("Path escapes project root")
        if not path.is_file():
            raise CandidateRejected(f"Project file does not exist: {relative_path}")
        return path

    def evaluate_unified_diff(
        self,
        patch_text: str,
        allowed_files: list[str],
        test_paths: list[str],
        timeout_seconds: int = 120,
        support_files: list[str] | None = None,
        allow_local_execution: bool = False,
    ) -> dict[str, Any]:
        """Compare baseline and patched tests in separate disposable copies.

        Both runs happen in the cage. It still takes the owner's explicit consent:
        a hole in Python or in the kernel would be a hole in the cage too.
        """
        if not allow_local_execution:
            raise CandidateRejected(
                "Candidate execution is disabled by default: it takes the owner's explicit consent, even in the cage."
            )
        if not isinstance(patch_text, str) or not patch_text.strip():
            raise CandidateRejected("Patch text must not be empty")
        if not allowed_files:
            raise CandidateRejected("At least one allowed target file is required")
        if not test_paths:
            raise CandidateRejected("At least one explicit test path is required")
        if timeout_seconds < 1 or timeout_seconds > 600:
            raise CandidateRejected("timeout_seconds must be between 1 and 600")

        support_files = list(support_files or [])
        def normalize_existing(paths: list[str], label: str) -> dict[str, Path]:
            found: dict[str, Path] = {}
            for relative in paths:
                path = self._safe_project_file(relative)
                name = path.relative_to(self.root).as_posix()
                if name in found:
                    raise CandidateRejected(f"Duplicate {label} path: {name}")
                found[name] = path
            return found

        allowed = normalize_existing(allowed_files, "allowed")
        tests_map = normalize_existing(test_paths, "test")
        support_map = normalize_existing(support_files, "support")
        # Preserve pytest's project-level configuration and conftest fixtures.
        # Other application/import dependencies remain explicit support_files.
        config_names = ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini")
        auto_support: set[str] = set()
        for config_name in config_names:
            candidate = self.root / config_name
            if candidate.is_file():
                auto_support.add(candidate.relative_to(self.root).as_posix())
        for test_name in tests_map:
            parent = (self.root / test_name).parent
            while parent == self.root or self.root in parent.parents:
                conftest = parent / "conftest.py"
                if conftest.is_file():
                    auto_support.add(conftest.relative_to(self.root).as_posix())
                if parent == self.root:
                    break
                parent = parent.parent
        for name in sorted(auto_support):
            support_map.setdefault(name, self._safe_project_file(name))
        support = sorted(support_map)
        overlap = set(allowed) & (set(tests_map) | set(support_map))
        if overlap:
            raise CandidateRejected(
                "Patch targets cannot be test/support files: " + ", ".join(sorted(overlap))
            )
        tests = sorted(tests_map)
        support = sorted(support_map)
        copy_map = {**allowed, **tests_map, **support_map}
        originals = {name: self._sha256(path.read_bytes()) for name, path in copy_map.items()}
        patch_hash = self._sha256(patch_text.encode("utf-8"))

        def normalize_header(header: str) -> str:
            name = header.split("\t", 1)[0].strip()
            if name == "/dev/null":
                raise CandidateRejected("Creating or deleting files is not allowed")
            if name.startswith(("a/", "b/")):
                name = name[2:]
            if name not in allowed:
                raise CandidateRejected(f"Patch target is not allowed: {name}")
            if name in tests_map or name in support_map:
                raise CandidateRejected(f"Patch cannot target test/support file: {name}")
            return name

        changes = []
        for old_header, new_header, hunks in read_diff(patch_text):
            old_name, new_name = normalize_header(old_header), normalize_header(new_header)
            if old_name != new_name:
                raise CandidateRejected(f"Mismatched diff header paths: {old_name} != {new_name}")
            changes.append((new_name, hunks))
        patch_targets = {name for name, _ in changes}
        if not patch_targets:
            raise CandidateRejected("No unified-diff file headers found")

        result: dict[str, Any] = {
            "version": self.VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "patch_sha256": patch_hash,
            "original_sha256": originals,
            "allowed_files": sorted(allowed),
            "patch_targets": sorted(patch_targets),
            "test_paths": tests,
            "support_files": support,
            "accepted": False,
            "reason": None,
            "baseline_tests": None,
            "tests": None,
        }

        def make_copy(destination: Path) -> None:
            destination.mkdir(parents=True, exist_ok=True)
            for name, source in copy_map.items():
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

        def run_tests(cwd: Path) -> dict[str, Any]:
            verdict = cage.run_suite(cwd, tests, timeout=timeout_seconds)
            cases, collection_errors = read_report(verdict.report)
            actual_passed = sum(value == "passed" for value in cases.values())
            actual_failed = sum(value in {"failed", "error"} for value in cases.values())
            timed_out = verdict.code == cage.TIMEOUT
            return {
                "returncode": None if timed_out else verdict.code,
                "passed": verdict.code == 0 and actual_passed > 0 and actual_failed == 0 and not collection_errors,
                "stdout": verdict.output[-12000:],
                "timed_out": timed_out,
                "too_much_memory": verdict.code == cage.GREEDY,
                "cases": {} if timed_out else cases,
                "passed_count": actual_passed,
                "failed_count": actual_failed,
                "skipped_count": sum(value == "skipped" for value in cases.values()),
                "collection_errors": collection_errors,
                "junit_report_present": bool(verdict.report),
                "refused": verdict.refused,
                "walls": verdict.walls,
            }

        with tempfile.TemporaryDirectory(prefix="sym-candidate-lab-") as temp:
            temp_root = Path(temp)
            baseline_dir = temp_root / "baseline"
            candidate_dir = temp_root / "candidate"
            make_copy(baseline_dir)
            make_copy(candidate_dir)
            result["baseline_tests"] = run_tests(baseline_dir)

            applied = True
            for name, hunks in changes:
                target = candidate_dir / name
                patched = apply_diff(target.read_bytes().decode("utf-8", "surrogateescape"), hunks)
                applied = applied and patched is not None
                if applied:
                    target.write_bytes(patched.encode("utf-8", "surrogateescape"))
            if applied:
                result["tests"] = run_tests(candidate_dir)
                baseline = result["baseline_tests"]
                candidate = result["tests"]
                baseline_cases = baseline.get("cases", {})
                candidate_cases = candidate.get("cases", {})
                baseline_failures = {
                    node_id for node_id, outcome in baseline_cases.items()
                    if outcome in {"failed", "error"}
                }
                baseline_valid = (
                    not baseline["timed_out"]
                    and baseline["returncode"] not in (None, 0)
                    and not baseline.get("collection_errors")
                    and bool(baseline_failures)
                    and not baseline.get("skipped_count", 0)
                )
                candidate_resolved = all(
                    candidate_cases.get(node_id) == "passed"
                    for node_id in baseline_failures
                )
                no_new_failures = candidate.get("failed_count", 0) == 0
                no_skip_increase = (
                    candidate.get("skipped_count", 0)
                    <= baseline.get("skipped_count", 0)
                )
                candidate_valid = (
                    candidate["passed"] and not candidate["timed_out"]
                    and not candidate.get("collection_errors")
                    and candidate_resolved and no_new_failures
                    and no_skip_increase
                )
                result["baseline_failure_nodeids"] = sorted(baseline_failures)
                result["baseline_failures_resolved"] = candidate_resolved
                result["no_new_failures"] = no_new_failures
                result["no_skip_increase"] = no_skip_increase
                result["accepted"] = bool(baseline_valid and candidate_valid)
                if result["accepted"]:
                    result["reason"] = "baseline_failures_resolved_candidate_suite_passed"
                elif baseline["timed_out"]:
                    result["reason"] = "baseline_tests_timed_out"
                elif baseline.get("collection_errors") or not baseline.get("junit_report_present"):
                    result["reason"] = "baseline_collection_or_reporting_error"
                elif not baseline_failures:
                    result["reason"] = "baseline_has_no_confirmed_test_failures"
                elif not candidate_resolved:
                    result["reason"] = "candidate_did_not_pass_all_baseline_failures"
                elif not no_skip_increase:
                    result["reason"] = "candidate_increased_skipped_tests"
                else:
                    result["reason"] = "candidate_tests_failed_or_timed_out"
            else:
                result["reason"] = "patch_application_failed"
            result["sandbox_discarded"] = True

        current = {name: self._sha256(path.read_bytes()) for name, path in copy_map.items()}
        result["live_files_unchanged"] = current == originals
        if not result["live_files_unchanged"]:
            result["accepted"] = False
            result["reason"] = "live_project_hash_changed"
        return result

    def save_report(self, report: dict[str, Any], report_dir: str | Path) -> Path:
        """Save a unique report without overwriting prior reports."""
        directory = Path(report_dir).resolve()
        if not directory.is_relative_to(self.root):
            raise CandidateRejected("Report directory must be inside project root")
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        destination = directory / f"candidate-report-{stamp}.json"
        payload = {
            "version": self.VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            **report,
        }
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return destination
