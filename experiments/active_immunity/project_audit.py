"""Read-only AST-based project and test risk discovery.

Findings are review candidates, not proof of vulnerabilities. Files are parsed,
never imported or executed. Source and tests are reported separately.
"""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Any

EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "site-packages", "node_modules",
    "dist", "build", ".pytest_cache", ".mypy_cache", ".ruff_cache",
}
MAX_SOURCE_BYTES = 1_000_000


def _call_name(node: ast.Call) -> str:
    parts: list[str] = []
    current: ast.AST = node.func
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
    return ".".join(reversed(parts))


def _component_inventory(paths: list[Path], root: Path) -> dict[str, Any]:
    """Inventory components from declarations/imports and Core wiring, not filenames."""
    targets = {
        "permission_gate": {"PermissionGate"},
        "smsa": {"SMSA"},
        "scp": {"SCP1", "SCP1ZeroTrust", "NodeIdentity"},
        "identity": {"Identity", "NodeIdentity"},
        "continuity": {"ContinuityShadow", "ContinuityState", "ContinuityIdentity"},
        "memory": {"MemoryVault", "MemoryIntegrity", "MemoryV2Runtime"},
        "p2p": {"P2PNetwork"},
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
            if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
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
                if rule:
                    findings.append({
                        "rule_id": rule, "path": relative.as_posix(),
                        "file_kind": "test" if is_test else "source",
                        "line": getattr(node, "lineno", None), "severity": severity,
                        "status": "candidate", "confidence": "pattern_match",
                        "source_sha256": digest, "reason": reason,
                    })
        except OSError as exc:
            errors.append({"path": str(path), "error": type(exc).__name__})

    inventory = _component_inventory(source_files, root)
    source_count = sum(item["file_kind"] == "source" for item in findings)
    test_count = len(findings) - source_count
    complete = not errors
    risk_index = min(100, sum({"high": 8, "review": 3}.get(x["severity"], 1) for x in findings))
    return {
        "scanner": "SSS-PROJECT-AUDIT/0.3",
        "mode": "read_only_ast_candidate_discovery",
        "verdict": "CANDIDATES_ONLY_NOT_A_SECURITY_CERTIFICATION",
        "scan_complete": complete,
        "coverage": {
            "source_files_scanned": len(source_files),
            "test_files_scanned": len(test_files),
            "source_findings": source_count,
            "test_findings": test_count,
        },
        "trend": {"available": False, "reason": "trusted_historical_snapshots_unavailable"},
        "files_scanned": len(source_files) + len(test_files),
        "files_skipped": skipped, "errors": errors,
        "component_inventory": {key: value["present"] for key, value in inventory.items()},
        "component_inventory_details": inventory,
        "finding_count": len(findings), "findings": findings,
        "risk_index": risk_index, "risk_index_is_probability": False,
    }


__all__ = ["scan_project"]
