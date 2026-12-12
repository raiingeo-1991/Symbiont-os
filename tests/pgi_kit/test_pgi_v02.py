import tempfile
from pathlib import Path

from pgi.analytic.dependency import discover_dependencies
from pgi.analytic.registry import PGIRegistry
from pgi.analytic.scenarios import PGIScenarioEngine


class FakeCore:
    journal = object()
    memory = object()
    memory_integrity = object()
    immune_memory = object()
    sis_integrity = None
    permissions = object()
    immunity_worker = object()


def test_registry_marks_missing_component_unavailable():
    result = PGIRegistry().inventory(FakeCore())
    states = {x["key"]: x["availability"] for x in result["components"]}
    assert states["sis_integrity"] == "UNAVAILABLE"
    assert states["event_journal"] == "AVAILABLE"
    assert all(x["status"] == "DECLARED" for x in result["boundaries"])


def test_scenario_engine_does_not_promote_hypothesis_to_fact_or_action():
    result = PGIScenarioEngine().evaluate({"metrics": {
        "event_journal.valid": False,
        "sis_integrity.witness_enabled": False,
    }})
    assert result["scenario_count"] == 2
    assert all(x["classification"] == "HYPOTHESIS" for x in result["scenarios"])
    assert all(x["action"] == "NONE" for x in result["scenarios"])


def test_ast_graph_is_read_only_and_marks_edges_static_candidate():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "pkg").mkdir()
        (root / "pkg" / "__init__.py").write_text("from .a import f\n")
        (root / "pkg" / "a.py").write_text("def f(): return 1\n")
        result = discover_dependencies(root)
    assert result["runtime_observed"] is False
    assert result["edge_count"] >= 1
    assert all(edge["status"] == "STATIC_CANDIDATE" for edge in result["edges"])


def test_ast_graph_reports_dynamic_import_as_coverage_gap():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "x.py").write_text("import importlib\nimportlib.import_module('pkg.mod')\n")
        result = discover_dependencies(root)
    assert result["status"] == "PARTIAL"
    assert result["dynamic_import_sites"]
