"""Пробелы, которые нашёл полигон жизни 21.12.2026: обычный разговор, а не проверка по пунктам."""

import pytest

from core import local_reasoning as lr
from core import word_forms
from symbiont_core import Symbiont

needs_dictionary = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    s = Symbiont(root=tmp_path, show_recovery_phrase=False)
    yield s
    s.close()


def ask(sym, question, *told):
    for text in told:
        sym.converse(text)
    return sym.converse(question)["response"]


# ------------------------------------------------------------ рассказ — не правило

STORIES = [
    "Когда я был маленьким, мы жили в Мурманске",
    "Спину сорвал, когда таскал мешки с цементом",
    "Дочка заплакала, когда ушла мама",
    "Если бы я знал, не поехал бы",
]
RULES = [
    "если температура выше 30 градусов, то включить вентиляцию",
    "когда приходит сосед, открой ему дверь",
    "когда насос остановился, вызвать мастера",
    "когда уровень низкий, долить масло",
    "если давление упало, фильтр забился",
]


@pytest.mark.parametrize("dictionary", [True, False])
def test_a_story_about_the_past_is_not_a_rule(monkeypatch, dictionary):
    if not dictionary:
        monkeypatch.setattr(word_forms, "verb_kind", lambda word: None)
    assert [t for t in STORIES if lr.is_rule_statement(t)] == []
    assert [t for t in RULES if not lr.is_rule_statement(t)] == []


def test_a_story_is_remembered_once_and_answers_questions(sym):
    reply = sym.converse("Когда я был маленьким, мы жили в Мурманске")["response"]
    assert "правило" not in reply
    assert sym.memory.by_kind("rule", 10) == []
    assert "Мурманске" in ask(sym, "где мы жили, когда я был маленьким?")


def test_a_story_saved_earlier_as_a_rule_no_longer_gives_conclusions(sym):
    sym.memory.remember(STORIES[1], kind="rule", importance=10)
    assert "вывод" not in ask(sym, "какого сорта помидоры?").lower()


# ------------------------------------------------------------ вывод — только по делу

def test_conclusion_does_not_answer_a_question_about_something_else(sym):
    told = ("если температура в парнике выше 30 градусов, то открыть форточку",
            "температура в парнике 34 градуса")
    text = ask(sym, "что случилось с велосипедом Ильи?", *told)
    assert "форточку" not in text
    assert "форточку" not in ask(sym, "как правильно варить кашу?")
    assert "Вывод: открыть форточку" in ask(sym, "что делать в парнике?")
    assert "Вывод: открыть форточку" in ask(sym, "проверь правила")


@needs_dictionary
def test_words_that_only_look_alike_do_not_wake_a_rule():
    assert not lr.word_match("сорта", "сорвал")
    assert not lr.word_match("день", "деньги")
    assert lr.word_match("вентиляция", "вентиляцию")


# ------------------------------------------------------------ прежние вопросы не теснят факты

def test_a_fact_is_found_among_many_earlier_questions(sym):
    sym.converse("Отпуск дали с третьего августа")
    for word in ("тренировка", "собрание", "приём", "смена", "зарплата", "выходной", "экзамен",
                 "встреча", "поезд", "концерт", "урок", "отпуск", "стрижка", "ужин"):
        sym.converse(f"когда у меня {word}?")
    found = [m.text for m in sym.mind._retrieve_memories("когда у меня отпуск?")]
    assert found[0] == "Отпуск дали с третьего августа"
    assert not [text for text in found if text.endswith("?")]
    # Сам владелец по-прежнему может найти свой вопрос командой поиска.
    assert any(m.text.endswith("?") for m in sym.memory.search("когда отпуск", mark=False))


@needs_dictionary
def test_exact_word_beats_its_relative(sym):
    sym.converse("Сменил работу, теперь работаю в теплице")
    for text in ("На работе сломался принтер", "Сегодня на работе короткий день", "На работе проверка",
                 "На работе приняли новичка", "На работе сдавали отчёт", "На работе искали накладную",
                 "Опять на работе проверка", "На работе считали остатки", "На работе новый начальник",
                 "На работе ремонт", "На работе собрание", "На работе тихо", "На работе шумно"):
        sym.converse(text)
    assert "теплице" in ask(sym, "где я работаю?")


# ------------------------------------------------------------ уверенность — по заслугам

@needs_dictionary
@pytest.mark.parametrize("question,told", [
    ("кто живёт над нами?", "Мама живёт в Рыбинске"),            # совпало только действие
    ("сколько стоила лодка?", "Лодка стоит у Кости в гараже"),   # «сколько», а числа нет
])
def test_weak_match_is_not_a_confident_answer(sym, question, told):
    text = ask(sym, question, told)
    assert "С твоих слов" not in text


@needs_dictionary
def test_number_answers_how_many(sym):
    assert ask(sym, "сколько стоила лодка?", "Лодка стоила сорок тысяч").startswith("С твоих слов")
    assert ask(sym, "сколько весит кот?", "Кот весит 6 кг").startswith("С твоих слов")


@needs_dictionary
def test_newer_word_wins_when_life_changes(sym):
    text = ask(sym, "когда у меня тренировка?", "Тренировка у меня по понедельникам",
               "Тренировку перенесли на пятницу")
    assert "пятницу" in text.split("\n")[0]
