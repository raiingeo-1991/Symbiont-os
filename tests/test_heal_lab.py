import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "experiments" / "active_immunity"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from heal_lab import HealError, HealLab, extract_code, guard  # noqa: E402
from mutation_drill import mutation_points  # noqa: E402
from test_mutation_drill import GATE, make_project, tree_hash  # noqa: E402

WEAK = '''from core.gate import Gate

def test_limit_small():
    assert Gate().limit_ok(5) is True
'''
GOOD = '''```python
from core.gate import Gate

def test_limit_boundary():
    assert Gate().limit_ok(10) is True
    assert Gate().limit_ok(11) is False
```'''
BROKEN_ON_REAL = '''from core.gate import Gate

def test_wrong():
    assert Gate().limit_ok(10) is False
'''


class ScriptedLLM:
    model = "scripted"

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def chat(self, messages, timeout=60.0, max_tokens=None, temperature=None):
        self.calls.append(messages)
        return self.answers.pop(0) if self.answers else None


def finding_for_limit(root):
    src = (root / "core" / "gate.py").read_text(encoding="utf-8")
    point = next(p for p in mutation_points(src) if p["old"] == "<=")
    return {"module": "core/gate.py", "line": point["line"], "id": "abc123",
            "source_line": "return n <= 10", "point": point}


# ------------------------------------------------------------ guard

@pytest.mark.parametrize("code,problem", [
    ("import os\ndef test_x():\n    os.system('rm -rf /')\n", "запрещённый импорт os"),
    ("import subprocess\ndef test_x():\n    pass\n", "запрещённый импорт subprocess"),
    ("def test_x():\n    eval('1')\n", "eval()"),
    ("def test_x():\n    open('f')\n", "open()"),
    ("from pathlib import Path\ndef test_x():\n    Path('/etc/passwd').read_text()\n", "абсолютный путь"),
    ("def test_x(tmp_path):\n    tmp_path.unlink()\n", ".unlink()"),
    ("def helper():\n    pass\n", "нет ни одной функции"),
    ("def test_x(:\n", "синтаксическая ошибка"),
])
def test_guard_blocks_dangerous_or_useless_code(code, problem):
    assert any(problem in p for p in guard(code))


def test_guard_allows_normal_test():
    assert guard(extract_code(GOOD)) == []


# ------------------------------------------------------------ prepare

def test_model_gets_feedback_and_fixes_itself(tmp_path):
    root = make_project(tmp_path)
    before = tree_hash(root)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    llm = ScriptedLLM([WEAK, GOOD])
    data = lab.prepare(llm, finding_for_limit(root), ["tests/test_gate.py::test_allow"], attempts=3)
    assert data["status"] == "ready"
    assert [a["stage"] for a in data["attempts"]] == ["mutant", "verified"]
    # the second request carries the reason the first one failed
    assert "ИСПОРЧЕННОМ" in llm.calls[1][1]["content"]
    assert "def test_limit_boundary" in data["code"]
    assert tree_hash(root) == before                 # live project untouched while preparing


def test_test_failing_on_real_code_is_refused(tmp_path):
    root = make_project(tmp_path)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    data = lab.prepare(ScriptedLLM([BROKEN_ON_REAL]), finding_for_limit(root), [], attempts=1)
    assert data["status"] == "failed"
    assert data["attempts"][0]["stage"] == "real_code"


def test_dangerous_answer_never_runs(tmp_path):
    root = make_project(tmp_path)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    evil = "import os\ndef test_x():\n    os.system('touch /tmp/should_not_exist_heal')\n"
    data = lab.prepare(ScriptedLLM([evil]), finding_for_limit(root), [], attempts=1)
    assert data["attempts"][0]["stage"] == "guard"
    assert not Path("/tmp/should_not_exist_heal").exists()


def test_no_llm(tmp_path):
    root = make_project(tmp_path)
    with pytest.raises(HealError):
        HealLab(root, tmp_path / "s").prepare(None, finding_for_limit(root), [])


# ------------------------------------------------------------ apply

def prepared(tmp_path):
    root = make_project(tmp_path)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    data = lab.prepare(ScriptedLLM([GOOD]), finding_for_limit(root), [], attempts=1)
    assert data["status"] == "ready"
    return root, lab, data


def test_apply_needs_owner_and_writes_only_a_test(tmp_path):
    root, lab, data = prepared(tmp_path)
    with pytest.raises(HealError):
        lab.apply(data["id"])
    gate_before = (root / "core" / "gate.py").read_text(encoding="utf-8")
    applied = lab.apply(data["id"], confirmed_by_owner=True)
    assert applied["status"] == "applied"
    live = root / applied["applied_path"]
    assert live.is_file() and live.parent.name == "immune"
    assert (root / "core" / "gate.py").read_text(encoding="utf-8") == gate_before
    with pytest.raises(HealError):
        lab.apply(data["id"], confirmed_by_owner=True)   # not twice


def test_apply_rolls_back_when_independent_check_fails(tmp_path):
    root, lab, data = prepared(tmp_path)
    # meanwhile the owner changed the code, so the candidate no longer passes
    (root / "core" / "gate.py").write_text(GATE.replace("n <= 10", "n <= 9"), encoding="utf-8")
    with pytest.raises(HealError, match="откат"):
        lab.apply(data["id"], confirmed_by_owner=True)
    assert not list((root / "tests" / "immune").glob("test_heal_*.py"))
    assert lab.get(data["id"])["status"] == "rolled_back"


def test_tampered_candidate_is_not_applied(tmp_path):
    root, lab, data = prepared(tmp_path)
    path = tmp_path / "store" / "heal" / f"{data['id']}.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["code"] += "\nimport os\n"
    path.write_text(json.dumps(stored), encoding="utf-8")
    with pytest.raises(HealError, match="изменился"):
        lab.apply(data["id"], confirmed_by_owner=True)


def test_reject(tmp_path):
    root, lab, data = prepared(tmp_path)
    assert lab.reject(data["id"])["status"] == "rejected"
    with pytest.raises(HealError):
        lab.apply(data["id"], confirmed_by_owner=True)


def test_bad_candidate_id(tmp_path):
    lab = HealLab(make_project(tmp_path), tmp_path / "s")
    with pytest.raises(HealError):
        lab.get("../../etc")


# ------------------------------------------------------------ shell

def test_shell_flow(tmp_path, capsys):
    from symbiont_core import Shell
    root = make_project(tmp_path)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    finding = finding_for_limit(root)
    applied = []

    class Sym:
        llm_provider = ScriptedLLM([GOOD])

        def _heal_lab(self, log=None):
            return lab

        def heal_open_findings(self):
            return [(finding, [])] if not lab.candidates() else []

        def heal_prepare(self, count=3, attempts=3, log=None):
            return [lab.prepare(self.llm_provider, finding, [], attempts=attempts)]

        def heal_apply(self, cid):
            applied.append(cid)
            return lab.apply(cid, confirmed_by_owner=True)

    shell = Shell(Sym())
    shell._ask_owner = lambda q: "да"
    shell.execute("immunity heal 1")
    [cand] = lab.candidates()
    assert cand["status"] == "ready"
    shell.execute("immunity heal список")
    shell.execute(f"immunity heal показать {cand['id']}")
    out = capsys.readouterr().out
    assert cand["id"] in out and "test_limit_boundary" in out
    shell._ask_owner = lambda q: "нет"
    shell.execute(f"immunity heal применить {cand['id']}")
    assert applied == []
    shell._ask_owner = lambda q: "да"
    shell.execute(f"immunity heal применить {cand['id']}")
    assert applied == [cand["id"]]
    assert "Применён и проверен" in capsys.readouterr().out


def test_open_findings_come_from_last_mutation_report(tmp_path):
    from symbiont_core import Symbiont
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        reports = tmp_path / "sym" / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        point = {"line": 3, "col": 0, "end": 2, "old": "<=", "new": "<"}
        report = {"results": [
            {"id": "x1", "module": "core/economy.py", "line": 3, "status": "survived",
             "source_line": "a <= b", "point": point},
            {"id": "x2", "module": "core/economy.py", "line": 4, "status": "killed",
             "source_line": "c", "point": point}]}
        (reports / "mutation-drill-20261212.json").write_text(json.dumps(report), encoding="utf-8")
        found = sym.heal_open_findings()
        assert [f["id"] for f, _ in found] == ["x1"]
    finally:
        sym.close()
