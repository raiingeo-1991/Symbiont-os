"""Счёт и время без модели: считает код, рядом видно, из чьих слов вышло число."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from core import reckon, word_forms
from pgi.sandbox import life

NOW = datetime(2026, 12, 24, 22, 57, tzinfo=timezone(timedelta(hours=1)))
needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


def ask(question):
    return reckon.answer(question, NOW, lambda words, place=False: [], lambda since, until: [])


@pytest.mark.parametrize("question, answer", [
    ("который час?", "Сейчас 22:57."),
    ("сколько времени", "Сейчас 22:57."),
    ("какой сегодня день?", "Сегодня четверг, 24 декабря 2026 года."),
    ("какой завтра день недели?", "Завтра пятница, 25 декабря 2026 года."),
    ("какой день был вчера?", "Вчера была среда, 23 декабря 2026 года."),
    ("сколько дней до нового года?", "До 1 января 8 дней."),
    ("сколько дней до 5 марта?", "До 5 марта 71 день."),
    ("сколько дней до субботы?", "До 26 декабря 2 дня."),
    ("сколько дней прошло с 1 декабря?", "С 1 декабря 2026 года прошло 23 дня."),
    ("сколько будет 15 процентов от 340?", "51."),
    ("сколько будет 250 минус 20%?", "200."),
    ("сколько будет 5 плюс 7 умножить на 2", "19."),
    ("посчитай 3,5 * 120", "420."),
    ("раздели 840 на 7", "120."),
    ("сколько будет 100 000 : 3", "33 333,33."),
    ("сколько будет 10 делить на 0", "На ноль делить нельзя.")])
def test_clock_calendar_and_arithmetic(question, answer):
    assert ask(question) == answer


@pytest.mark.parametrize("number, forms", list(enumerate([
    "понедельник понедельника понедельнику понедельником понедельнике", "вторник вторника вторнику вторником вторнике",
    "среда среды среду средой среде", "четверг четверга четвергу четвергом четверге", "пятница пятницы пятницу пятницей пятнице",
    "суббота субботы субботу субботой субботе", "воскресенье воскресенья воскресенью воскресеньем воскресение воскресения"])))
def test_weekdays_are_known_without_the_dictionary(number, forms):
    assert [reckon._weekday(word) for word in forms.split()] == [number] * len(forms.split())
    assert not [word for word in ("среднем", "средний", "средство", "вторник-то", "пятничный", "дня", "") if reckon._weekday(word) is not None]


@pytest.mark.parametrize("said", [
    "Купил хлеб", "Давление 140 на 90", "Смена с 7 до 15", "Масло 5 30", "Позвони 512 336 780", "Встреча 5 марта", "Который раз уже ломается",
    "сколько стоит масло?", "сколько мне лет?", "какой день у нас выходной?", "что я говорил про огород?", "когда приедет Марек?",
    "__import__('os')", "сколько будет 9 ** 9 ** 9 ** 9"])
def test_silent_when_not_asked_to_count(said):
    assert ask(said) is None


TOLD = ((19, "Соня родилась 14 июня 2019 года"), (18, "Поменял масло в машине, 120 злотых"), (14, "Купил для машины дворники за 60 злотых"),
        (12, "Был у врача"), (9, "У Марека день рождения 5 января"), (8, "Заправил машину на 200 злотых"), (7, "Был у врача, давление в норме"),
        (5, "Поменял масло в косилке"), (1, "Чинил забор"), (1, "Отдал Мареку 300 злотых в долг"), (1, "Марек вернул 100 злотых"))


@pytest.fixture
def sym(tmp_path):
    now = NOW.timestamp()
    with life.FastClock(now - 30 * 86400) as clock:
        made = life._open(tmp_path / "sim", False)
        for number, (ago, line) in enumerate(TOLD):
            clock.move_to(now - ago * 86400 + number * 60)
            made.converse(line)
        clock.move_to(now)
        yield made
        made.close()


@needs_words
@pytest.mark.parametrize("question, first, more", [
    ("когда я последний раз менял масло?", "Последний раз 19.12, 5 дней назад: «Поменял масло в косилке». До этого 06.12", ""),
    ("сколько раз я был у врача?", "2 раза, с твоих слов: 12.12, 17.12. Последний: «Был у врача, давление в норме».", ""),
    ("сколько я потратил на машину?", "380 злотых, если сложить то, что ты называл:", "120 — «Поменял масло в машине, 120 злотых» (06.12)"),
    ("сколько мне должен Марек?", "200 злотых, если считать по твоим словам:", "вернул 100 — «Марек вернул 100 злотых» (23.12)"),
    ("сколько лет Соне?", "7 лет. С твоих слов: «Соня родилась 14 июня 2019 года».", ""),
    ("через сколько дней день рождения у Марека?", "До 5 января 12 дней. С твоих слов: «У Марека день рождения 5 января».", ""),
    ("что я говорил вчера?", "Вчера ты рассказывал:", "• «Чинил забор» ("),
    ("что было на прошлой неделе?", "На прошлой неделе ты рассказывал:", "• «Заправил машину на 200 злотых» (16.12)")])
def test_counts_from_the_owners_words(sym, question, first, more):
    answer = sym.converse(question)["response"]
    assert answer.split("\n")[0].startswith(first) and more in answer


@needs_words
@pytest.mark.parametrize("question", ["сколько раз я был в театре?", "сколько лет Марку?", "когда я последний раз был в театре?"])
def test_does_not_invent_what_was_never_said(sym, question):
    assert not any(char.isdigit() for char in sym.converse(question)["response"].split("С твоих слов")[0].split("Ближе всего")[0])


def test_a_model_is_not_needed_and_not_asked(tmp_path):
    class Model:
        name = "модель"

        def is_available(self):
            return True

        def chat(self, *args, **kwargs):
            raise AssertionError("для часов модель не нужна")
    sym = life._open(tmp_path / "sim", False)
    sym.mind.llm = Model()
    try:
        assert re.fullmatch(r"Сейчас \d\d:\d\d\.", sym.converse("который час?")["response"])
    finally:
        sym.close()
