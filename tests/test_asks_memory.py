"""Просьбы, на которые без модели отвечает память: «расскажи про Марека», «найди паспорт», «покажи мои правила»."""

import time

import pytest

from core import asking, word_forms
from pgi.sandbox import life

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


@pytest.mark.parametrize("request_, question", [
    ("расскажи про Марека", "что ты знаешь про Марека?"), ("напомни про собрание", "что ты знаешь про собрание?"),
    ("подскажи, где паспорт", "где паспорт?"), ("напомни мне, как зовут врача", "как зовут врача?"),
    ("покажи мои цели", "какие у меня цели?"), ("покажи открытые задачи", "какие у меня открытые задачи?"),
    ("расскажи о себе", ""), ("расскажи анекдот", ""), ("посоветуй фильм", ""), ("скажи честно", ""), ("Марек рассказал про отпуск", "")])
def test_a_request_becomes_a_question(request_, question):
    assert asking.to_memory(request_) == question


@needs_words
def test_a_thing_to_find(request_="найди паспорт"):
    assert asking.to_memory(request_) == "что ты знаешь про паспорт?"
    assert asking.to_memory("напомни мне завтра позвонить маме") == ""


@pytest.fixture
def ask(tmp_path):
    with life.FastClock(time.time() - 5 * 86400) as clock:
        sym = life._open(tmp_path / "sim", False)

        def say(text):
            clock.move_to(clock.time() + 1900)
            return sym.converse(text)["response"] or ""
        for line in ("Марек работает в банке", "Паспорт лежит в синей папке", "Если давление ниже 2 бар, то чистить фильтр"):
            say(line)
        yield say
        sym.close()


@needs_words
@pytest.mark.parametrize("text, answer", [
    ("расскажи про Марека", "«Марек работает в банке»"), ("найди паспорт", "«Паспорт лежит в синей папке»"),
    ("подскажи, где паспорт", "С твоих слов"), ("какие у меня правила?", "Твои правила:\n  • «Если давление ниже 2 бар, то чистить фильтр»"),
    ("помоги", "Вот что я умею"), ("посоветуй фильм", "только с моделью"), ("давай поговорим", "Рассказывай")])
def test_answers_without_a_model(ask, text, answer):
    assert answer in ask(text)


@needs_words
def test_requests_are_not_knowledge(ask):
    ask("сравни Марека и Олега")
    ask("напомни про Марека")
    first = ask("кто такой Марек?").split("\n\n")[0]
    assert first.endswith("«Марек работает в банке».") and "сравни" not in first and "напомни" not in first


@needs_words
def test_says_it_again(ask):
    first = ask("где паспорт?")
    assert "папке" in first and ask("повтори") == first
