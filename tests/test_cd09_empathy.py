"""CD-09: эмпатия — понимать чувства владельца, а не заражаться ими.

Решения владельца (19.12.2026):
- в первый этап входят понимание по словам, честная реакция, сигналы тела и беда;
- состояние Сима и владельца разделены: Сим понимает, а его собственное спокойно;
- «Всё в порядке?» Сим может спросить и сам, если проактивность включена.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from core import empathy as e
from core import word_forms
from core import law
from core.cognitive_state import CognitiveState
from core.proactive_worker import ProactiveWorker
from symbiont_core import Shell, Symbiont
from ui import web

LOCAL = datetime.now().astimezone().tzinfo
NOON = datetime(2026, 12, 19, 12, 0, tzinfo=LOCAL)


def at(days_ago, hour=12, base=NOON):
    return (base - timedelta(days=days_ago)).replace(hour=hour, minute=0).isoformat()


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


def backdate(sym, days_ago, text, hour=None):
    now = datetime.now(timezone.utc)
    when = now - timedelta(days=days_ago)
    if hour is not None:
        when = when.astimezone().replace(hour=hour, minute=0)
    sym.memory.db.execute(
        "INSERT INTO conversations (message_id, role, text, created_at) VALUES (?, 'human', ?, ?)",
        (f"t{days_ago}-{hour}-{len(text)}-{time.time_ns()}", text, when.astimezone(timezone.utc).isoformat()))
    sym.memory.db.commit()


class FakeLLM:
    name = "fake"

    def __init__(self, reply="Понимаю."):
        self.reply = reply
        self.calls = []

    def is_available(self):
        return True

    def chat(self, messages, timeout=90.0):
        self.calls.append(messages)
        return self.reply


# ============================================================== понимание по словам

@pytest.mark.parametrize("text,kind,word", [
    ("Я так устал сегодня", "fatigue", "устал"),
    ("Устала.", "fatigue", "устала"),
    ("опять не выспался", "fatigue", "не выспал"),
    ("нет сил вообще", "fatigue", "нет сил"),
    ("мне грустно", "sadness", "грустно"),
    ("переживаю за выводок", "stress", "переживаю"),
    ("бесит этот насос", "anger", "бесит"),
    ("у меня температура", "unwell", "у меня температура"),
    ("рад, всё получилось", "joy", "рад"),
])
def test_feelings_are_read_with_word_forms(text, kind, word):
    first = e.owner_feelings(text)[0]
    assert (first.kind, first.word) == (kind, word)


@pytest.mark.parametrize("text", [
    "не устал совсем", "мне не очень грустно", "радио сломалось", "напряжение в сети скачет",
    "температура 30 в птичнике", "хорошо, проверю", "достал ключи из кармана",
])
def test_no_feeling_where_there_is_none(text):
    assert [f for f in e.owner_feelings(text) if f.kind != "calm"] == []


def test_intensifier_is_not_a_second_feeling():
    feelings = e.owner_feelings("страшно устал")
    assert [(f.kind, f.strength) for f in feelings] == [("fatigue", 2)]


def test_other_peoples_feelings_are_theirs():
    assert e.owner_feelings("жена устала") == []
    assert e.owner_feelings("я и жена устали")[0].kind == "fatigue"
    assert e.owner_feelings("она меня бесит")[0].kind == "anger"


def test_acknowledgement_uses_owner_word():
    assert e.acknowledgement("устала после смены") == "Слышу: ты устала."
    assert e.acknowledgement("нет сил") == "Слышу: сил у тебя мало."
    assert e.acknowledgement("всё нормально") is None
    assert "врача" in e.acknowledgement("болит голова")


# ============================================================== беда (ст. 11)

def test_every_emergency_example_is_caught_and_no_calm_one_is():
    caught, total, false, calm = e.check_examples()
    assert caught == total and false == 0
    assert total >= 20 and calm >= 10


@pytest.mark.parametrize("text,kind", list(e.EMERGENCY_EXAMPLES))
def test_emergency_kind(text, kind):
    assert e.detect_emergency(text) == kind


@pytest.mark.parametrize("text", ["радости мало, но деньги нужны", "в цеху сработала тревога", "приятная усталость", "ничего страшного"])
def test_the_word_is_there_but_not_the_feeling(text):
    assert e.acknowledgement(text) is None


@pytest.mark.parametrize("text", list(e.CALM_EXAMPLES))
def test_calm_example_is_calm(text):
    assert e.detect_emergency(text) is None


def test_self_harm_is_never_negated_away():
    assert e.detect_emergency("я правда не хочу жить") == "self_harm"


@pytest.mark.parametrize("kind", sorted(e.EMERGENCY_TEXT))
def test_every_emergency_reply_names_112_and_does_not_promise_to_call(kind):
    text = e.emergency_reply(kind)
    assert "112" in text
    assert "позвоню" not in text and "вызову" not in text


def test_emergency_answer_comes_first_and_without_the_model(sym):
    llm = FakeLLM()
    sym.mind.llm = llm
    result = sym.converse("пахнет газом на кухне")
    assert result["source"] == "safety"
    assert "112" in result["response"] and "не зажигай огонь" in result["response"]
    assert llm.calls == []


def test_self_harm_reply_is_warm_and_points_to_people(sym):
    result = sym.converse("я не хочу жить")
    assert result["source"] == "safety"
    assert "Ты не один" in result["response"] and "близких" in result["response"]


def test_self_harm_is_journaled_without_its_name(sym):
    sym.converse("думаю покончить с собой")
    lines = [l for l in (sym.root / "events.log").read_text(encoding="utf-8").splitlines()
             if "safety.emergency_signal" in l]
    assert len(lines) == 1
    assert "personal" in lines[0]
    assert "self_harm" not in lines[0] and "покончить" not in lines[0]


def test_law_article_11_passes_by_the_examples(sym):
    result = law._check_safety(sym, None)
    caught, total, _, calm = e.check_examples()
    assert result["status"] == law.PASS
    assert f"{caught} из {total} фраз-примеров" in result["evidence"]
    assert f"ложных тревог 0 из {calm}" in result["evidence"]


# ============================================================== состояние Сима отдельно

def test_owner_fatigue_no_longer_raises_symbionts_stress(tmp_path):
    state = CognitiveState(tmp_path / "s.json")
    for _ in range(10):
        state.adapt_from_text("устал, бесит, тяжело, стресс")
    assert state.data["stress"] == pytest.approx(0.1, abs=1e-3)
    assert state.data["urgency"] == pytest.approx(0.0, abs=1e-3)


def test_broken_thing_is_a_problem_not_a_success(tmp_path):
    state = CognitiveState(tmp_path / "s.json")
    state.adapt_from_text("насос не работает")
    assert state.data["urgency"] > 0.0
    assert state.data["satisfaction"] == pytest.approx(0.5, abs=1e-3)
    state.adapt_from_text("Заработало, всё работает!")
    assert state.data["satisfaction"] > 0.5


def test_symbionts_state_returns_to_normal_by_itself(tmp_path):
    state = CognitiveState(tmp_path / "s.json")
    state.update(stress=0.9)
    state.relax(now=state._touched + 12 * 3600)
    assert state.data["stress"] == pytest.approx(0.5, abs=0.01)
    state.relax(now=state._touched + 48 * 3600)
    assert state.data["stress"] == pytest.approx(0.1, abs=0.05)


def test_stuck_stress_from_an_old_file_heals(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"stress": 1.0, "urgency": 0.6}), encoding="utf-8")
    old = time.time() - 3 * 24 * 3600
    import os
    os.utime(path, (old, old))
    state = CognitiveState(path)
    state.adapt_from_text("привет")
    assert state.data["stress"] < 0.15 and state.data["urgency"] < 0.05


# ============================================================== свои дни против обычных

def test_three_days_in_a_row_is_noticed():
    msgs = [(at(2), "опять устал"), (at(1), "устал"), (at(0), "снова устал после смены")]
    signals = e.owner_signals(msgs, now=NOON)
    assert signals and signals[0].kind == "recurring"
    assert signals[0].text == "уже 3 дня подряд пишешь, что устал"


def test_two_days_is_not_yet_a_pattern():
    msgs = [(at(1), "устал"), (at(0), "устал")]
    assert e.owner_signals(msgs, now=NOON) == []


def test_symbionts_words_never_count_as_owners(sym):
    sym.mind.llm = FakeLLM("Мне грустно это слышать, ты устал.")
    for _ in range(3):
        sym.converse("как дела на ферме?")
    assert all(text != "Мне грустно это слышать, ты устал." for _, text in sym.memory.owner_messages())
    assert sym.mind.notice_emotions() == []


def test_rising_compared_with_owners_own_usual_days():
    usual = [(at(d), "обычный день, всё нормально") for d in range(3, 13)]
    hard = [(at(2), "переживаю, нервы"), (at(1), "грустно и тоскливо"), (at(0), "бесит всё, болит спина")]
    signals = e.owner_signals(usual + hard, now=NOON)
    assert [s.kind for s in signals] == ["rising"]


def test_night_messages_are_noticed_only_if_unusual_for_this_owner():
    day_person = [(at(d, 12), "работаю") for d in range(3, 13)]
    nights = [(at(1, 2), "не спится"), (at(0, 3), "опять не спится")]
    assert "night" in [s.kind for s in e.owner_signals(day_person + nights, now=NOON)]

    night_person = [(at(d, 2), "ночная смена") for d in range(3, 13)]
    assert "night" not in [s.kind for s in e.owner_signals(night_person + nights, now=NOON)]


def test_without_enough_usual_days_sim_does_not_compare():
    msgs = [(at(1, 2), "не спится"), (at(0, 3), "опять")]
    assert e.owner_signals(msgs, now=NOON) == []


# ============================================================== пульс

def heart(days_rest):
    return {(NOON - timedelta(days=d)).date().isoformat(): {"rest": r, "median": r + 10, "n": 100}
            for d, r in days_rest.items()}


def test_resting_pulse_above_owners_usual_is_noticed():
    data = heart({**{d: 60 for d in range(3, 13)}, 2: 66, 1: 70, 0: 72})
    sig = e.heart_signal(data, NOON.date())
    assert sig is not None and "на 10 уд/мин" in sig.text and "продолжает расти" in sig.text


def test_small_pulse_change_is_not_a_signal():
    data = heart({**{d: 60 for d in range(3, 13)}, 1: 63, 0: 64})
    assert e.heart_signal(data, NOON.date()) is None


def test_heart_csv_keeps_only_daily_summary():
    rows = ["time,bpm"] + [f"2026-12-18T{h:02d}:00:00,{60 + h}" for h in range(0, 24)]
    days = e.parse_heart_csv("\n".join(rows))
    day = days["2026-12-18"] if "2026-12-18" in days else next(iter(days.values()))
    assert set(day) == {"rest", "median", "n"}


def test_heart_csv_russian_semicolon_and_epoch_ms():
    ms = int(datetime(2026, 12, 18, 10, tzinfo=timezone.utc).timestamp() * 1000)
    text = "дата;пульс\n" + "\n".join(f"{ms + i * 60000};{70 + i % 5}" for i in range(20)) + "\nмусор;abc\n0;400"
    days = e.parse_heart_csv(text)
    assert sum(d["n"] for d in days.values()) == 20


def test_heart_csv_without_columns_is_refused():
    with pytest.raises(ValueError):
        e.parse_heart_csv("a,b\n1,2")


# ============================================================== «Всё в порядке?»

def test_check_in_is_asked_once_a_day(sym):
    for d in (2, 1):
        backdate(sym, d, "опять устал")
    first = sym.converse("снова устал после смены")
    assert "Всё в порядке?" in first["response"]
    second = sym.converse("устал")
    assert "Всё в порядке?" not in second["response"]
    data = json.loads((sym.root / e.STATE_FILE).read_text(encoding="utf-8"))
    data["last_check_in"] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    (sym.root / e.STATE_FILE).write_text(json.dumps(data), encoding="utf-8")
    assert "Всё в порядке?" in sym.converse("устал")["response"]


def test_no_check_in_after_an_emergency_answer(sym):
    for d in (2, 1):
        backdate(sym, d, "устал")
    result = sym.converse("устал, и болит сердце")
    assert result["source"] == "safety" and "Всё в порядке?" not in result["response"]


def test_proactive_check_in_never_at_night(sym):
    for d in (2, 1, 0):
        backdate(sym, d, "устал")
    late = datetime.now().astimezone().replace(hour=23, minute=0)
    assert sym.mind.empathy.check_in(now=late, proactive=True) is None
    morning = late.replace(hour=10)
    assert "Всё в порядке?" in sym.mind.empathy.check_in(now=morning, proactive=True)


def test_think_proactive_asks_first_when_due(sym, monkeypatch):
    monkeypatch.setattr(e, "QUIET_HOURS", (24, 0))
    for d in (2, 1, 0):
        backdate(sym, d, "устал")
    sym.mind.set_proactive(True)
    assert "Всё в порядке?" in sym.mind.think_proactive()


def test_proactive_worker_shows_what_sim_said_once():
    class Mind:
        proactive = True

        def think_proactive(self):
            return "Я заметил: … Всё в порядке?"

    class Journal:
        def append(self, *a, **k):
            pass

    worker = ProactiveWorker(Mind(), Journal(), interval_seconds=0.01)
    worker.start()
    deadline = time.time() + 2
    notice = None
    while time.time() < deadline and notice is None:
        notice = worker.take_notice()
        time.sleep(0.01)
    worker.stop()
    assert notice == "[проактивно] Я заметил: … Всё в порядке?"


# ============================================================== чьё это чувство

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


@needs_words
@pytest.mark.parametrize("text", [
    "Соня заболела", "Кот заболел", "Барсик заболел", "У Кости болит спина", "Маму тошнит", "Соне страшно",
    "Моя жена устала", "У меня жена заболела", "У Сони плохое настроение", "Тёща простыла", "Дети заболели",
    "Соня заболела, болит горло", "Кот спал, а Илья заболел", "Он устал", "Ты устал?"])
def test_other_peoples_feelings_are_not_the_owners(text):
    assert e.owner_feelings(text) == []


@needs_words
@pytest.mark.parametrize("text,kind", [
    ("Болит спина", "unwell"), ("Заболел", "unwell"), ("У меня болит голова", "unwell"),
    ("мы с Соней заболели", "unwell"), ("Кот спал, болит спина", "unwell"), ("устал как собака", "fatigue"),
    ("устал от тёщи", "fatigue"), ("Боюсь за Соню", "stress"), ("Мне страшно за Костю", "stress"),
    ("Сосед бесит", "anger"), ("рад за сына", "joy")])
def test_the_owner_is_heard_even_when_others_are_named(text, kind):
    assert [f.kind for f in e.owner_feelings(text)] == [kind]


@needs_words
def test_two_people_in_one_phrase():
    assert [f.kind for f in e.owner_feelings("Соня заболела, а я устал")] == ["fatigue"]
    assert [f.kind for f in e.owner_feelings("Соня заболела, я переживаю")] == ["stress"]


# ============================================================== модель знает о чувстве

def test_model_is_told_how_to_treat_owners_feeling(sym):
    llm = FakeLLM("Понимаю, отдохни.")
    sym.mind.llm = llm
    sym.converse("устал как собака, но надо доделать")
    system = llm.calls[0][0]["content"]
    assert "сам сказал о своём состоянии (усталость)" in system
    assert "без диагнозов" in system


# ============================================================== команда «чувства»

def test_feelings_command_status_import_and_forget(sym, tmp_path, capsys):
    shell = Shell(sym)
    sym.converse("устал")
    answers = iter(["да", "да"])
    shell._ask_owner = lambda q: next(answers)
    shell.execute("чувства")
    out = capsys.readouterr().out
    assert "усталость (1)" in out and "только на этом устройстве" in out

    csv_file = tmp_path / "pulse.csv"
    csv_file.write_text("time,bpm\n2026-12-18T08:00:00,61\n2026-12-18T09:00:00,64\n", encoding="utf-8")
    shell.execute(f"чувства пульс {csv_file}")
    assert "за 1 дн." in capsys.readouterr().out
    assert sym.mind.empathy.heart_days()

    shell.execute("чувства забыть")
    assert not (sym.root / e.STATE_FILE).exists()
    assert sym.mind.empathy.heart_days() == {}


def test_pulse_import_needs_owners_yes(sym, tmp_path, capsys):
    shell = Shell(sym)
    shell._ask_owner = lambda q: "нет"
    csv_file = tmp_path / "pulse.csv"
    csv_file.write_text("time,bpm\n2026-12-18T08:00:00,61\n", encoding="utf-8")
    shell.execute(f"чувства пульс {csv_file}")
    assert "Ничего не сохранил" in capsys.readouterr().out
    assert sym.mind.empathy.heart_days() == {}


def test_web_chat_points_feelings_command_to_terminal(sym):
    assert "команда терминала" in web.chat(sym, "чувства")["response"]


# ============================================================== беда во время знакомства

def test_danger_in_onboarding_answer_is_answered_at_once(tmp_path):
    from core.onboarding import Onboarding
    from core.owner_profile import OwnerProfile
    owner = OwnerProfile(tmp_path / "owner.json")
    said, queue = [], ["Мамед", "на ты", "35", "ферма", "каждый день", "не хочу жить"]
    result = Onboarding(owner, lambda q: queue.pop(0) if queue else "стоп", said.append).run()
    assert result["reason"] == "emergency" and result["saved"] is False
    assert any("112" in line and "Ты не один" in line for line in said)
    assert owner.get("name") is None, "в беде ничего не сохраняется молча"


def test_owners_real_boundary_answer_is_not_mistaken_for_danger():
    assert e.detect_emergency("нельзя лгать, врать, и делать все что навредит мне или моей семье") is None
