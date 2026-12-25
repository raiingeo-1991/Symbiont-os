"""Прививки: тесты, которые написала модель и принял владелец (immunity heal). Они выполняются только в клетке."""
from pathlib import Path

import pytest

from pgi.sandbox import cage

ROOT = Path(__file__).resolve().parents[1]
VACCINES = sorted((ROOT / "tests" / "immune").glob("heal_*.py.txt"))


@pytest.mark.parametrize("vaccine", VACCINES or [None], ids=lambda path: path.name.split(".")[0] if path else "пока нет")
def test_vaccine(vaccine):
    if vaccine is None:
        return
    try:
        verdict = cage.run(ROOT, vaccine.read_text(encoding="utf-8"))
    except cage.CageError as exc:
        pytest.skip(str(exc))
    assert not verdict.refused, verdict.refused
    assert verdict.passed, verdict.output[-3000:]


def test_the_model_code_is_never_a_plain_test():
    """Файл .py из tests/immune pytest запустил бы сам, с правами владельца."""
    assert not list((ROOT / "tests" / "immune").glob("**/*.py"))
