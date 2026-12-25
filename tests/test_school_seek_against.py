"""Контрольная к уроку 3 школы Сима: сам ищи, где ты неправ."""
import pytest

from core import word_forms
from experiments.school.lesson_seek_against import Doubter

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

KNOWS = ("Аня знает Борю, Боря знает Витю → Аня знает Витю? да",
         "Марк знает Лену, Лена знает Олега → Марк знает Олега? да",
         "Соня знает Нину, Нина знает Риту → Соня знает Риту? да")
DEARER = ("Хлеб дороже соли, соль дороже воды → хлеб дороже воды? да",
          "Мясо дороже сыра, сыр дороже хлеба → мясо дороже хлеба? да",
          "Сахар дороже муки, мука дороже крупы → сахар дороже крупы? да")
FRIENDS = ("Иван знает Ольгу", "Ольга знает Петра")
GOLD = ("Золото дороже серебра", "Серебро дороже меди")


def taught(*lines):
    pupil = Doubter()
    for line in lines:
        last = pupil.hear(line)
    return pupil, last


def test_it_finds_the_counterexample_in_what_it_heard():
    pupil, last = taught(*FRIENDS, "Иван не знает Петра", *KNOWS)
    assert "Нашёл сам" in last and "Иван не знает Петра" in last
    assert pupil.waiting is None and "знает" not in pupil.chains


def test_it_asks_about_a_case_and_not_whether_it_is_right():
    _, last = taught(*KNOWS)
    assert "Бывает ли, что Соня знает Нину, Нина знает Риту, а Соня не знает Риту?" in last
    _, last = taught(*DEARER)
    assert "сахар дороже муки, мука дороже крупы, а сахар не дороже крупы?" in last


@pytest.mark.parametrize("answer, begins", [("бывает", "Не знаю"), ("да", "Не знаю"),
                                            ("не бывает", "Да."), ("нет", "Да.")])
def test_the_owner_decides(answer, begins):
    pupil, _ = taught(*KNOWS, answer, *FRIENDS)
    assert pupil.hear("Иван знает Петра?").startswith(begins)


def test_a_refuted_rule_does_not_come_back_by_coincidence():
    pupil, last = taught(*KNOWS, "бывает", "Дима знает Катю, Катя знает Тому → Дима знает Тому? да")
    assert "Помню почему" in last and "знает" not in pupil.chains


def test_a_new_fact_breaks_even_a_confirmed_rule():
    pupil, last = taught(*KNOWS, "не бывает", *FRIENDS, "Иван не знает Петра")
    assert "Нашёл сам" in last and "знает" not in pupil.confirmed


def test_a_true_rule_is_learned_and_used():
    pupil, _ = taught(*DEARER, "не бывает", *GOLD)
    assert pupil.hear("что дороже, медь или золото?").startswith("Золото. Вывод из")


def test_a_denial_is_not_heard_as_the_opposite_fact():
    pupil, _ = taught("Иван не знает Петра")
    assert pupil.facts == [] and pupil.hear("Иван знает Петра?") == "Нет. Ты говорил: «Иван не знает Петра»."


def test_a_fact_and_its_denial_are_a_quarrel():
    pupil, _ = taught("Иван знает Петра", "Иван не знает Петра")
    assert "спорят" in pupil.hear("Иван знает Петра?")
