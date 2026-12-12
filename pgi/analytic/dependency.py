"""Read-only Python AST import graph with explicit coverage limitations."""
from __future__ import annotations
import ast
from pathlib import Path

EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", "build", "dist"}


def _module(path: Path) -> str:
    parts = list(path.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def discover_dependencies(root: str | Path, *, max_files: int = 10000) -> dict:
    root = Path(root).resolve()
    files = sorted(p for p in root.rglob("*.py") if not (set(p.relative_to(root).parts) & EXCLUDED))
    truncated = len(files) > max_files
    files = files[:max_files]
    modules = {_module(p.relative_to(root)) for p in files}
    roots = {m.split(".", 1)[0] for m in modules if m}
    edges, unresolved, dynamic, parse_errors = [], [], [], []
    for path in files:
        rel = path.relative_to(root)
        source = _module(rel)
        try:
            tree = ast.parse(path.read_bytes(), filename=rel.as_posix())
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            parse_errors.append({"path": rel.as_posix(), "error": type(exc).__name__})
            continue
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    pkg = source.split(".") if rel.name == "__init__.py" else source.split(".")[:-1]
                    keep = max(0, len(pkg) - (node.level - 1))
                    base = ".".join(pkg[:keep] + ([base] if base else []))
                if base:
                    targets.append(base)
                # Imported symbols are not assumed to be child modules. Add a
                # child edge only when that exact module exists in this project.
                targets.extend(
                    f"{base}.{a.name}" for a in node.names
                    if a.name != "*" and f"{base}.{a.name}" in modules
                )
            for target in targets:
                if target in modules:
                    edges.append({"source": source, "target": target, "line": node.lineno,
                                  "kind": "ast_import", "status": "STATIC_CANDIDATE"})
                elif target.split(".",  1)[0] in roots:
                    unresolved.append({"source": source, "target": target, "line": node.lineno})
            if isinstance(node, ast.Call):
                f = node.func
                name = f.id if isinstance(f, ast.Name) else (f"{f.value.id}.{f.attr}" if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else "")
                if name in {"__import__", "importlib.import_module", "builtins.__import__"}:
                    dynamic.append({"source": source, "line": node.lineno, "call": name})
    edges = sorted({(e["source"], e["target"], e["line"]): e for e in edges}.values(), key=lambda e: (e["source"], e["target"], e["line"]))
    gaps = bool(unresolved or dynamic or parse_errors or truncated)
    return {
        "schema": "PGI-DEPENDENCY-GRAPH/1", "mode": "READ_ONLY_AST",
        "status": "PARTIAL" if gaps else "STATIC_ONLY_NO_KNOWN_GAPS",
        "runtime_observed": False, "root": str(root), "files_scanned": len(files),
        "truncated": truncated, "edge_count": len(edges), "edges": edges,
        "unresolved_local_candidates": unresolved, "dynamic_import_sites": dynamic,
        "parse_errors": parse_errors,
        "limitations": [
            "AST imports are static candidates, not proof of runtime execution or successful interaction.",
            "Reflection, dependency injection, callbacks, configuration, IPC and network links may be absent.",
            "No runtime dependency tracing or code execution is performed.",
        ],
    }
