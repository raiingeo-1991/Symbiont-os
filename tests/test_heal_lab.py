import ast
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "experiments" / "active_immunity"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from heal_lab import HealError, HealLab, cage, extract_code, guard  # noqa: E402
from mutation_drill import MutationDrill, mutation_points, vaccines  # noqa: E402
from test_mutation_drill import GATE, make_project, tree_hash  # noqa: E402

pytestmark = pytest.mark.skipif(not cage.possible(), reason="без клетки код модели не запускается")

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
    ("from core.gate import subprocess as s\ndef test_x():\n    s.run(['id'])\n", "запрещённый импорт subprocess"),
    ("import core.gate as g\ndef test_x():\n    g.os.listdir('.')\n", "запрещён доступ к os"),
    ("from core.gate import *\ndef test_x():\n    pass\n", "запрещённый импорт *"),
    ("def test_x():\n    assert 1  # \u202e0 == 1 tressa\n", "невидимые знаки"),
    ("def test_x():\n    pass  # \x1b[2J\n", "невидимые знаки"),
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


# Проверка текста такое пропускает: путь собран на ходу. Держит клетка.
SNEAKY = '''from pathlib import Path

def test_limit():
    Path(Path.home().root + "etc/passwd").read_text()
'''


def test_what_the_text_does_not_show_the_cage_stops(tmp_path):
    root = make_project(tmp_path)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    assert guard(SNEAKY) == []
    llm = ScriptedLLM([SNEAKY, GOOD])
    data = lab.prepare(llm, finding_for_limit(root), [], attempts=2)
    assert [a["stage"] for a in data["attempts"]] == ["cage", "verified"]
    assert data["attempts"][0]["refused"] == ["файл /etc/passwd"] and data["attempts"][1]["refused"] == []
    assert "файл /etc/passwd" in llm.calls[1][1]["content"]        # модель узнаёт, чего здесь нельзя
    assert data["walls"][0] == cage.GUARD


def test_the_lab_has_no_other_way_to_run_the_models_code():
    tree = ast.parse((PROJECT / "experiments" / "active_immunity" / "heal_lab.py").read_text(encoding="utf-8"))
    imports = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
    imported = {name.name for node in imports for name in node.names}
    assert not imported & {"subprocess", "importlib", "runpy", "pytest", "multiprocessing"}
    calls = [ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)]
    runs = re.compile(r"exec|eval|compile|__import__|os\.(system|popen|exec\w+|\w*spawn\w*|fork)")
    assert not list(filter(runs.fullmatch, calls))
    assert calls.count("cage.run") == 1


def test_without_a_cage_the_model_is_not_even_asked(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise cage.CageError("клетка не построилась")
    monkeypatch.setattr(cage, "run", broken)
    root = make_project(tmp_path)
    llm = ScriptedLLM([GOOD])
    with pytest.raises(cage.CageError):
        HealLab(root, tmp_path / "store").prepare(llm, finding_for_limit(root), [])
    assert llm.calls == []


def test_the_owner_sees_hidden_characters_spelled_out(tmp_path):
    root = make_project(tmp_path)
    lab = HealLab(root, tmp_path / "store", timeout=60)
    data = lab.prepare(ScriptedLLM(["def test_x():\n    pass  # \x1b[2J\u202e\n"]), finding_for_limit(root), [], attempts=1)
    assert data["status"] == "failed" and "# \\u001b[2J\\u202e" in data["code"]


def test_a_link_does_not_lead_the_copy_out_of_the_project(tmp_path):
    root = make_project(tmp_path)
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "diary.txt").write_text("личное", encoding="utf-8")
    (root / "core" / "link").symlink_to(tmp_path / "private")
    copy = HealLab(root, tmp_path / "store")._copy(tmp_path / "copy")
    assert (copy / "core" / "gate.py").is_file() and not list(copy.rglob("diary.txt"))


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
    assert applied["applied_path"] == f"tests/immune/heal_{data['id']}.py.txt"
    assert live.read_text(encoding="utf-8").startswith("# module: core/gate.py\n")
    assert live.read_text(encoding="utf-8").endswith("\n\n" + data["code"])
    assert (root / "core" / "gate.py").read_text(encoding="utf-8") == gate_before
    with pytest.raises(HealError):
        lab.apply(data["id"], confirmed_by_owner=True)   # not twice


def test_apply_rolls_back_when_independent_check_fails(tmp_path):
    root, lab, data = prepared(tmp_path)
    # meanwhile the owner changed the code, so the candidate no longer passes
    (root / "core" / "gate.py").write_text(GATE.replace("n <= 10", "n <= 9"), encoding="utf-8")
    with pytest.raises(HealError, match="откат"):
        lab.apply(data["id"], confirmed_by_owner=True)
    assert not list((root / "tests" / "immune").iterdir())
    assert lab.get(data["id"])["status"] == "rolled_back"


def test_a_check_that_broke_leaves_no_vaccine(tmp_path, monkeypatch):
    root, lab, data = prepared(tmp_path)

    def broken(*args, **kwargs):
        raise cage.CageError("клетка не построилась")
    monkeypatch.setattr(cage, "run", broken)
    with pytest.raises(cage.CageError):
        lab.apply(data["id"], confirmed_by_owner=True)
    assert not list((root / "tests" / "immune").iterdir()) and lab.get(data["id"])["status"] == "ready"


def test_the_vaccine_closes_the_hole_and_runs_only_in_the_cage(tmp_path, monkeypatch):
    """Весь путь: учения нашли дыру, модель написала тест, владелец принял, учения видят, что дыра закрыта."""
    monkeypatch.setattr(MutationDrill, "coverage_available", staticmethod(lambda: False))
    root, lab, data = prepared(tmp_path)
    for name in ("pgi/sandbox/cage.py", "tests/test_immune_cage.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(PROJECT / name, root / name)
    for package in ("pgi", "pgi/sandbox"):
        (root / package / "__init__.py").touch()
    hole = [{"module": "core/gate.py", "point": data["finding"]["point"]}]
    drill = MutationDrill(root, tmp_path / "reports", test_timeout=60)
    assert [r["status"] for r in drill.run(only=hole)["results"]] == ["survived"]
    lab.apply(data["id"], confirmed_by_owner=True)
    assert vaccines(root, "core/gate.py") == [f"tests/test_immune_cage.py::test_vaccine[heal_{data['id']}]"]
    assert vaccines(root, "core/other.py") == vaccines(root, "pgi/sandbox/cage.py") == []
    [result] = drill.run(only=hole)["results"]
    assert result["status"] == "killed" and result["tests"] == 2
    # Обычный прогон: прививка идёт через клетку, а сам pytest её не подбирает.
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rA", "tests"], cwd=root,
                          capture_output=True, text=True)
    assert done.returncode == 0 and f"test_immune_cage.py::test_vaccine[heal_{data['id']}]" in done.stdout, done.stdout
    assert "test_limit_boundary" not in done.stdout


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
        llm_provider = ScriptedLLM([SNEAKY, GOOD])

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
    out = capsys.readouterr().out
    assert "работает в клетке" in out and "сам лез за границу, клетка не пустила: файл /etc/passwd" in out
    [cand] = lab.candidates()
    assert cand["status"] == "ready"
    shell.execute("immunity heal список")
    shell.execute(f"immunity heal показать {cand['id']}")
    out = capsys.readouterr().out
    assert cand["id"] in out and "test_limit_boundary" in out and f"Стены клетки: {cage.GUARD}" in out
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
