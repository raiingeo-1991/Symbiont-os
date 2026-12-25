"""Контрольная к уроку 1 школы Сима: «кто старше»."""
import pytest

from core import word_forms
from experiments.school.lesson_who_is_older import Lesson

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

PEOPLE = ["Аня старше Бори", "Боря старше Вити"]
MIXED = ["Марк младше Сони", "Лена старше Сони", "Олег младше Марка"]
BAGS = ["Сумка тяжелее книги", "Чемодан тяжелее сумки"]


def answer(facts, question):
    lesson = Lesson()
    for fact in facts:
        assert lesson.learn(fact), fact
    return lesson.ask(question)


@pytest.mark.parametrize("facts, question, begins", [
    # читать: ответ уже сказан
    (PEOPLE, "кто старше Бори?", "Аня."),
    (PEOPLE, "Боря старше Ани?", "Нет."),
    # обращать
    (PEOPLE, "Боря младше Ани?", "Да."),
    # складывать
    (PEOPLE, "кто старше, Аня или Витя?", "Аня."),
    (PEOPLE, "кто старше Вити?", "Аня, Боря."),
    (PEOPLE, "кто самый младший?", "Витя."),
    (MIXED, "Олег младше Лены?", "Да."),
    (MIXED, "Марк старше Лены?", "Нет."),
    (BAGS, "что тяжелее, книга или чемодан?", "Чемодан."),
    (BAGS, "что самое легкое?", "Книга."),
    (["Аня старше, чем Боря", "Боря старше, чем Витя"], "Витя старше Ани?", "Нет."),
    # не спешить
    (["Аня любит Борю", "Боря любит Витю"], "Аня любит Витю?", "Не знаю"),
    (["Аня старше Бори", "Аня старше Вити"], "кто старше, Боря или Витя?", "Не знаю"),
    (["Аня старше Бори", "Боря выше Вити"], "Аня старше Вити?", "Не знаю"),
    (PEOPLE + ["Витя старше Ани"], "Аня старше Вити?", "Не знаю: факты спорят"),
])
def test_exam(facts, question, begins):
    assert answer(facts, question).startswith(begins)


@pytest.mark.parametrize("phrase", ["Аня не старше Бори", "Возможно, Аня старше Бори", "Аня старше Бори?",
                                    "Если Аня старше Бори, скажи"])
def test_a_phrase_that_says_something_else_is_not_a_fact(phrase):
    assert not Lesson().learn(phrase)


def test_the_answer_shows_the_words_it_came_from():
    assert answer(PEOPLE, "Аня старше Вити?") == "Да. Вывод из: «Аня старше Бори»; «Боря старше Вити»."
