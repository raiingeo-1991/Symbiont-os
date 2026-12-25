import json
from types import SimpleNamespace

import pytest

from pgi.sandbox import cage
from symbiont_core import Shell

pytestmark = pytest.mark.skipif(not cage.possible(), reason="клетка бывает только на Linux и на Android")

PATCH = """--- a/calc.py
+++ b/calc.py
@@ -1,2 +1,2 @@
 def add(a, b):
-    return a - b
+    return a + b
"""


def make_project(root, patch=PATCH, expected=("test_calc::test_add",)):
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n")
    (root / "test_regress.py").write_text("def test_other():\n    assert True\n")
    (root / "test_sec.py").write_text("def test_secure():\n    assert True\n")
    (root / "fix.patch").write_text(patch)
    proposal = {
        "proposal_id": "p1", "title": "fix add", "description": "add subtracted",
        "law_review_ref": "LAW-art-17", "rollback_ref": "keep original calc.py",
        "target_components": ["calc"], "change_summary": ["use +"], "tests_planned": ["test_calc"],
        "evidence_refs": ["test_calc::test_add fails"], "impact_assessed": True,
        "law_compatibility_reviewed": True, "independent_verification_planned": True,
        "rollback_tested_or_test_planned": True, "patch_file": "fix.patch",
        "allowed_files": ["calc.py"], "targeted_tests": ["test_calc.py"],
        "regression_tests": ["test_regress.py"], "security_tests": ["test_sec.py"],
        "support_files": [], "hypothesis": {"expected_failing_tests": list(expected)},
    }
    (root / "proposal.json").write_text(json.dumps(proposal))


def shell(root):
    # Shell спрашивает владельца от имени Сима (self.sym.profile.name()),
    # поэтому заглушке нужен профиль с именем.
    sh = Shell(SimpleNamespace(profile=SimpleNamespace(name=lambda: "Сим")))
    sh.pgi_project_root = root
    return sh


def test_validate_good_fix_is_ready_and_live_file_untouched(tmp_path, monkeypatch, capsys):
    make_project(tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt="": "да")
    original = (tmp_path / "calc.py").read_text()
    shell(tmp_path).execute("pgi validate proposal.json")
    out = capsys.readouterr().out
    assert "Итог: готово к твоему решению" in out and "Стены клетки: сторож" in out, out
    assert "НЕТ" not in out and "неизвестно" not in out, out
    assert (tmp_path / "calc.py").read_text() == original


def test_validate_wrong_hypothesis_is_not_ready(tmp_path, monkeypatch, capsys):
    make_project(tmp_path, expected=("test_calc::something_else",))
    monkeypatch.setattr("builtins.input", lambda prompt="": "да")
    shell(tmp_path).execute("pgi validate proposal.json")
    out = capsys.readouterr().out
    assert "Упали те тесты, которых ждали: НЕТ" in out
    assert "упали нежданно: test_calc::test_add" in out and "не упали: test_calc::something_else" in out
    assert "Итог: не готово" in out


def test_validate_requires_consent(tmp_path, monkeypatch, capsys):
    make_project(tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt="": "нет")
    shell(tmp_path).execute("pgi validate proposal.json")
    assert "Отменено." in capsys.readouterr().out


def test_validate_rejects_files_outside_project(tmp_path, capsys):
    make_project(tmp_path)
    shell(tmp_path).execute("pgi validate ../outside.json")
    assert "внутри проекта" in capsys.readouterr().out
