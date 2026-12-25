"""Контрольная к уроку 2 школы Сима: понять правило из примеров."""
import pytest

from core import word_forms
from experiments.school.lesson_from_examples import Pupil

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

FIRST = "Хлеб дороже соли, соль дороже воды → хлеб дороже воды? да"
SECOND = "Мясо дороже сыра, сыр дороже хлеба → мясо дороже хлеба? да"
THIRD = "Сахар дороже муки, мука дороже крупы → сахар дороже крупы? да"
RULE = (FIRST, SECOND, THIRD)
AGAINST = "Мёд дороже чая, чай дороже кофе → мёд дороже кофе? нет"
LOVE = "Аня любит Борю, Боря любит Витю → Аня любит Витю? нет"


def taught(*lines):
    pupil = Pupil()
    for line in lines:
        pupil.hear(line)
    return pupil


def about_gold(pupil):
    pupil.hear("Золото дороже серебра")
    pupil.hear("Серебро дороже меди")
    return pupil.hear("что дороже, золото или медь?")


def test_without_examples_it_does_not_know():
    assert about_gold(taught()).startswith("Не знаю")


def test_one_example_and_the_same_example_twice_are_not_enough():
    assert about_gold(taught(FIRST, FIRST, FIRST)).startswith("Не знаю")


def test_three_examples_make_a_guess_and_the_owner_makes_it_knowledge():
    assert about_gold(taught(*RULE)).startswith("Предположение")
    assert about_gold(taught(*RULE, "да")).startswith("Золото. Вывод из")
    assert about_gold(taught(*RULE, "нет")).startswith("Не знаю")


def test_one_example_against_stops_even_a_confirmed_rule():
    pupil = taught(*RULE, "да")
    assert "точно верный" in pupil.hear(AGAINST)
    assert about_gold(pupil).startswith("Не знаю")
    pupil = taught(*RULE, "да", AGAINST, "да")              # пример верный: правила больше нет
    assert about_gold(pupil).startswith("Не знаю")


def test_a_slip_of_the_owner_does_not_kill_a_true_rule():
    pupil = taught(*RULE, "да", AGAINST, "нет", "да")       # в примере ошибка; да, складывается
    assert about_gold(pupil).startswith("Золото. Вывод из")


def test_love_does_not_make_a_chain():
    pupil = taught(*RULE, "да", LOVE, "Иван любит Ольгу", "Ольга любит Марка")
    assert pupil.hear("Иван любит Марка?").startswith("Не знаю")


def test_a_word_nobody_put_into_the_code_is_learned():
    pupil = taught("Лев сильнее волка, волк сильнее лисы → лев сильнее лисы? да",
                   "Тигр сильнее рыси, рысь сильнее зайца → тигр сильнее зайца? да",
                   "Медведь сильнее собаки, собака сильнее кошки → медведь сильнее кошки? да", "да",
                   "Слон сильнее быка", "Бык сильнее козы")
    assert pupil.hear("кто сильнее, коза или слон?").startswith("Слон.")


def test_examples_are_exercises_and_not_facts():
    assert taught(*RULE, "да").facts == []


def test_an_example_without_a_chain_teaches_nothing():
    pupil = Pupil()
    assert "не про цепочку" in pupil.hear("Хлеб дороже соли, мясо дороже сыра → хлеб дороже сыра? да")
    assert pupil.examples == {}
