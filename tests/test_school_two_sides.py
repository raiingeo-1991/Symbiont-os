"""Контрольная к уроку 4 школы Сима: посмотри с другой стороны."""
import pytest

from core import word_forms
from experiments.school.lesson_two_sides import TwoSides
from experiments.school.lesson_who_is_older import Lesson

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

CHAIN = ("Лев сильнее волка, волк сильнее лисы → лев сильнее лисы? да",
         "Тигр сильнее рыси, рысь сильнее зайца → тигр сильнее зайца? да",
         "Медведь сильнее собаки, собака сильнее кошки → медведь сильнее кошки? да", "не бывает")
OPPOSITE = ("Лев сильнее волка → волк слабее льва? да",
            "Заяц слабее рыси → рысь сильнее зайца? да",
            "Кошка слабее собаки → собака сильнее кошки? да", "не бывает")
ONE_WAY = ("Лев сильнее волка → волк сильнее льва? нет",
           "Тигр сильнее рыси → рысь сильнее тигра? нет",
           "Собака сильнее кошки → кошка сильнее собаки? нет", "не бывает")
LOVE = ("Аня любит Борю → Боря любит Аню? нет",
        "Марк любит Лену → Лена любит Марка? нет",
        "Соня любит Диму → Дима любит Соню? нет")
FACTS = ("Слон сильнее быка", "Коза слабее быка")


def taught(*lines):
    pupil, last = TwoSides(), ""
    for line in lines:
        last = pupil.hear(line)
    return pupil, last


def test_it_begins_knowing_nothing_about_words():
    pupil, _ = taught(*FACTS)
    assert not (pupil.opposite or pupil.chains or pupil.one_way or pupil.mutual)
    assert pupil.hear("кто сильнее, слон или коза?").startswith("Не знаю")


@pytest.mark.parametrize("order", [CHAIN + OPPOSITE + ONE_WAY, OPPOSITE + CHAIN + ONE_WAY, ONE_WAY + CHAIN + OPPOSITE,
                                   ONE_WAY + OPPOSITE + CHAIN])
def test_three_lessons_in_any_order_make_one_understanding(order):
    pupil, _ = taught(*order, *FACTS)
    for question, begins in (("кто сильнее, коза или слон?", "Слон."), ("кто слабее, коза или слон?", "Коза."),
                             ("коза слабее слона?", "Да."), ("слон слабее козы?", "Нет."),
                             ("коза сильнее слона?", "Нет."), ("кто сильнее козы?", "Слон, Бык.")):
        assert pupil.hear(question).startswith(begins), question


def test_opposites_need_examples_from_both_sides():
    _, last = taught("Лев сильнее волка → волк слабее льва? да", "Рысь сильнее зайца → заяц слабее рыси? да",
                     "Собака сильнее кошки → кошка слабее собаки? да")
    assert "обратно я ещё не видел" in last


def test_three_unhappy_loves_are_not_a_law():
    pupil, last = taught(*LOVE)
    assert "Бывает ли, что Соня любит Диму и при этом Дима любит Соню?" in last
    pupil.hear("бывает")
    assert "любит" not in pupil.one_way
    assert "помню, почему" in pupil.hear("Олег любит Риту → Рита любит Олега? нет")


def test_it_finds_happy_love_in_its_own_memory():
    pupil, last = taught("Иван любит Ольгу", "Ольга любит Ивана", *LOVE)
    assert "Нашёл сам" in last and pupil.idea is None


def test_a_slip_does_not_kill_an_understanding():
    pupil, last = taught(*OPPOSITE, "Бык сильнее козы → коза слабее быка? нет")
    assert "точно верный" in last and not pupil.opposite
    assert "Кажется" in pupil.hear("нет")
    pupil.hear("не бывает")
    assert pupil.opposite


def test_mutual_goes_both_ways():
    pupil, _ = taught("Аня обнимает Борю → Боря обнимает Аню? да", "Марк обнимает Лену → Лена обнимает Марка? да",
                      "Соня обнимает Диму → Дима обнимает Соню? да", "не бывает", "Олег обнимает Риту")
    assert pupil.hear("Рита обнимает Олега?").startswith("Да.")


@pytest.mark.parametrize("phrase", ["Аня старше Бори", "Бори старше Аня", "Аня на два года старше Бори",
                                    "Аня намного старше Бори", "Аня старше, чем Боря", "Аня и Лена старше Бори"])
def test_the_same_thought_in_other_words(phrase):
    lesson = Lesson()
    assert lesson.learn(phrase)
    assert lesson.ask("кто старше, Боря или Аня?").startswith("Аня.")


def swap(lines):
    """Те же уроки, но владелец всё показывал с другого слова: «слабее» вместо «сильнее»."""
    return tuple(line.replace("сильнее", "#").replace("слабее", "сильнее").replace("#", "слабее") for line in lines)


@pytest.mark.parametrize("order", [CHAIN + OPPOSITE + ONE_WAY, OPPOSITE + CHAIN + ONE_WAY, OPPOSITE + ONE_WAY + CHAIN,
                                   ONE_WAY + CHAIN + OPPOSITE, ONE_WAY + OPPOSITE + CHAIN, CHAIN + ONE_WAY + OPPOSITE])
def test_it_does_not_matter_which_of_the_two_words_was_taught(order):
    pupil, _ = taught(*swap(order), "Коза слабее быка", "Слон сильнее быка")
    assert pupil.hear("коза слабее слона?").startswith("Да.")
    assert pupil.hear("слон слабее козы?").startswith("Нет.")
    assert pupil.hear("кто сильнее козы?").startswith("Бык, Слон.")


def test_whom_and_cases_in_questions():
    lesson = Lesson()
    for phrase in ("Аня любит Борю", "Петра старше Дима", "Пётр старше Ольги"):
        assert lesson.learn(phrase)
    assert lesson.ask("кого любит Аня?").startswith("Боря.")
    assert lesson.ask("Борю любит Аня?").startswith("Да.")
    assert lesson.ask("кто старше Ольги?").startswith("Дима, Пётр.")


def test_a_name_first_heard_in_another_case():
    lesson = Lesson()
    assert lesson.learn("Боря старше Ани") and lesson.learn("Марк старше Бори")
    assert lesson.ask("Аня младше Марка?").startswith("Да.")
    lesson = Lesson()
    assert lesson.learn("Ани старше Дима") and lesson.ask("кто старше, Аня или Дима?").startswith("Дима.")
