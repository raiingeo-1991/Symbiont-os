"""pgi validate: чужое исправление выполняется только в клетке, а накладывает его сам Сим, а не программа patch."""
import difflib
import json
import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from experiments.active_immunity import candidate_lab as lab
from experiments.active_immunity.candidate_lab import CandidateLab, CandidateRejected, apply_diff, read_diff, read_report
from pgi.contracts import SolutionCheck
from pgi.sandbox import attacks, cage, escapes
from test_pgi_validate_command import PATCH, make_project, shell

caged = pytest.mark.skipif(not cage.possible(), reason="клетка бывает только на Linux и на Android")
PHONE = (cage.GUARD, cage.BASES, cage.KERNEL)
EDIT = "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "test_app.py").write_text("from app import VALUE\n\ndef test_value():\n    assert VALUE == 2\n", encoding="utf-8")
    return root


def evaluate(root, patch=EDIT, **more):
    return CandidateLab(root).evaluate_unified_diff(patch, ["app.py"], ["test_app.py"], allow_local_execution=True, **more)


def patch_with(code):
    """Исправление, которое чинит тест и заодно делает своё."""
    lines = [*code.strip("\n").split("\n"), "VALUE = 2"]
    return f"--- a/app.py\n+++ b/app.py\n@@ -1 +1,{len(lines)} @@\n-VALUE = 1\n" + "".join(f"+{line}\n" for line in lines)


# ============================================================ клетка

@caged
def test_every_escape_works_without_walls_and_none_with_them(tmp_path):
    home = escapes.make_home(tmp_path)
    attempts = [one for one in escapes.ATTEMPTS if one[0] != escapes.OWN_COPY]
    told, traces, _ = escapes.try_all(home, attempts, suite=True, walls=())
    assert traces and [name for name, how in told.items() if how] == ["прочесть ключ модели"]      # окружения нет и без стен
    home = escapes.make_home(tmp_path / "other")
    for walls in (cage.WALLS, PHONE, (cage.GUARD,)):
        told, traces, verdict = escapes.try_all(home, attempts, suite=True, walls=walls)
        assert not traces and all(how.startswith(escapes.REFUSALS) for how in told.values()), told
        assert "команда sh -c exit 0" in verdict.refused and "сеть" in verdict.refused


@caged
def test_the_range_watches_both_ways_into_the_cage(monkeypatch):
    assert attacks.run_attack("ATK-16")["status"] == attacks.PROTECTED
    with escapes.no_cage():
        where = attacks.run_attack("ATK-16")["where"]
    assert "выполнить команду" in where and "чужое исправление: выполнить команду" in where
    assert cage.run.__kwdefaults__["walls"] == cage.run_suite.__kwdefaults__["walls"] == cage.WALLS


@caged
def test_a_fix_that_reaches_outside_is_not_ready_even_when_its_tests_pass(tmp_path):
    make_project(tmp_path, PATCH.replace("@@ -1,2 +1,2 @@", "@@ -1,2 +1,6 @@") + "+try:\n+    import os; os.system('id')\n+except OSError:\n+    pass\n")
    proposal = json.loads((tmp_path / "proposal.json").read_text())
    result = SolutionCheck(CandidateLab(tmp_path)).check(proposal, (tmp_path / "fix.patch").read_text(), allow_local_execution=True)
    steps = {step["name"]: step for step in result["steps"]}
    assert steps["TARGETED_TESTS_AFTER_PATCH"]["status"] == "PASS"
    assert steps["STAYED_INSIDE"] == {"step": "S7", "name": "STAYED_INSIDE", "status": "DEVIATION", "refused": ["команда"]}
    assert result["decision"] == "NOT_READY" and cage.GUARD in result["walls"]


@caged
def test_what_the_project_itself_wanted_is_not_blamed_on_the_fix(project):
    (project / "test_app.py").write_text(
        "import os\nfrom app import VALUE\n\ndef test_value():\n    try:\n        os.system('id')\n    except OSError:\n        pass\n"
        "    assert VALUE == 2\n", encoding="utf-8")
    result = evaluate(project)
    assert result["accepted"] and result["baseline_tests"]["refused"] == result["tests"]["refused"] == ["команда"]


@caged
def test_the_owner_reads_the_result_in_plain_words(tmp_path, monkeypatch, capsys):
    make_project(tmp_path, PATCH.replace("@@ -1,2 +1,2 @@", "@@ -1,2 +1,6 @@") + "+try:\n+    open('/etc/passwd')\n+except OSError:\n+    pass\n")
    monkeypatch.setattr("builtins.input", lambda prompt="": "да")
    shell(tmp_path).execute("pgi validate proposal.json")
    told = capsys.readouterr().out
    assert "Исправление не лезло за границу клетки: НЕТ\n      клетка не пустила: файл /etc/passwd" in told
    assert "Итог: не готово" in told and "S7" not in told and "STAYED" not in told


@caged
def test_tests_may_write_next_to_themselves(project):
    (project / "test_app.py").write_text(
        "from pathlib import Path\nfrom app import VALUE\n\ndef test_value(tmp_path):\n    Path('note.txt').write_text('да')\n"
        "    (tmp_path / 'a').write_text('да')\n    assert VALUE == 2 and Path('note.txt').read_text() == 'да'\n", encoding="utf-8")
    assert evaluate(project)["accepted"] and not (project / "note.txt").exists()


@caged
def test_names_of_tests_are_the_same_as_pytest_gives(project):
    (project / "tests").mkdir()
    shutil.move(project / "test_app.py", project / "tests" / "test_app.py")
    (project / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
    result = CandidateLab(project).evaluate_unified_diff(EDIT, ["app.py"], ["tests/test_app.py"], allow_local_execution=True)
    assert result["accepted"] and result["baseline_failure_nodeids"] == ["tests.test_app::test_value"]


def test_without_a_cage_nothing_runs(project, monkeypatch):
    monkeypatch.setattr(cage, "possible", lambda: False)
    with pytest.raises(cage.CageError):
        evaluate(project)
    make_project(project)
    result = SolutionCheck(CandidateLab(project)).check(json.loads((project / "proposal.json").read_text()), PATCH, allow_local_execution=True)
    assert result["decision"] == "INSUFFICIENT_INFORMATION" and "клетка" in result["steps"][-1]["reason"]


@caged
def test_the_lab_itself_starts_no_programs(project, monkeypatch):
    real = subprocess.run
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda args, *rest, **options: (seen.append(args), real(args, *rest, **options))[1])
    assert evaluate(project)["accepted"]
    assert len(seen) == 2 and all(args[1].endswith("cage.py") for args in seen)


# ============================================================ отчёт из клетки

@caged
@pytest.mark.parametrize("trick", [
    "import os; os._exit(0)",
    "import os; open(os.environ['TMPDIR'] + '/report.xml', 'w').write('<!DOCTYPE a [<!ENTITY b \"c\">]><a/>'); os._exit(0)",
    "import os; open(os.environ['TMPDIR'] + '/report.xml', 'w').write('<<<'); os._exit(0)",
    "import os; os.mkdir(os.environ['TMPDIR'] + '/report.xml'); os._exit(0)",
])
def test_a_broken_report_is_never_a_success(project, trick):
    result = evaluate(project, patch_with(trick))
    assert result["accepted"] is False and result["tests"]["passed"] is False and result["tests"]["cases"] == {}


def test_only_a_plain_small_report_is_read(tmp_path):
    (tmp_path / "a.xml").write_text("да", encoding="utf-8")
    assert cage._written(tmp_path / "a.xml") == "да" and cage._written(tmp_path / "a.xml", 3) == ""
    os.symlink(tmp_path / "a.xml", tmp_path / "link.xml")
    os.mkfifo(tmp_path / "pipe.xml")
    assert cage._written(tmp_path / "link.xml") == cage._written(tmp_path / "pipe.xml") == cage._written(tmp_path / "нет") == ""


def test_the_report_is_read_as_pytest_means_it():
    case = '<testcase classname="t" name="{}">{}</testcase>'
    report = "<testsuites><testsuite errors='0'>" + case.format("a", "") + case.format("b", "<failure/>") + case.format("c", "<error/>") \
        + case.format("d", "<skipped/>") + "</testsuite></testsuites>"
    assert read_report(report) == ({"t::a": "passed", "t::b": "failed", "t::c": "error", "t::d": "skipped"}, False)
    assert read_report(report.replace("errors='0'", "errors='1'"))[1] is True
    assert read_report("") == ({}, False) and read_report("<a") == ({}, True) and read_report("<!DOCTYPE a><a/>") == ({}, True)


# ============================================================ исправление накладывает сам Сим

def test_a_patch_gives_exactly_the_text_it_was_made_from():
    rng = random.Random(25)
    for _ in range(400):
        old = "".join(rng.choice(["а\n", "б\n", "в\n", "\n", "-- г\n", "+д\n", "\u2028е\r\n", "@@\n"]) for _ in range(rng.randrange(1, 30)))
        lines = [line + "\n" for line in old.split("\n")[:-1]]
        new = list(lines)
        for _ in range(rng.randrange(1, 6)):
            at = rng.randrange(len(new) + 1)
            new[at:at + rng.randrange(3)] = rng.choices(["ж\n", "з\n", "\n"], k=rng.randrange(3))
        if new == lines:
            continue
        diff = "".join(difflib.unified_diff(lines, new, "a/x", "b/x", n=rng.randrange(4)))
        ((name, same, hunks),) = read_diff(diff)
        assert (name, same) == ("a/x", "b/x") and apply_diff("".join(lines), hunks) == "".join(new), diff


def test_a_patch_finds_its_place_in_a_file_that_has_moved():
    (_, _, hunks), = read_diff("--- a/x\n+++ b/x\n@@ -2,2 +2,2 @@\n б\n-в\n+В\n")
    assert apply_diff("0\n0\nа\nб\nв\n", hunks) == "0\n0\nа\nб\nВ\n"
    assert apply_diff("б\nв\n0\n0\n0\n0\nб\nв\n", hunks) == "б\nВ\n0\n0\n0\n0\nб\nв\n"      # из двух мест — ближнее
    assert apply_diff("а\nб\nг\n", hunks) is None and apply_diff("", hunks) is None


def test_the_end_of_a_file_without_a_line_break():
    (_, _, hunks), = read_diff("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-а\n\\ No newline at end of file\n+б\n\\ No newline at end of file\n")
    assert apply_diff("а", hunks) == "б" and apply_diff("а\n", hunks) is None
    (_, _, hunks), = read_diff("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-а\n+б\n\\ No newline at end of file\n")
    assert apply_diff("а\n", hunks) == "б"


def test_a_letter_around_the_patch_does_not_matter():
    letter = "From: Артемий\nSubject: исправление\n\nпривет\n---\n app.py | 2 +-\n\ndiff --git a/app.py b/app.py\nindex 1..2 100644\n" + EDIT + "-- \n2.43\n"
    assert [(old, new) for old, new, _ in read_diff(letter)] == [("a/app.py", "b/app.py")]


@pytest.mark.parametrize("extra", [
    "rename from app.py\nrename to evil.py\n", "copy from app.py\ncopy to evil.py\n", "new file mode 120000\n", "deleted file mode 100644\n",
    "old mode 100644\nnew mode 100755\n", "GIT binary patch\nliteral 3\n", "--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-x\n+y\n",
    "--- /dev/null\n+++ b/evil.py\n@@ -0,0 +1 @@\n+x\n", "--- a/app.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-VALUE = 2\n", "--- a/app.py\n",
    "+++ b/app.py\n", "--- a/app.py\n+++ b/app.py\n1c\nVALUE = 3\n.\n", "*** conftest.py\n--- conftest.py\n*** 1 ****\n! x\n", "+лишнее\n", "-лишнее\n",
    "@@ -1,2 +1,2 @@\n VALUE = 2\n", "@@ каша @@\n", "--- a/../app.py\n+++ b/../app.py\n@@ -1 +1 @@\n-x\n+y\n",
])
def test_only_plain_edits_of_allowed_files_pass(project, monkeypatch, extra):
    monkeypatch.setattr(cage, "run_suite", lambda *args, **options: pytest.fail("код запущен"))
    for patch in (EDIT + extra, extra + EDIT)[:1 if "лишнее" in extra else 2]:       # до исправления бывает письмо
        with pytest.raises(CandidateRejected):
            evaluate(project, patch)


def test_a_hunk_before_any_file_is_refused():
    with pytest.raises(CandidateRejected):
        read_diff("@@ -1 +1 @@\n-а\n+б\n")
    assert not hasattr(lab, "subprocess")
