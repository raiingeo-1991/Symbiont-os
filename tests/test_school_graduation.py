"""Контрольная к урокам 7 и 8 школы Сима: стресс-тест и выпускной."""
import pytest

from core import word_forms
from experiments.school import stress
from experiments.school.graduation import CAST, OTHERS, Graduate, another_cast, exam
from tests.test_school_two_sides import CHAIN, ONE_WAY, OPPOSITE

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


def test_the_whole_story(tmp_path):
    marks = exam(CAST | {"class": OTHERS[:9]}, tmp_path)
    assert len(marks) == 20 and all(good for _, good, _ in marks), [mark for mark in marks if not mark[1]]


@pytest.mark.parametrize("seed", range(12))
def test_the_story_with_other_people(tmp_path, seed):
    assert all(good for _, good, _ in exam(another_cast(seed), tmp_path))


def test_the_exam_can_be_failed(tmp_path, monkeypatch):
    """Экзамен чего-то стоит, только если ученик без навыка его не сдаёт."""
    monkeypatch.setattr(Graduate, "seek", lambda self, relation: None)
    failed = [skill for skill, good, _ in exam(CAST | {"class": OTHERS[:9]}, tmp_path) if not good]
    assert "Сам находит, почему совпадение не правило" in failed


def test_two_conditions_and_nobody(tmp_path):
    pupil = Graduate(tmp_path / "book.txt")
    for line in (*CHAIN, *OPPOSITE, *ONE_WAY, "Слон сильнее быка", "Бык сильнее козы"):
        pupil.hear(line)
    assert pupil.hear("кто сильнее козы и слабее слона?").startswith("Бык.")
    assert pupil.hear("кто сильнее слона и слабее козы?").startswith("Никто")
    assert pupil.hear("неправда, Лев сильнее волка") == "Такого ты мне не говорил."


@pytest.mark.parametrize("part", [stress.worlds, stress.garbage, stress.quarrels, stress.crowd, stress.notebook,
                                  stress.month])
def test_stress(tmp_path, part, capsys):
    report = stress.Report()
    part(tmp_path, report, 1)
    assert report.bad == 0, capsys.readouterr().out
