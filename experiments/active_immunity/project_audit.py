"""Read-only AST-based project and test risk discovery.

Findings are review candidates, not proof of vulnerabilities. Files are parsed,
never imported or executed. Source and tests are reported separately.
"""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path
from typing import Any

EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "site-packages", "node_modules",
    "dist", "build", ".pytest_cache", ".mypy_cache", ".ruff_cache",
}
MAX_SOURCE_BYTES = 1_000_000

SECURITY_INVARIANT_CATALOG = {
    "PY-OPTIONAL-SECURITY-BOOTSTRAP-IMPORT": {
        "area": "startup_security",
        "severity": "review",
        "intent": "SecurityBootstrap must not silently disappear after an import failure.",
        "evidence": "AST pattern for broad import exception plus SecurityBootstrap=None fallback.",
    },
    "PY-P2P-OPTIONAL-STARTUP-GUARD": {
        "area": "network_startup",
        "severity": "high",
        "intent": "P2P startup must reject a missing or invalid mandatory security guard.",
        "evidence": "AST pattern for a positive callable-only branch that does not reject a missing guard.",
    },
    "PY-COARSE-BODY-AUTHORIZATION": {
        "area": "body_authorization",
        "severity": "review",
        "intent": "Body authorization should account for the requested operation, not only a broad capability.",
        "evidence": "AST pattern for unused operation argument and body_manage-only check.",
    },
    "PY-CANDIDATE-EXECUTION-NOT-OPT-IN": {
        "area": "candidate_execution",
        "severity": "high",
        "intent": "Candidate patch execution must be disabled by default and require an explicit opt-in guard.",
        "evidence": "CandidateLab.evaluate_unified_diff signature default plus explicit rejection guard.",
    },
}


def _call_name(node: ast.Call) -> str:
    parts: list[str] = []
    current: ast.AST = node.func
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
    return ".".join(reversed(parts))


def _module_name(relative: Path) -> str:
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _component_inventory(paths: list[Path], root: Path) -> dict[str, Any]:
    """Inventory security-relevant components from declarations and Core references."""
    targets = {
        "permission_gate": {"PermissionGate"},
        "smsa": {"SMSA"},
        "security_bootstrap": {"SecurityBootstrap"},
        "scp": {"SCP1", "SCP1ZeroTrust"},
        "identity": {"Identity", "NodeIdentity"},
        "trust": {"PeerSecurity", "TrustStore", "TrustRegistry"},
        "continuity": {"ContinuityShadow", "ContinuityState", "ContinuityIdentity"},
        "memory": {"MemoryVault", "MemoryIntegrity", "MemoryV2Runtime"},
        "event_journal": {"EventJournal"},
        "lifecycle": {"BackgroundLifecycle"},
        "immune_memory": {"ImmuneMemory"},
        "sis_integrity": {"SISIntegrity", "AnchorLedger", "PersistentWitness"},
        "p2p": {"P2PNetwork"},
        "body": {"Body", "AndroidBody", "NullBody"},
        "economy": {"Economy"},
    }
    declared: set[str] = set()
    imported: set[str] = set()
    core_wired: set[str] = set()
    for relative in paths:
        path = root / relative
        try:
            tree = ast.parse(path.read_bytes(), filename=relative.as_posix())
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                declared.add(node.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.asname or alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                imported.update(alias.asname or alias.name for alias in node.names)
            if relative.name == "symbiont_core.py" and isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    core_wired.add(func.id)
                elif isinstance(func, ast.Attribute):
                    core_wired.add(func.attr)
    details = {}
    for key, names in targets.items():
        found_declared = sorted(names & declared)
        found_imported = sorted(names & imported)
        wired = sorted(names & core_wired)
        details[key] = {
            "present": bool(found_declared or found_imported),
            "declared": found_declared,
            "imported": found_imported,
            "core_referenced": wired,
            "status": "FOUND" if (found_declared or found_imported) else "NOT_FOUND",
        }
    return details


def _dependency_discovery(
    paths: list[Path], root: Path, *, parse_errors: list[dict[str, str]], files_skipped: int
) -> dict[str, Any]:
    """Build a best-effort static import graph and explicitly report blind spots."""
    local_modules = {_module_name(path) for path in paths}
    local_roots = {name.split(".", 1)[0] for name in local_modules if name}
    edges: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    dynamic_sites: list[dict[str, Any]] = []
    import_sites = 0
    resolved_sites = 0
    external_sites = 0

    def resolve_from_module(source_path: Path, node: ast.ImportFrom) -> str:
        module = node.module or ""
        if node.level == 0:
            return module
        current = _module_name(source_path)
        package_parts = current.split(".") if source_path.name == "__init__.py" else current.split(".")[:-1]
        keep = max(0, len(package_parts) - (node.level - 1))
        base = package_parts[:keep]
        return ".".join([*base, *([module] if module else [])]).strip(".")

    def local_target(target: str) -> str | None:
        return target if target in local_modules else None

    for relative in paths:
        try:
            tree = ast.parse((root / relative).read_bytes(), filename=relative.as_posix())
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        source = _module_name(relative)
        for node in ast.walk(tree):
            targets: list[tuple[str, str]] = []
            if isinstance(node, ast.Import):
                targets = [(alias.name, "import") for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = resolve_from_module(relative, node)
                if base:
                    targets.append((base, "from_import"))
                    # Only consider imported names as child modules when that
                    # exact module exists in this project; imported symbols are
                    # not mislabeled as unresolved local dependencies.
                    for alias in node.names:
                        child = f"{base}.{alias.name}"
                        if alias.name != "*" and child in local_modules:
                            targets.append((child, "from_import_child"))
            if targets:
                import_sites += 1
            for target, relation in targets:
                resolved = local_target(target)
                if resolved:
                    resolved_sites += 1
                    edge = {
                        "source": source, "target": resolved, "relation": "imports",
                        "import_kind": relation,
                        "evidence_type": "ast_static", "status": "candidate",
                        "line": getattr(node, "lineno", None),
                        "imported_name": target,
                        "limitation": "Static import evidence only; it does not prove runtime use or successful interaction.",
                    }
                    if edge not in edges:
                        edges.append(edge)
                elif target.split(".", 1)[0] in local_roots:
                    unresolved.append({
                        "source": source, "target": target,
                        "line": getattr(node, "lineno", None),
                        "status": "unresolved_local_candidate",
                        "reason": "Import appears to target the project namespace but no matching scanned module was resolved.",
                    })
                else:
                    external_sites += 1

            if isinstance(node, ast.Call):
                call_name = _call_name(node)
                if call_name in {"__import__", "builtins.__import__", "importlib.import_module"}:
                    dynamic_sites.append({
                        "source": source, "line": getattr(node, "lineno", None),
                        "call": call_name, "status": "dynamic_dependency_unresolved",
                    })

    edges.sort(key=lambda item: (item["source"], item["target"], item["line"] or 0, item["relation"]))
    unresolved.sort(key=lambda item: (item["source"], item["line"] or 0, item["target"]))
    dynamic_sites.sort(key=lambda item: (item["source"], item["line"] or 0))
    # files_skipped counts configured exclusions (backup/build/cache paths),
    # not unreadable project source. They are reported but do not invalidate
    # the declared scan scope.
    gaps = bool(unresolved or dynamic_sites or parse_errors)
    return {
        "mode": "static_import_graph_with_coverage_accounting",
        "status": "PARTIAL" if gaps else "STATIC_ONLY_NO_KNOWN_GAPS",
        "runtime_observed": False,
        "source_module_count": len(local_modules),
        "import_sites": import_sites,
        "resolved_local_import_sites": resolved_sites,
        "external_import_sites": external_sites,
        "edge_count": len(edges),
        "edges": edges,
        "unresolved_local_candidates": unresolved,
        "unresolved_count": len(unresolved),
        "dynamic_import_sites": dynamic_sites,
        "dynamic_import_count": len(dynamic_sites),
        "parse_error_count": len(parse_errors),
        "files_excluded_by_scope": files_skipped,
        "limitations": [
            "AST import analysis does not resolve reflection, dependency injection, plugin registries, configuration-driven loading, callbacks, IPC, or network dependencies.",
            "A resolved import is not proof of runtime execution or a behavioral dependency.",
            "No runtime dependency tracing is performed by this scanner.",
        ],
    }


def _risk_assessment(
    findings: list[dict[str, Any]], invariant_diagnostics: dict[str, Any],
    linkage_diagnostics: dict[str, Any], dependency_discovery: dict[str, Any],
    project_coverage: dict[str, Any],
) -> dict[str, Any]:
    """Calculate a transparent prioritization score; never interpret it as probability."""
    weights = {"critical": 13, "high": 8, "review": 3, "low": 1}
    items: list[dict[str, Any]] = []
    for finding in findings:
        base_points = weights.get(finding["severity"], 1)
        test_context = finding.get("file_kind") == "test"
        points = max(1, round(base_points * 0.5)) if test_context else base_points
        items.append({
            "origin": "pattern_finding", "rule_id": finding["rule_id"],
            "path": finding["path"], "line": finding.get("line"),
            "severity": finding["severity"], "base_points": base_points,
            "test_context_adjustment": 0.5 if test_context else 1.0,
            "points": points, "status": finding.get("status", "candidate"),
        })
    for check in invariant_diagnostics.get("checks", []):
        items.append({
            "origin": "security_invariant", "rule_id": check["rule_id"],
            "path": check["path"], "line": check.get("line"),
            "severity": check.get("severity", "review"),
            "points": weights.get(check.get("severity", "review"), 1),
            "status": check.get("status", "REVIEW_REQUIRED"),
        })
    raw_score = sum(item["points"] for item in items)
    coverage_gaps = []
    if linkage_diagnostics.get("status") in {"UNKNOWN", "REVIEW_REQUIRED"}:
        coverage_gaps.append({"area": "security_linkage", "status": linkage_diagnostics.get("status")})
    if project_coverage.get("non_python_files_not_scanned", 0):
        coverage_gaps.append({
            "area": "language_scope", "status": "NOT_SCANNED",
            "non_python_files": project_coverage["non_python_files_not_scanned"],
            "extensions": project_coverage.get("non_python_extensions", {}),
        })
    if dependency_discovery.get("status") == "PARTIAL":
        coverage_gaps.append({
            "area": "dependency_discovery", "status": "PARTIAL",
            "unresolved": dependency_discovery.get("unresolved_count", 0),
            "dynamic_imports": dependency_discovery.get("dynamic_import_count", 0),
            "parse_errors": dependency_discovery.get("parse_error_count", 0),
            "files_excluded_by_scope": dependency_discovery.get("files_excluded_by_scope", 0),
        })
    return {
        "model": "weighted_candidate_priority_v1",
        "score": min(100, raw_score), "uncapped_score": raw_score,
        "score_cap": 100, "is_probability": False,
        "weights": weights,
        "test_context_factor": 0.5,
        "candidate_count": len(items),
        "counts_by_severity": {
            severity: sum(item["severity"] == severity for item in items)
            for severity in weights
        },
        "items": items,
        "coverage_gaps": coverage_gaps,
        "interpretation": "Prioritization aid only. Static candidates and coverage gaps are not confirmed vulnerabilities or a security certification.",
    }


def _is_false_keyword(call: ast.Call, name: str) -> bool:
    return any(
        keyword.arg == name
        and isinstance(keyword.value, ast.Constant)
        and keyword.value.value is False
        for keyword in call.keywords
    )


def _credential_assignment_names(node: ast.AST) -> list[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    names: list[str] = []
    for target in targets:
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            names.extend(item.id for item in target.elts if isinstance(item, ast.Name))
    return names


_CREDENTIAL_NAME = re.compile(r"(?:password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key|client[_-]?secret)", re.I)


def _finding(rule: str, relative: Path, is_test: bool, node: ast.AST,
             severity: str, reason: str, digest: str, **extra: Any) -> dict[str, Any]:
    item = {
        "rule_id": rule,
        "path": relative.as_posix(),
        "file_kind": "test" if is_test else "source",
        "line": getattr(node, "lineno", None),
        "severity": severity,
        "status": "candidate",
        "confidence": "pattern_match",
        "source_sha256": digest,
        "reason": reason,
    }
    item.update(extra)
    return item


def _is_excluded(relative: Path) -> bool:
    """Exclude tooling and known local snapshot/backup directories."""
    for part in relative.parts:
        lower = part.lower()
        if part in EXCLUDED_DIRS:
            return True
        if lower.startswith(".stage"):
            return True
        if lower.startswith((".identity-", ".immune-")) and any(
            marker in lower for marker in ("backup", "prepatch")
        ):
            return True
        if lower in {"backup", "backups"} or lower.startswith(("backup-", "backup_")):
            return True
        if lower.startswith(".") and any(
            marker in lower for marker in ("backup", "prepatch")
        ):
            return True
    return False



def _security_linkage_diagnostics(paths: list[Path], root: Path) -> dict[str, Any]:
    """Report narrow AST evidence for key Core security wiring patterns.

    These checks establish only that expected source patterns are present;
    they do not prove runtime execution, correct ordering, or authorization.
    """
    core_path = next((path for path in paths if path.as_posix() == "symbiont_core.py"), None)
    if core_path is None:
        return {
            "mode": "static_ast_pattern_checks",
            "runtime_observed": False,
            "status": "UNKNOWN",
            "reason": "symbiont_core_source_not_scanned",
            "checks": [],
        }
    try:
        tree = ast.parse((root / core_path).read_bytes(), filename=core_path.as_posix())
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        return {
            "mode": "static_ast_pattern_checks",
            "runtime_observed": False,
            "status": "UNKNOWN",
            "reason": type(exc).__name__,
            "checks": [],
        }

    def assigned_instance(attribute: str, class_name: str) -> int | None:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            value = node.value
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if value is None:
                continue
            matching_call = any(
                isinstance(candidate, ast.Call)
                and isinstance(candidate.func, ast.Name)
                and candidate.func.id == class_name
                for candidate in ast.walk(value)
            )
            if not matching_call:
                continue
            for target in targets:
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                        and target.value.id == "self" and target.attr == attribute):
                    return node.lineno
        return None

    def has_attribute_chain(chain: tuple[str, ...]) -> int | None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            parts = [node.attr]
            current = node.value
            while isinstance(current, ast.Attribute):
                parts.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name):
                parts.append(current.id)
            if tuple(reversed(parts)) == chain:
                return node.lineno
        return None

    def has_call_chain(chain: tuple[str, ...]) -> int | None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                parts = [func.attr] if isinstance(func, ast.Attribute) else [func.id] if isinstance(func, ast.Name) else []
                current = func.value if isinstance(func, ast.Attribute) else None
                while isinstance(current, ast.Attribute):
                    parts.append(current.attr)
                    current = current.value
                if isinstance(current, ast.Name):
                    parts.append(current.id)
                if tuple(reversed(parts)) == chain:
                    return node.lineno
        return None

    specs = [
        ("CORE_PERMISSION_GATE_INSTANCE", assigned_instance("permissions", "PermissionGate")),
        ("CORE_SECURITY_BOOTSTRAP_INSTANCE", assigned_instance("security_bootstrap", "SecurityBootstrap")),
        ("BOOTSTRAP_GUARDS_P2P_START", has_attribute_chain(("self", "p2p", "security_startup_guard"))),
        ("CORE_IMMUNE_MEMORY_INSTANCE", assigned_instance("immune_memory", "ImmuneMemory")),
        ("CORE_SIS_INTEGRITY_INSTANCE", assigned_instance("sis_integrity", "SISIntegrity")),
        ("JOURNAL_FEEDS_IMMUNE_EVIDENCE", has_call_chain(("self", "journal", "add_listener"))),
        ("CORE_P2P_INSTANCE", assigned_instance("p2p", "P2PNetwork")),
    ]
    checks = [{
        "rule_id": rule,
        "status": "STATIC_PATTERN_FOUND" if line is not None else "NOT_CONFIRMED",
        "path": core_path.as_posix(),
        "line": line,
        "evidence_type": "ast_static",
        "limitation": "Source pattern only; does not prove runtime execution, ordering, or correct behavior.",
    } for rule, line in specs]
    return {
        "mode": "static_ast_pattern_checks",
        "runtime_observed": False,
        "status": "REVIEW_REQUIRED" if any(item["status"] == "NOT_CONFIRMED" for item in checks) else "PATTERNS_PRESENT",
        "checks": checks,
    }


def _security_invariant_diagnostics(paths: list[Path], root: Path) -> dict[str, Any]:
    """Find narrowly defined security-invariant gaps without executing code.

    These are review candidates, not vulnerability proofs. Rules deliberately
    require recognizable AST shapes and preserve UNKNOWN when evidence is absent.
    """
    checks: list[dict[str, Any]] = []
    observed_safe_patterns: set[str] = set()

    def add(rule_id: str, relative: Path, node: ast.AST, reason: str,
            evidence: str, source_sha256: str) -> None:
        checks.append({
            "rule_id": rule_id,
            "status": "REVIEW_REQUIRED",
            "severity": "high" if rule_id == "PY-P2P-OPTIONAL-STARTUP-GUARD" else "review",
            "path": relative.as_posix(),
            "line": getattr(node, "lineno", None),
            "evidence_type": "ast_static",
            "confidence": "pattern_match",
            "reason": reason,
            "evidence": evidence,
            "runtime_observed": False,
            "source_sha256": source_sha256,
        })

    for relative in paths:
        try:
            raw_source = (root / relative).read_bytes()
            tree = ast.parse(raw_source, filename=relative.as_posix())
            source_digest = hashlib.sha256(raw_source).hexdigest()
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue

        # A critical security bootstrap hidden behind a broad optional import
        # fallback can silently disappear while Core continues initializing.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try):
                continue
            imports_bootstrap = any(
                isinstance(child, ast.ImportFrom)
                and child.module == "core.security_bootstrap"
                and any(alias.name == "SecurityBootstrap" for alias in child.names)
                for child in ast.walk(ast.Module(body=node.body, type_ignores=[]))
            )
            suppresses_bootstrap = any(
                isinstance(child, (ast.Assign, ast.AnnAssign))
                and any(name == "SecurityBootstrap" for name in _credential_assignment_names(child))
                and isinstance(child.value, ast.Constant)
                and child.value.value is None
                for handler in node.handlers
                for child in ast.walk(ast.Module(body=handler.body, type_ignores=[]))
            )
            broad_handler = any(
                handler.type is None
                or (isinstance(handler.type, ast.Name) and handler.type.id == "Exception")
                for handler in node.handlers
            )
            if imports_bootstrap and suppresses_bootstrap and broad_handler:
                add(
                    "PY-OPTIONAL-SECURITY-BOOTSTRAP-IMPORT", relative, node,
                    "SecurityBootstrap import failure is suppressed and replaced with None; Core may continue without the security startup guard.",
                    "core.security_bootstrap import is inside try/except Exception and fallback assigns SecurityBootstrap = None",
                    source_digest,
                )

        candidate_lab = next((item for item in ast.walk(tree)
                              if isinstance(item, ast.ClassDef) and item.name == "CandidateLab"), None)
        if candidate_lab is not None:
            evaluator = next((item for item in candidate_lab.body
                              if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                              and item.name == "evaluate_unified_diff"), None)
            if evaluator is not None:
                args = list(evaluator.args.args)
                defaults = list(evaluator.args.defaults)
                default_start = len(args) - len(defaults)
                opt_in_default_false = False
                for index, arg in enumerate(args):
                    if arg.arg == "allow_local_execution" and index >= default_start:
                        default = defaults[index - default_start]
                        opt_in_default_false = (
                            isinstance(default, ast.Constant) and default.value is False
                        )
                        break
                explicit_rejection = any(
                    isinstance(child, ast.If)
                    and isinstance(child.test, ast.UnaryOp)
                    and isinstance(child.test.op, ast.Not)
                    and isinstance(child.test.operand, ast.Name)
                    and child.test.operand.id == "allow_local_execution"
                    and any(isinstance(descendant, ast.Raise) for descendant in ast.walk(child))
                    for child in ast.walk(evaluator)
                )
                if opt_in_default_false and explicit_rejection:
                    observed_safe_patterns.add("PY-CANDIDATE-EXECUTION-NOT-OPT-IN")
                else:
                    add(
                        "PY-CANDIDATE-EXECUTION-NOT-OPT-IN", relative, evaluator,
                        "Candidate patch execution does not have both a False-by-default opt-in parameter and an explicit rejection guard.",
                        "CandidateLab execution opt-in guard is missing or weakened",
                        source_digest,
                    )

        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            if node.name == "authorize_body_operation":
                args = {arg.arg for arg in node.args.args}
                operation_used = any(
                    isinstance(child, ast.Name) and child.id == "operation"
                    and isinstance(child.ctx, ast.Load)
                    for child in ast.walk(node)
                )
                body_manage_check = any(
                    isinstance(child, ast.Call)
                    and _call_name(child).endswith("check")
                    and child.args
                    and isinstance(child.args[0], ast.Constant)
                    and child.args[0].value == "body_manage"
                    for child in ast.walk(node)
                )
                if "operation" in args and body_manage_check and not operation_used:
                    add(
                        "PY-COARSE-BODY-AUTHORIZATION", relative, node,
                        "Authorization method accepts an operation parameter but does not use it; only the broad body_manage capability is checked.",
                        "operation parameter is unused; body_manage check is present",
                        source_digest,
                    )

            if node.name == "start":
                class_node = next((parent for parent in ast.walk(tree)
                                   if isinstance(parent, ast.ClassDef)
                                   and node in parent.body), None)
                if class_node is None or class_node.name != "P2PNetwork":
                    continue
                guard_loaded = any(
                    isinstance(child, ast.Attribute) and child.attr == "security_startup_guard"
                    for child in ast.walk(node)
                )
                optional_callable_branch = any(
                    isinstance(child, ast.If)
                    and isinstance(child.test, ast.Call)
                    and _call_name(child.test) == "callable"
                    and child.test.args
                    and isinstance(child.test.args[0], ast.Name)
                    and child.test.args[0].id == "guard"
                    and not child.orelse
                    and any(
                        isinstance(descendant, ast.Call)
                        and isinstance(descendant.func, ast.Name)
                        and descendant.func.id == "guard"
                        for statement in child.body
                        for descendant in ast.walk(statement)
                    )
                    for child in ast.walk(node)
                )
                if guard_loaded and optional_callable_branch:
                    add(
                        "PY-P2P-OPTIONAL-STARTUP-GUARD", relative, node,
                        "P2P start invokes the startup guard only when callable; a missing or invalid guard may leave startup unguarded.",
                        "callable(guard) gates the guard invocation without a mandatory rejection branch",
                        source_digest,
                    )

    checks.sort(key=lambda item: (item["path"], item["line"] or 0, item["rule_id"]))
    return {
        "mode": "static_security_invariant_patterns",
        "runtime_observed": False,
        "status": "REVIEW_REQUIRED" if checks else "NO_KNOWN_PATTERN_MATCH",
        "catalog": SECURITY_INVARIANT_CATALOG,
        "catalog_rule_count": len(SECURITY_INVARIANT_CATALOG),
        "catalog_status": {
            rule_id: (
                "REVIEW_REQUIRED" if any(item["rule_id"] == rule_id for item in checks)
                else "STATIC_PATTERN_PRESENT_NOT_RUNTIME_VERIFIED"
                if rule_id in observed_safe_patterns else "UNKNOWN"
            )
            for rule_id in SECURITY_INVARIANT_CATALOG
        },
        "checks": checks,
        "not_observed_is_not_pass": True,
        "limitations": [
            "Pattern matches are candidates, not proof of exploitable vulnerabilities.",
            "Interprocedural control flow, runtime configuration, and dynamic dispatch are not resolved.",
            "Absence of a finding is not proof that an invariant holds.",
        ],
    }

def scan_project(project_root: str | Path) -> dict[str, Any]:
    """Inspect Python source and tests without importing or changing project files."""
    root = Path(project_root).resolve(strict=True)
    findings: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    source_files: list[Path] = []
    test_files: list[Path] = []
    skipped = 0

    for path in sorted(root.rglob("*.py")):
        try:
            relative = path.relative_to(root)
            if _is_excluded(relative):
                skipped += 1
                continue
            if path.is_symlink():
                errors.append({"path": relative.as_posix(), "error": "symlink_not_scanned"})
                continue
            if not path.is_file():
                skipped += 1
                continue
            raw = path.read_bytes()
            if len(raw) > MAX_SOURCE_BYTES:
                errors.append({"path": relative.as_posix(), "error": "source_size_limit"})
                continue
            try:
                tree = ast.parse(raw, filename=relative.as_posix())
            except (SyntaxError, UnicodeDecodeError) as exc:
                errors.append({"path": relative.as_posix(), "error": type(exc).__name__})
                continue
            is_test = "tests" in relative.parts or path.name.startswith("test_")
            (test_files if is_test else source_files).append(relative)
            digest = hashlib.sha256(raw).hexdigest()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    names = _credential_assignment_names(node)
                    value = node.value
                    if (any(_CREDENTIAL_NAME.search(name) for name in names)
                            and isinstance(value, ast.Constant)
                            and isinstance(value.value, str) and value.value.strip()):
                        findings.append(_finding(
                            "PY-HARDCODED-CREDENTIAL-CANDIDATE", relative, is_test,
                            node, "high",
                            "Credential-like variable is assigned a string literal; verify whether it is a placeholder. Value is intentionally redacted.",
                            digest, value_redacted=True,
                        ))
                if not isinstance(node, ast.Call):
                    continue
                name = _call_name(node)
                rule = None
                severity = "review"
                reason = "Review call site and data flow; this pattern alone is not proof of a vulnerability."
                if name in {"eval", "exec"}:
                    rule, severity = "PY-DYNAMIC-CODE-EXECUTION", "high"
                    reason = "Dynamic code execution requires review of input provenance."
                elif name == "os.system":
                    rule, severity = "PY-OS-SHELL-COMMAND", "high"
                    reason = "Shell command invocation requires review of argument control and quoting."
                elif name.startswith("subprocess.") and any(
                    kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                    for kw in node.keywords
                ):
                    rule, severity = "PY-SUBPROCESS-SHELL-TRUE", "high"
                    reason = "subprocess shell=True requires review of command construction."
                elif name in {"pickle.load", "pickle.loads", "marshal.loads"}:
                    rule, severity = "PY-UNSAFE-DESERIALIZATION", "high"
                    reason = "Deserializer requires review of whether input can be untrusted."
                elif name == "yaml.load":
                    rule = "PY-YAML-LOAD-REVIEW"
                    reason = "Review loader argument and library version; safe loading is preferred for untrusted data."
                elif name in {"hashlib.md5", "hashlib.sha1"}:
                    rule = "PY-WEAK-HASH-ALGORITHM"
                    reason = "Determine whether this legacy hash is used for security decisions."
                elif name == "ssl._create_unverified_context":
                    rule, severity = "PY-TLS-CERTIFICATE-VERIFICATION-DISABLED", "high"
                    reason = "TLS context explicitly bypasses certificate verification."
                elif name == "tempfile.mktemp":
                    rule, severity = "PY-INSECURE-TEMPFILE-NAME", "high"
                    reason = "mktemp returns an unreserved name and can introduce a race; use a secure creation API."
                elif (name.startswith(("requests.", "httpx.")) and _is_false_keyword(node, "verify")):
                    rule, severity = "PY-HTTP-TLS-VERIFY-DISABLED", "high"
                    reason = "HTTP client call explicitly disables TLS certificate verification."
                elif name.startswith("os.chmod") and node.args and isinstance(node.args[-1], ast.Constant):
                    mode = node.args[-1].value
                    if isinstance(mode, int) and mode & 0o077 == 0o077:
                        rule = "PY-WORLD_ACCESS_FILE_MODE"
                        reason = "File mode grants permissions to group and others; verify whether sensitive data is involved."
                if rule:
                    findings.append(_finding(
                        rule, relative, is_test, node, severity, reason, digest,
                    ))
        except OSError as exc:
            errors.append({"path": str(path), "error": type(exc).__name__})

    non_python_extensions: dict[str, int] = {}
    non_python_count = 0
    for candidate in root.rglob("*"):
        try:
            relative = candidate.relative_to(root)
            if _is_excluded(relative) or candidate.is_symlink() or not candidate.is_file():
                continue
            if candidate.suffix.lower() != ".py":
                non_python_count += 1
                name_lower = candidate.name.lower()
                if any(marker in name_lower for marker in (
                    ".before-", ".pre-", ".bak_", ".v8", ".step", ".backup"
                )):
                    extension = "[backup_snapshot]"
                else:
                    extension = candidate.suffix.lower() or "[no_extension]"
                non_python_extensions[extension] = non_python_extensions.get(extension, 0) + 1
        except OSError:
            continue
    project_coverage = {
        "language_scope": ["python"],
        "non_python_files_not_scanned": non_python_count,
        "non_python_extensions": dict(sorted(non_python_extensions.items())),
        "python_scan_complete_within_scope": not errors,
        "whole_project_scan_complete": not errors and non_python_count == 0,
    }

    inventory = _component_inventory(source_files, root)
    linkage = _security_linkage_diagnostics(source_files, root)
    invariants = _security_invariant_diagnostics(source_files, root)
    dependencies = _dependency_discovery(
        source_files, root, parse_errors=errors, files_skipped=skipped
    )
    source_count = sum(item["file_kind"] == "source" for item in findings)
    test_count = len(findings) - source_count
    complete = not errors
    risk = _risk_assessment(findings, invariants, linkage, dependencies, project_coverage)
    return {
        "scanner": "SSS-PROJECT-AUDIT/0.6",
        "mode": "read_only_ast_candidate_discovery",
        "verdict": "CANDIDATES_ONLY_NOT_A_SECURITY_CERTIFICATION",
        "scan_complete": complete,
        "coverage": {
            "source_files_scanned": len(source_files),
            "test_files_scanned": len(test_files),
            "source_findings": source_count,
            "test_findings": test_count,
            "non_python_files_not_scanned": non_python_count,
        },
        "project_coverage": project_coverage,
        "trend": {"available": False, "reason": "trusted_historical_snapshots_unavailable"},
        "files_scanned": len(source_files) + len(test_files),
        "files_skipped": skipped, "errors": errors,
        "component_inventory": {key: value["present"] for key, value in inventory.items()},
        "component_inventory_details": inventory,
        "security_linkage_diagnostics": linkage,
        "security_invariant_diagnostics": invariants,
        "dependency_discovery": dependencies,
        "finding_count": len(findings), "findings": findings,
        "risk_assessment": risk,
        "risk_index": risk["score"], "risk_index_is_probability": False,
    }


__all__ = ["scan_project"]
