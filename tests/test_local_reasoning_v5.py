"""Локальное рассуждение: широкое понимание, связь с вопросом, цепочки, честные пробелы."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from core.local_reasoning import Reasoner, reason, word_match
from symbiont_core import CognitiveEngine

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


def m(text, kind="general", at="2026-12-10T14:00:00+00:00"):
    return {"text": text, "kind": kind, "created_at": at, "memory_id": text}


def ask(question, *records):
    return Reasoner(list(records), request=question, now=NOW).answer()


GAMMA = m("если температура выше 80 градусов, насос Гамма отключается.", "principle")


@pytest.mark.parametrize("question, rule, fact, consequence", [
    ("что с сервером Бета?", "при отключении электричества сервер Бета прекращает работу.",
     "электричество отключено.", "сервер Бета прекращает работу"),
    ("что будет с насосом Гамма?", GAMMA["text"], "температура насоса Гамма 85 градусов.",
     "насос Гамма отключается"),
    ("почему котёл останавливается?", "при падении давления котёл останавливается.",
     "давление упало.", "котёл останавливается"),
    ("проверь Альфу", "когда заряд аккумулятора Альфы ниже 10 процентов, устройство Альфа отключается.",
     "заряд Альфы 7%.", "устройство Альфа отключается"),
    ("что с поилками в корпусе 3?", "если нет воды, поилки в корпусе 3 нужно проверить.",
     "в корпусе 3 нет воды.", "поилки в корпусе 3 нужно проверить"),
    ("Бета в порядке?", "при перегреве сервер Бета прекращает работу.",
     "сервер Бета перегрелся.", "сервер Бета прекращает работу"),
    ("насос отключится?", "насос Гамма отключается, если давление не выше 2 бар.",
     "давление насоса Гамма 1,5 бар.", "насос Гамма отключается"),
])
def test_understands_everyday_wording(question, rule, fact, consequence):
    result = ask(question, m(rule, "principle"), m(fact))
    assert result["kind"] == "conclusion"
    assert result["text"].startswith(f"Вывод: {consequence}.")
    assert "Почему:" in result["text"]


def test_negation_blocks_the_conclusion():
    result = ask("сервер Бета работает?",
                 m("при отключении электричества сервер Бета прекращает работу.", "principle"),
                 m("электричество не отключено."))
    assert result["kind"] == "gap"
    assert "не выполнено" in result["text"]


def test_newest_fact_wins_over_older_one():
    result = ask("что с Бетой?",
                 m("при отключении электричества сервер Бета прекращает работу.", "principle"),
                 m("электричество отключено.", at="2026-12-10T10:00:00+00:00"),
                 m("электричество включено.", at="2026-12-10T12:00:00+00:00"))
    assert result["kind"] == "gap"
    assert "электричество включено" in result["text"]


def test_other_object_facts_are_never_borrowed():
    result = ask("что с насосом Гамма?", GAMMA, m("температура насоса Дельта 95 градусов."))
    assert result["kind"] == "gap"
    assert "нет данных" in result["text"]


def test_uncertain_fact_is_not_treated_as_true():
    result = ask("сервер Бета отключится?",
                 m("при отключении электричества сервер Бета прекращает работу.", "principle"),
                 m("электричество возможно отключено."))
    assert result["kind"] == "gap"
    assert "неясно" in result["text"]


def test_unrelated_question_gets_no_reasoning():
    assert ask("какая погода завтра?", GAMMA, m("температура насоса Гамма 85 градусов.")) is None


def test_question_about_object_only_does_not_lecture_about_missing_data():
    assert ask("кто ставил насос Гамма?", GAMMA) is None


def test_missing_data_is_named_honestly():
    result = ask("отключится ли насос Гамма?", GAMMA)
    assert result["kind"] == "gap"
    assert "Сообщи: текущее значение: температура (насос Гамма)" in result["text"]


def test_chain_of_two_rules_is_explained():
    result = ask("будет ли вода в корпусе 3?",
                 m("когда заряд аккумулятора Альфы ниже 10 процентов, устройство Альфа отключается.", "principle"),
                 m("если устройство Альфа отключено, то в корпусе 3 нет воды.", "principle"),
                 m("заряд аккумулятора Альфы составляет 7 процентов."))
    text = result["text"]
    assert text.startswith("Вывод: в корпусе 3 нет воды.")
    assert "выведено: устройство Альфа отключается, потому что:" in text
    assert "7% < 10%" in text


def test_rules_do_not_loop_forever():
    result = ask("проверь правила",
                 m("если насос Гамма отключен, то клапан Сигма закрыт.", "principle"),
                 m("если клапан Сигма закрыт, то насос Гамма отключается.", "principle"),
                 m("насос Гамма отключен."))
    assert result["kind"] == "conclusion"


def test_stale_data_is_flagged():
    result = ask("что с насосом Гамма?", GAMMA,
                 m("температура насоса Гамма 85 градусов.", at="2026-12-01T10:00:00+00:00"))
    assert "Статус: предположение: данные от" in result["text"]


def test_value_from_question_is_marked_as_hypothetical():
    result = ask("если температура насоса Гамма 90 градусов, что будет?", GAMMA)
    assert result["kind"] == "conclusion"
    assert "из твоего вопроса" in result["text"]


def test_unit_mismatch_is_not_compared():
    result = ask("что с насосом Гамма?", GAMMA, m("температура насоса Гамма 85 процентов."))
    assert result["kind"] == "gap"


def test_word_forms():
    assert word_match("перегрев", "перегрелся")
    assert word_match("упало", "падении")
    assert word_match("воды", "вода")
    assert not word_match("воды", "водитель")
    assert not word_match("отключено", "включено")


def test_broken_input_never_raises():
    assert reason("что?", [None, 5, {"text": None}]) is None


class FakeJournal:
    def __init__(self):
        self.events = []

    def append(self, event_type, payload):
        self.events.append((event_type, payload))


class FakeVault:
    def __init__(self, records):
        self.records = records

    def principles(self, limit):
        return [r for r in self.records if r.kind == "principle"]

    def all_memories(self, limit):
        return list(self.records)

    visible_memories = all_memories


def rec(text, kind="general", at="2026-12-10T14:00:00+00:00"):
    return SimpleNamespace(text=text, kind=kind, created_at=at, memory_id=text)


def test_core_uses_whole_memory_for_chains_and_journals_steps():
    engine = CognitiveEngine.__new__(CognitiveEngine)
    engine.journal = FakeJournal()
    engine.memory = FakeVault([
        rec("когда заряд аккумулятора Альфы ниже 10 процентов, устройство Альфа отключается.", "principle"),
        rec("если устройство Альфа отключено, то в корпусе 3 нет воды.", "principle"),
        rec("заряд аккумулятора Альфы составляет 7 процентов."),
    ])
    # поиск по вопросу нашёл только одно правило — остальное берётся из памяти
    answer = engine._local_reasoning("будет ли вода в корпусе 3?", [engine.memory.records[1]])
    assert answer.startswith("Вывод: в корпусе 3 нет воды.")
    (event, payload), = engine.journal.events
    assert event == "cognition.local_reasoning"
    assert payload["llm_required"] is False
    assert any(step["derived"] for step in payload["steps"])


def test_core_journals_gaps_separately():
    engine = CognitiveEngine.__new__(CognitiveEngine)
    engine.journal = FakeJournal()
    answer = engine._local_reasoning("отключится ли насос Гамма?", [rec(GAMMA["text"], "principle")])
    assert "нет данных" in answer
    assert engine.journal.events[0][0] == "cognition.local_reasoning_gap"
