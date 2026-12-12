import hashlib
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "experiments" / "active_immunity"))

from mutation_drill import MutationDrill, apply_point, mutation_points  # noqa: E402

GATE = '''\
class Gate:
    def __init__(self):
        self.values = {"read": False, "write": False}

    def allow(self, cap):
        self.values[cap] = True

    def check(self, cap):
        return bool(self.values.get(cap, False))

    def limit_ok(self, n):
        return n <= 10
'''

# Strong tests notice every change in Gate; the weak file never tests limit_ok.
STRONG = '''\
from core.gate import Gate

def test_default_deny():
    assert Gate().check("read") is False
    assert Gate().check("unknown") is False

def test_allow():
    g = Gate(); g.allow("read")
    assert g.check("read") is True
'''


def make_project(tmp_path, with_limit_test=False):
    root = tmp_path / "proj"
    (root / "core").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "core" / "__init__.py").write_text("", encoding="utf-8")
    (root / "core" / "gate.py").write_text(GATE, encoding="utf-8")
    tests = STRONG
    if with_limit_test:
        tests += '''
def test_limit():
    assert Gate().limit_ok(10) is True
    assert Gate().limit_ok(11) is False
'''
    else:
        tests += '''
def test_limit_runs_but_checks_nothing():
    Gate().limit_ok(5)
'''
    (root / "tests" / "test_gate.py").write_text(tests, encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
    return root


def tree_hash(root):
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()


# ------------------------------------------------------------ points

def test_points_cover_main_operator_kinds():
    pts = mutation_points(GATE)
    changes = {(p["old"], p["new"]) for p in pts}
    assert ("False", "True") in changes and ("True", "False") in changes
    assert ("<=", "<") in changes and ("10", "11") in changes
    assert any(p["new"] == " None" for p in pts)   # return x -> return None


def test_apply_point_refuses_stale_point():
    p = next(p for p in mutation_points(GATE) if p["old"] == "<=")
    assert "n < 10" in apply_point(GATE, p)
    assert apply_point(GATE.replace("<=", "=="), p) is None


# ------------------------------------------------------------ drill

@pytest.mark.parametrize("coverage_mode", [True, False])
def test_drill_finds_blind_spot_and_never_touches_live_code(tmp_path, monkeypatch, coverage_mode):
    if coverage_mode and not MutationDrill.coverage_available():
        pytest.skip("coverage not installed")
    if not coverage_mode:
        monkeypatch.setattr(MutationDrill, "coverage_available", staticmethod(lambda: False))
    root = make_project(tmp_path)
    before = tree_hash(root)
    drill = MutationDrill(root, tmp_path / "reports", test_timeout=60)
    report = drill.run(modules=["core/gate.py"], count=100, seed=1)
    assert tree_hash(root) == before
    assert report["test_map_mode"] == ("coverage" if coverage_mode else "imports")
    by_change = {(r["line"], r["old"].strip(), r["new"].strip()): r["status"] for r in report["results"]}
    # the default-deny constant is guarded by test_default_deny
    assert by_change[(9, "False", "True")] == "killed"
    # limit_ok is executed, but nothing checks its answer
    assert by_change[(12, "<=", "<")] == "survived"
    assert any(f["rule_id"] == "RULE-TESTS-MISS-MUTATION" and f["line"] == 12 for f in report["findings"])
    assert 0 < report["score"] < 100


def test_rerun_after_tests_improve_closes_the_hole(tmp_path):
    root = make_project(tmp_path)
    reports = tmp_path / "reports"
    drill = MutationDrill(root, reports, test_timeout=60)
    first = drill.run(modules=["core/gate.py"], count=100, seed=1)
    (reports / "mutation-drill-1.json").write_text(__import__("json").dumps(first), encoding="utf-8")
    survivors = drill.last_survivors()
    assert survivors
    # the owner adds a real test for limit_ok
    better = make_project(tmp_path / "v2", with_limit_test=True)
    (root / "tests" / "test_gate.py").write_text(
        (better / "tests" / "test_gate.py").read_text(encoding="utf-8"), encoding="utf-8")
    again = MutationDrill(root, reports, test_timeout=60).run(only=survivors)
    statuses = {(r["line"], r["old"].strip()): r["status"] for r in again["results"]}
    assert statuses[(12, "<=")] == "killed"
    assert len(again["results"]) == len(survivors)


def test_record_writes_suspicions_and_anchors(tmp_path):
    class Memory:
        def __init__(self):
            self.items = []

        def record_evidence(self, **kw):
            eid = f"ev-{len(self.items)}"
            self.items.append({"evidence_id": eid, **kw})
            return eid

        def list_evidence(self, incident_id=None):
            return [i for i in self.items if i["incident_id"] == incident_id]

    class SIS:
        def __init__(self):
            self.anchored = []

        def anchor_evidence(self, item):
            self.anchored.append(item["evidence_id"])

    report = {"version": "x", "started_at": "t", "seed": 1, "score": 50.0, "killed": 1,
              "survived": 1, "status": "COMPLETED",
              "findings": [{"rule_id": "RULE-TESTS-MISS-MUTATION", "id": "abc", "module": "core/g.py",
                            "line": 3, "change": "<= → <", "source_line": "x", "tests_run": 2}]}
    memory, sis = Memory(), SIS()
    out = MutationDrill.record(report, memory, sis)
    assert out["findings_recorded"] == 1
    kinds = [i["evidence_kind"] for i in memory.items]
    assert kinds == ["fact", "suspicion"]
    assert len(sis.anchored) == 2


# ------------------------------------------------------------ shell

def test_shell_command_asks_and_reports(tmp_path, capsys, monkeypatch):
    from symbiont_core import Shell
    calls = {}

    class Sym:
        def run_mutation_drill(self, **kw):
            calls.update(kw)
            return {"status": "COMPLETED", "score": 50.0, "previous_score": 40.0, "killed": 1,
                    "survived": 1, "rerun": False, "test_map_mode": "coverage",
                    "points_uncovered": 3, "points_covered": 7, "results": [],
                    "findings": [{"rule_id": "RULE-TESTS-MISS-MUTATION", "module": "core/economy.py",
                                  "line": 5, "change": "or → and", "source_line": "if a or b:"}],
                    "report_path": "/x.json"}

    shell = Shell(Sym())
    shell._ask_owner = lambda q: "нет"
    shell.execute("immunity mutate 5")
    assert calls == {}
    shell._ask_owner = lambda q: "да"
    shell.execute("immunity mutate 5 core/economy.py")
    assert calls["count"] == 5 and calls["modules"] == ["core/economy.py"]
    out = capsys.readouterr().out
    assert "50.0% (в прошлый раз 40.0%)" in out
    assert "core/economy.py:5" in out
    shell.execute("immunity mutate повтор")
    assert calls["rerun"] is True


def test_shell_rejects_unknown_module(capsys):
    from symbiont_core import Shell
    shell = Shell(object())
    shell._ask_owner = lambda q: "да"
    shell.execute("immunity mutate core/nope.py")
    assert "Нет таких файлов" in capsys.readouterr().out


# ------------------------------------------------------------ pgi inside the project

CONTRACT = '''\
def within_boundary(value, limit):
    return value <= limit
'''


def make_pgi_project(tmp_path):
    root = make_project(tmp_path)
    (root / "pgi" / "contracts").mkdir(parents=True)
    (root / "pgi" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pgi" / "contracts" / "__init__.py").write_text(
        "from pgi.contracts.boundary import within_boundary\n", encoding="utf-8")
    (root / "pgi" / "contracts" / "boundary.py").write_text(CONTRACT, encoding="utf-8")
    (root / "tests" / "pgi_kit").mkdir()
    (root / "tests" / "pgi_kit" / "test_boundary.py").write_text(
        "from pgi.contracts import within_boundary\n\n"
        "def test_inside():\n    assert within_boundary(1, 2)\n", encoding="utf-8")
    return root


def test_pgi_is_a_runtime_package_and_folders_expand(tmp_path):
    from mutation_drill import expand_modules, runtime_modules
    root = make_pgi_project(tmp_path)
    assert "pgi/contracts/boundary.py" in runtime_modules(root)
    assert expand_modules(root, ["pgi"]) == ["pgi/__init__.py", "pgi/contracts/__init__.py",
                                            "pgi/contracts/boundary.py"]
    with pytest.raises(FileNotFoundError):
        expand_modules(root, ["nope"])


@pytest.mark.parametrize("coverage_mode", [True, False])
def test_drill_checks_pgi_tests(tmp_path, monkeypatch, coverage_mode):
    if coverage_mode and not MutationDrill.coverage_available():
        pytest.skip("coverage not installed")
    if not coverage_mode:
        monkeypatch.setattr(MutationDrill, "coverage_available", staticmethod(lambda: False))
    root = make_pgi_project(tmp_path)
    report = MutationDrill(root, tmp_path / "r", test_timeout=60).run(modules=["pgi"], count=50, seed=1)
    statuses = {(r["module"], r["old"].strip()): r["status"] for r in report["results"]}
    # the boundary test checks only one side: value == limit is never tested
    assert statuses[("pgi/contracts/boundary.py", "<=")] == "survived"
    assert statuses[("pgi/contracts/boundary.py", "value <= limit")] == "killed"   # return -> None
