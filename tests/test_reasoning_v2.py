"""Рассуждение v2: факты из речи, противоречия, проверка правил реальностью, статусы, сторож."""
from datetime import datetime, timezone

import pytest

import symbiont_core as core
from core import local_reasoning as lr
from core.memory_vault import MemoryVault

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
GAMMA = "если температура выше 80 градусов, насос Гамма отключается."
BOILER = "если давление ниже 2 бар, то котёл останавливается."


def m(text, kind="general", at="2026-12-10T14:00:00+00:00", source="human", mid=None):
    return {"text": text, "kind": kind, "created_at": at, "source": source,
            "memory_id": mid or f"{kind}:{at}:{text}"}


def ask(question, *records):
    return lr.Reasoner(list(records), request=question, now=NOW).answer()


# ---------------------------------------------------------------- what counts

@pytest.mark.parametrize("text, rule", [
    ("если давление ниже 2 бар, то котёл останавливается", True),
    ("насос Гамма отключается, если давление не выше 2 бар", True),
    ("что будет, если температура выше 80?", False),
    ("если температура насоса Гамма 90 градусов, что будет", False),
    ("почему котёл останавливается, если давление упало", False),
])
def test_rule_statements_and_questions(text, rule):
    assert lr.is_rule_statement(text) is rule


def test_questions_in_memory_are_neither_rules_nor_facts():
    result = ask("что с насосом Гамма?", m(GAMMA, "rule"),
                 m("температура насоса Гамма 85 градусов?", "dialog"))
    assert result["kind"] == "gap" and "нет данных" in result["text"]


def test_sims_own_words_are_not_facts():
    chain = "если насос Гамма отключён, то в корпусе 3 нет воды."
    result = ask("будет ли вода в корпусе 3?", m(chain, "rule"),
                 m("Вывод: насос Гамма отключается.", "dialog", source="symbiont"))
    assert result is None or result["kind"] == "gap"


def test_owner_statement_in_dialog_is_a_fact():
    result = ask("что с насосом Гамма?", m(GAMMA, "rule"),
                 m("температура насоса Гамма 85 градусов", "dialog"))
    assert result["text"].startswith("Вывод: насос Гамма отключается.")
    assert "Статус: следует из твоего правила и факта." in result["text"]


def test_same_rule_saved_twice_counts_once():
    reasoner = lr.Reasoner([m(GAMMA, "rule"), m(GAMMA.rstrip("."), "rule", mid="second"),
                            m("температура насоса Гамма 85 градусов")], now=NOW)
    assert len(reasoner.run()) == 1


# ---------------------------------------------------------------- conflicts

def test_two_values_in_one_message_are_a_conflict():
    result = ask("что с котлом?", m(BOILER, "rule"),
                 m("по первому датчику давление 3 бар, а по второму давление 1 бар"))
    assert result["kind"] == "gap"
    assert "противоречие в одном сообщении" in result["text"]
    assert "3 бар, а нужно < 2 бар" in result["text"] and "1 бар < 2 бар" in result["text"]


def test_two_reports_close_in_time_are_a_conflict():
    result = ask("что с котлом?", m(BOILER, "rule"),
                 m("давление 1 бар", at="2026-12-10T14:00:00+00:00"),
                 m("давление 3 бар", at="2026-12-10T14:01:00+00:00"))
    assert result["kind"] == "gap" and "противоречие" in result["text"]


def test_reports_far_apart_are_a_change_not_a_conflict():
    result = ask("что с котлом?", m(BOILER, "rule"),
                 m("давление 3 бар", at="2026-12-10T13:00:00+00:00"),
                 m("давление 1,5 бар", at="2026-12-10T14:00:00+00:00"))
    assert result["kind"] == "conclusion"
    assert "1,5 бар < 2 бар" in result["text"]


def test_text_conflict_is_detected():
    rule = "при отключении электричества сервер Бета прекращает работу."
    result = ask("что с сервером Бета?", m(rule, "rule"),
                 m("электричество отключено", at="2026-12-10T14:00:00+00:00"),
                 m("электричество включено", at="2026-12-10T14:00:30+00:00"))
    assert result["kind"] == "gap" and "противоречие" in result["text"]


# ---------------------------------------------------------------- reality checks the rule

def test_observation_against_the_rule_is_reported():
    result = ask("что с насосом Гамма?", m(GAMMA, "rule"),
                 m("температура насоса Гамма 85 градусов", at="2026-12-10T14:00:00+00:00"),
                 m("насос Гамма не отключился", at="2026-12-10T14:05:00+00:00"))
    text = result["text"]
    assert text.startswith("По правилу должно быть: насос Гамма отключается.")
    assert "Статус: противоречие" in text and "не отключился" in text
    assert "правило неверно или неполно" in text


def test_refuted_conclusion_does_not_chain():
    chain = "если насос Гамма отключён, то в корпусе 3 нет воды."
    reasoner = lr.Reasoner([m(GAMMA, "rule"), m(chain, "rule"),
                            m("температура насоса Гамма 85 градусов", at="2026-12-10T14:00:00+00:00"),
                            m("насос Гамма включён", at="2026-12-10T14:05:00+00:00")], now=NOW)
    conclusions = reasoner.run()
    assert len(conclusions) == 1 and conclusions[0].get("counterexample") is not None


def test_observation_before_the_condition_is_not_a_counterexample():
    result = ask("что с насосом Гамма?", m(GAMMA, "rule"),
                 m("насос Гамма не отключался", at="2026-12-10T13:00:00+00:00"),
                 m("температура насоса Гамма 85 градусов", at="2026-12-10T14:00:00+00:00"))
    assert result["text"].startswith("Вывод: насос Гамма отключается.")


def test_observation_confirming_the_rule():
    result = ask("что с насосом Гамма?", m(GAMMA, "rule"),
                 m("температура насоса Гамма 85 градусов", at="2026-12-10T14:00:00+00:00"),
                 m("насос Гамма отключился", at="2026-12-10T14:05:00+00:00"))
    assert "Статус: подтверждено наблюдением" in result["text"]


def test_value_from_a_question_is_a_hypothesis_but_a_statement_is_not():
    hypo = ask("если температура насоса Гамма 90 градусов, что будет", m(GAMMA, "rule"))
    assert "Статус: гипотеза" in hypo["text"]
    stated = ask("температура насоса Гамма 90 градусов", m(GAMMA, "rule"),
                 m("температура насоса Гамма 90 градусов", "dialog"))
    assert "Статус: следует из твоего правила и факта" in stated["text"]


def test_question_about_one_object_does_not_list_others():
    result = ask("что с насосом Гамма?", m(GAMMA, "rule"), m(BOILER, "rule"),
                 m("температура насоса Гамма 85 градусов"), m("давление 1 бар"))
    assert "котёл" not in result["text"]


# ---------------------------------------------------------------- watcher and LLM context

def test_alerts_only_for_conclusions_that_use_the_new_record():
    fact = m("температура насоса Гамма 85 градусов", mid="F1")
    records = [m(GAMMA, "rule", mid="R1"), fact, m("давление 1 бар", mid="F2")]
    alerts = lr.alerts_for_record(records, "F1", now=NOW)
    assert len(alerts) == 1 and "насос Гамма отключается" in alerts[0]["text"]
    assert lr.alerts_for_record(records, "F2", now=NOW) == []
    assert lr.alerts_for_record(records, "F1", now=NOW)[0]["key"] == alerts[0]["key"]


def test_context_lines_for_the_llm():
    lines = lr.context_lines([m(GAMMA, "rule"), m("температура насоса Гамма 85 градусов")], now=NOW)
    assert lines and "насос Гамма отключается" in lines[0]


# ---------------------------------------------------------------- memory and core

def test_rules_do_not_fade(tmp_path):
    vault = MemoryVault(tmp_path / "memory.sqlite3", journal=None)
    old = "2026-01-01T00:00:00+00:00"
    rule = {"importance": 10, "recall_count": 0, "created_at": old, "kind": "rule"}
    general = {"importance": 10, "recall_count": 0, "created_at": old, "kind": "general"}
    assert vault._decay(rule) == 10
    assert vault._decay(general) < 10


@pytest.fixture
def sym(tmp_path):
    instance = core.Symbiont(tmp_path / "sym", show_recovery_phrase=False)
    yield instance
    instance.close()


def test_remember_keeps_rules_as_rules(sym):
    mid = sym.remember(GAMMA)
    assert sym.memory.get_by_id(mid).kind == "rule"
    assert sym.memory.get_by_id(sym.remember("температура насоса Гамма 70 градусов")).kind == "general"


def test_rule_said_in_conversation_is_kept_once(sym):
    first = sym.converse(BOILER)["response"]
    assert first.startswith("Запомнил правило")
    again = sym.converse(BOILER)["response"]
    assert again.startswith("Это правило я уже знаю")
    assert len(sym.memory.by_kind("rule", 10)) == 1


def test_fact_said_in_conversation_is_reasoned_at_once(sym):
    sym.converse(BOILER)
    reply = sym.converse("давление 1,5 бар")["response"]
    assert reply.startswith("Вывод: котёл останавливается.")


def test_watcher_alerts_once_for_remembered_facts(sym):
    sym.remember(GAMMA)
    sym.remember("температура насоса Гамма 85 градусов")
    alerts = sym.pop_rule_alerts()
    assert len(alerts) == 1 and "насос Гамма отключается" in alerts[0]["text"]
    assert sym.pop_rule_alerts() == []
    events = [e["type"] for e in sym.journal.all_events()]
    assert "cognition.rule_alert" in events


def test_watcher_never_acts_without_permission(sym, monkeypatch):
    sent = []
    monkeypatch.setattr(core, "BODY", type("B", (), {"notify": lambda self, *a: sent.append(a)})())
    sym.remember(GAMMA)
    sym.remember("температура насоса Гамма 85 градусов")
    assert sent == []                       # device_notify is off by default
    sym.permissions.allow("device_notify")
    sym.remember("температура насоса Гамма 95 градусов")
    assert len(sent) == 1


def test_stories_and_wishes_are_not_rules():
    """Found on the phone: an October note «Когда я работаю … ночью, я хочу …» became a rule."""
    story = "Когда я работаю над Симбионтом ночью, я хочу сохранять результаты работы."
    result = ask("котёл работает, не остановился", m(story, "general"),
                 m("Сегодня я снова начал работать над Симбионтом ночью", "general"))
    assert result is None


def test_only_saved_rules_and_principles_are_rules():
    reasoner = lr.Reasoner([m(GAMMA, "general"), m(GAMMA, "dialog"),
                            m("температура насоса Гамма 85 градусов")], now=NOW)
    assert reasoner.rules == []
    reasoner = lr.Reasoner([m(GAMMA, "principle"), m("температура насоса Гамма 85 градусов")], now=NOW)
    assert len(reasoner.rules) == 1
