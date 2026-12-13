"""Дробные числа и вежливые обороты в локальном рассуждении."""
import pytest

from core import local_reasoning as lr


class Rec:
    def __init__(self, text, kind, ts):
        self.text = text
        self.kind = kind
        self.timestamp = ts
        self.created_at = "2026-12-13T07:00:00+00:00"
        self.importance = 10
        self.source = "human"
        self.memory_id = f"m{ts}"


def conclude(rule, fact, question):
    result = lr.reason(question, [Rec(rule, "rule", 1765609200.0), Rec(fact, "general", 1765609800.0)])
    return (result or {}).get("text", "")


@pytest.mark.parametrize("fact,stops", [
    ("температура насоса Гамма 80.7 градусов", True),   # раньше читалось как 80 — «не отключать»
    ("температура насоса Гамма 80,7 градусов", True),
    ("температура насоса Гамма 79.9 градусов", False),
    ("температура насоса Гамма 80 градусов", False),
])
def test_decimal_point_is_part_of_the_number(fact, stops):
    text = conclude("если температура насоса Гамма выше 80 градусов, насос Гамма отключается",
                    fact, "что с насосом Гамма?")
    assert text.startswith("Вывод: насос Гамма отключается") is stops, text


def test_decimal_in_fact_is_shown_exactly():
    text = conclude("если давление в котле ниже 2 бар, котёл нужно остановить",
                    "давление в котле 1.5 бар", "что делать с котлом?")
    assert "1,5 бар < 2 бар" in text


def test_decimal_comma_in_rule_is_not_a_clause_boundary():
    cond, cons = lr.split_rule("если давление ниже 1,5 бар, котёл остановить")
    assert cond.strip() == "давление ниже 1,5 бар" and cons.strip() == "котёл остановить"
    text = conclude("если давление в котле ниже 1,5 бар, котёл нужно остановить",
                    "давление в котле 1.2 бар", "что делать с котлом?")
    assert text.startswith("Вывод: котёл нужно остановить"), text


def test_sentence_end_after_number_still_splits():
    parts = [p.strip() for p in lr.SEGMENT_SPLIT.split("давление 2. Потом температура 80") if p.strip()]
    assert parts == ["давление 2", "Потом температура 80"]


@pytest.mark.parametrize("text", [
    "если хочешь, расскажи что-нибудь",
    "если можешь, напомни завтра",
    "если тебе не сложно, проверь почту",
    "когда удобно, позвони",
    "если есть время, посмотри отчёт",
])
def test_courtesy_is_not_a_rule(text):
    assert lr.is_rule_statement(text) is False


@pytest.mark.parametrize("text", [
    "если температура выше 80 градусов, насос отключить",
    "если нет воды, поилки в корпусе 3 нужно проверить",
    "при падении давления котёл останавливается",
])
def test_real_rules_are_still_rules(text):
    assert lr.is_rule_statement(text) is True
