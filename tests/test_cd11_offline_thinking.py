"""CD-11: мышление без интернета и модели — и тем лучше, чем больше накоплено.

Живая проверка 20.12.2026 на фермерской памяти показала: без модели Сим
- не связывал «в птичнике 2 температура 31» с правилом «выше 30 — вентиляция»
  («выше» считалось именем объекта, «31 градус» — номером птичника);
- не применял общее правило к факту о конкретном объекте;
- считал правило «вызвать электрика Руслана» правилом про Руслана;
- отвечал «Запомнил.» на «сколько…?» и «какой…?»;
- на вопросы о фактах выдавал список с чужими правилами вместо ответа.
"""

import pytest

from core import local_reasoning as lr
from symbiont_core import Symbiont

FARM = [
    "В птичнике 2 температура 31 градус",
    "если температура в птичнике выше 30 градусов, то включить вентиляцию",
    "если вентиляция не работает, то вызвать электрика Руслана",
    "Корм привезли в понедельник, 2 тонны",
    "Поставщик корма — Агрокорм, телефон у Руслана",
    "Падёж в корпусе 3 вчера был 12 голов",
    "Вентиляция в птичнике 2 не работает",
    "Вакцинацию выводка надо сделать до пятницы",
]


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


@pytest.fixture
def farm(sym):
    for text in FARM:
        sym.converse(text)
    return sym


def ask(sym, question):
    return sym.converse(question)


# ------------------------------------------------------------ разбор правил и фактов

def test_comparison_word_is_not_an_object_name():
    rule = lr.parse_rule("если температура в птичнике выше 30 градусов, то включить вентиляцию")
    assert rule["conditions"][0]["entity"] is None
    assert rule["conditions"][0]["op"] == ">"


def test_number_with_unit_is_a_measurement_not_a_name():
    fact = lr.extract_facts("температура в птичнике 31 градус", "2026-12-20T07:00:00+00:00", {})[0]
    assert fact["entity"] is None
    assert fact["measurements"][0]["value"] == 31.0


def test_number_without_unit_is_still_a_name():
    fact = lr.extract_facts("В птичнике 2 температура 31 градус", "2026-12-20T07:00:00+00:00", {})[0]
    assert fact["entity"] == "птичник#2"


def test_person_to_call_is_not_the_rules_subject():
    rule = lr.parse_rule("если вентиляция не работает, то вызвать электрика Руслана")
    assert rule["subject"] is None


def test_named_rule_does_not_leak_to_another_object(sym):
    sym.converse("если давление в насосе Альфа ниже 2 бар, то отключить насос Альфа")
    sym.converse("давление в насосе Бета 1 бар")
    answer = ask(sym, "что делать с насосом Бета?")["response"]
    assert "Вывод: отключить насос Альфа" not in answer


# ------------------------------------------------------------ выводы по правилам

def test_rule_and_fact_give_a_conclusion_with_reasons(farm):
    result = ask(farm, "что делать в птичнике 2?")
    text = result["response"]
    assert result["source"] == "local_reasoning"
    assert "Вывод: включить вентиляцию." in text
    assert "31° > 30° ✓" in text


def test_all_conclusions_about_the_asked_object(farm):
    text = ask(farm, "что делать в птичнике 2?")["response"]
    assert "Вывод: вызвать электрика Руслана." in text, "правило без слова «птичник», но факт — о птичнике 2"


def test_why_question_is_answered_by_the_chain(farm):
    text = ask(farm, "почему надо вызвать Руслана?")["response"]
    assert "«Вентиляция в птичнике 2 не работает» ✓" in text


# ------------------------------------------------------------ ответы из памяти

@pytest.mark.parametrize("question,expected", [
    ("сколько корма привезли?", "Корм привезли в понедельник, 2 тонны"),
    ("когда привезли корм?", "Корм привезли в понедельник, 2 тонны"),
    ("кто поставщик корма?", "Поставщик корма — Агрокорм, телефон у Руслана"),
    ("какой падёж в корпусе 3?", "Падёж в корпусе 3 вчера был 12 голов"),
    ("что мне сделать до пятницы?", "Вакцинацию выводка надо сделать до пятницы"),
])
def test_fact_questions_are_answered_with_owners_words(farm, question, expected):
    text = ask(farm, question)["response"]
    assert text.startswith("С твоих слов (")
    assert f"«{expected}»" in text.splitlines()[0]
    assert "Запомнил" not in text
    assert "если температура" not in text, "чужое правило — не ответ"


def test_unknown_is_said_honestly(farm):
    assert ask(farm, "какая погода завтра?")["response"] == "В памяти этого нет. Расскажи — и я запомню."


def test_general_status_gives_latest_owner_news(farm):
    text = ask(farm, "как дела на ферме?")["response"]
    assert text.startswith("Последнее, что ты рассказывал:")
    assert "Вакцинацию выводка" in text
    assert "?" not in text.split(":", 1)[1], "вопросы — не новости"


def test_questions_are_never_quoted_as_answers(farm):
    ask(farm, "сколько корма привезли?")
    text = ask(farm, "сколько корма привезли?")["response"]
    assert "«сколько корма" not in text.lower()


# ------------------------------------------------------------ чем больше памяти, тем лучше

def test_newer_word_wins_when_equally_relevant(sym):
    sym.converse("корм в бункере закончился")
    sym.memory.db.execute("UPDATE memories SET created_at = '2026-01-01T00:00:00+00:00' "
                          "WHERE text = 'корм в бункере закончился'")
    sym.memory.db.commit()
    sym.converse("корм в бункере пополнили")
    text = ask(sym, "что с кормом в бункере?")["response"]
    assert text.splitlines()[0].endswith("«корм в бункере пополнили».")


def test_answer_is_found_in_a_large_memory(sym):
    for i in range(400):
        sym.remember(f"обычная запись номер {i} о погоде и делах", kind="general", importance=7)
    sym.converse("Ветеринар приедет в четверг")
    text = ask(sym, "когда приедет ветеринар?")["response"]
    assert "«Ветеринар приедет в четверг»" in text
