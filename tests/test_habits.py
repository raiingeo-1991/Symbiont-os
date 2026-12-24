"""Закономерности: что бывает после чего. Сим замечает, спрашивает один раз и слушается ответа."""

import datetime
import json
import random
import uuid

import pytest

from core import habits, word_forms
from core.habits import QUESTION, Habits, find
from pgi.sandbox import habits as polygon
from pgi.sandbox import habits_story as story
from pgi.sandbox import life

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
NOW = datetime.datetime.now(datetime.timezone.utc)
COFFEE, SLEEP = "Выпил вечером кофе", "Почти не спал, ворочался"
DAYS = ("Купил хлеб и сыр", "Погода туманная", "Звонил Костя", "Сварил борщ", "Чинил забор", "Мыл посуду")


def past(days, *, again=6, every=9):
    """Рассказы за столько дней: кофе вечером, утром плохой сон, а вокруг будни."""
    rng = random.Random(3)
    out = []
    for ago in range(days, 1, -1):
        day = NOW - datetime.timedelta(days=ago)
        for hour in (3, 9, 13):
            out.append((day + datetime.timedelta(hours=hour, minutes=rng.randint(0, 50)), rng.choice(DAYS)))
        if ago % every == 2 and again:
            again -= 1
            out += [(day + datetime.timedelta(hours=1), COFFEE), (day + datetime.timedelta(hours=12), SLEEP)]
    return sorted(out)


def told(sym, said):
    with sym.memory.lock:
        sym.memory.db.executemany("INSERT INTO conversations (message_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                                  [(uuid.uuid4().hex, "human", text, at.isoformat()) for at, text in said])
        sym.memory.db.commit()


def hours_ago(hours):
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)


@pytest.fixture
def sym(tmp_path):
    import symbiont_core  # noqa: F401
    sym = life._open(tmp_path / "sim", False)
    told(sym, past(60))
    yield sym
    sym.close()


def ask(sym, text):
    return sym.converse(text)["response"]


# ------------------------------------------------------------------ что считается закономерностью

def test_two_things_a_night_apart_are_connected():
    found = find(past(60))
    assert [habit.cause for habit in found] == ["кофе"]         # а не «выпил»: дело в кофе
    assert {found[0].effect, *found[0].also} == {"спасть", "ворочаться"}
    assert (found[0].times, found[0].followed, found[0].hours) == (6, 6, 24)
    assert found[0].examples[0] == [COFFEE, SLEEP]


def test_three_times_is_not_enough():
    assert find(past(60, again=3)) == [] == find([])


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_neighbours_by_period_clock_or_weekday_are_not_causes(seed):
    """Ремонт и экзамен шли в одни недели, сериал и книга — всегда вечером: одно не из-за другого."""
    start = datetime.datetime(2026, 1, 5, tzinfo=datetime.timezone.utc)
    said = [(start + datetime.timedelta(days=event.day - 1, seconds=event.at), event.text)
            for event in polygon.plan(180, seed, times=14)]
    causes = {text for *_, causes, _ in story.TRUE for text in causes}
    found = find(said)
    assert len(found) >= 6
    for habit in found:
        assert habit.weekday or any(first in causes for first, _ in habit.examples), habit


# ------------------------------------------------------------------ кто есть кто

def howls(*names):
    """Шесть плохих ночей после того, как выл пёс. Владелец называет его то так, то этак."""
    out = past(60, again=0)
    for number, ago in enumerate(range(56, 2, -9)):
        day = NOW - datetime.timedelta(days=ago)
        out += [(day + datetime.timedelta(hours=1), names[number % len(names)]), (day + datetime.timedelta(hours=12), SLEEP)]
    return sorted(out)


@pytest.fixture
def quiet(tmp_path):
    import symbiont_core  # noqa: F401
    sym = life._open(tmp_path / "sim", False)
    yield sym
    sym.close()


def test_a_dog_and_its_name_are_one(quiet):
    told(quiet, howls("Рекс выл", "Собака выла"))
    assert quiet.mind.habits.look() == []                       # по три раза каждый: этого мало
    ask(quiet, "Собаку зовут Рекс")
    found, = quiet.mind.habits.look()
    assert found.cause.startswith("пес") and found.times == 6
    assert {quiet.memory.said_text(cause) for cause, _ in found.examples} == {"Рекс выл", "Собака выла"}


def test_a_namesake_stays_apart(quiet):
    told(quiet, howls("Сосед Рекс выл", "Собака выла"))
    ask(quiet, "Собаку зовут Рекс")
    assert quiet.mind.habits.look() == []


def test_learning_the_name_does_not_bring_the_question_back(quiet):
    told(quiet, howls("Рекс выл"))
    habit, = quiet.mind.habits.look()
    assert habit.cause.startswith("рекс")
    quiet.mind.habits.decide(1, remind=False)
    ask(quiet, "Собаку зовут Рекс")
    assert quiet.mind.habits.look() == [] and list(quiet.mind.habits.answers.values()) == ["нет"]
    habit, = quiet.mind.habits.found
    assert habit.cause.startswith("пес")


# ------------------------------------------------------------------ разговор об этом

def test_asks_at_the_right_moment_and_reminds_after_yes(sym):
    sym.mind.habits.look()
    assert "Замечаю" not in ask(sym, COFFEE)                    # ещё рано: следствия не было
    told(sym, [(hours_ago(10), COFFEE)])
    answer = ask(sym, "Не спал до трёх")
    assert answer.endswith(QUESTION) and f"после «{COFFEE}» за сутки часто «{SLEEP}»: 6 раз из 6" in answer
    assert ask(sym, "да") == "Хорошо, напомню. Передумаешь — команда «закономерности»."
    assert ask(sym, "Сварил себе кофе") == f"Запомнил.\n\nПомню: после этого за сутки часто «{SLEEP}»: 6 раз из 6."
    assert ask(sym, "Опять пил кофе") == "Запомнил."            # один раз в день
    assert "Замечаю" not in ask(sym, "Почти не спал")           # и больше не спрашивает


@pytest.mark.parametrize("reply", ["нет", "Сварил борщ"])
def test_no_or_silence_means_no_reminders(sym, reply):
    sym.mind.habits.look()
    told(sym, [(hours_ago(10), COFFEE)])
    assert QUESTION in ask(sym, "Не спал до трёх")
    assert ("не заговорю" in ask(sym, reply)) == (reply == "нет")
    assert ask(sym, "да") != "Хорошо, напомню. Передумаешь — команда «закономерности»."      # запоздалое «да»
    for text in ("Сварил себе кофе", "Почти не спал"):
        assert ask(sym, text) == "Запомнил."


def test_why_gets_an_honest_guess(sym):
    sym.mind.habits.look()
    answer = ask(sym, "почему я плохо спал?")
    assert "Наверняка не скажу, но замечаю: после «Выпил вечером кофе»" in answer and "совпадение" in answer
    assert "замечаю" not in ask(sym, "когда я плохо спал?")


def test_the_model_sees_it_as_a_guess_and_yes_does_not_reach_it(sym):
    class Model:
        name, seen = "модель", []

        def is_available(self):
            return True

        def chat(self, messages, **_):
            self.seen.append(messages[0]["content"])
            return "Ответ модели."

    sym.mind.habits.look()
    sym.mind.llm = Model()
    told(sym, [(hours_ago(10), COFFEE)])
    answer = ask(sym, "Не спал до трёх")
    assert answer.startswith("Ответ модели.") and answer.endswith(QUESTION)
    assert "может быть совпадением; не называй это причиной" in Model.seen[-1] and "6 раз из 6" in Model.seen[-1]
    asked = len(Model.seen)
    assert ask(sym, "нет").startswith("Понял") and len(Model.seen) == asked
    ask(sym, "Сварил себе кофе")
    assert "Замечено в его рассказах" not in Model.seen[-1]     # просил не говорить об этом
    sym.mind.habits.decide(1, remind=True)
    assert ask(sym, "почему я плохо спал?") == "Ответ модели." and "6 раз из 6" in Model.seen[-1]


# ------------------------------------------------------------------ что остаётся и что решает владелец

def test_the_file_holds_no_words_of_the_owner_and_survives_a_restart(sym):
    sym.mind.habits.look()
    told(sym, [(hours_ago(10), COFFEE)])
    ask(sym, "Не спал до трёх")
    ask(sym, "да")
    saved = sym.mind.habits.path.read_text(encoding="utf-8")
    assert COFFEE not in saved and "ворочался" not in saved and json.loads(saved)["answers"]
    again = Habits(sym.memory)
    assert [answer for _, answer in again.listed()] == ["да"]
    assert again.look() == [] and [answer for _, answer in again.listed()] == ["да"]
    sym.mind.habits.path.write_text("{битый", encoding="utf-8")
    assert Habits(sym.memory).listed() == []


def test_the_owner_decides_by_command(sym, capsys):
    from ui.shell import Shell
    shell = Shell(sym)
    shell.execute("закономерности")
    assert f"1. после «{COFFEE}» за сутки часто «{SLEEP}»" in capsys.readouterr().out
    shell.execute("закономерности да 1")
    assert "Хорошо, напомню" in capsys.readouterr().out and "Помню: после этого" in ask(sym, "Сварил себе кофе")
    shell.execute("закономерности нет 1")
    shell.execute("закономерности")
    assert "(молчу)" in capsys.readouterr().out and ask(sym, "Опять кофе") == "Запомнил."
    shell.execute("закономерности нет 7")
    assert "Такого номера нет" in capsys.readouterr().out


def test_the_night_review_tells_what_is_new_once(sym):
    sym.converse("Сварил борщ")
    assert "Замечаю (может быть, совпадение):\n• после «Выпил вечером кофе»" in sym.night_worker.run()
    listed = sym.mind.habits.listed()[0][0]
    sym.mind.habits.decide(1, remind=False)
    assert sym.mind.habits.look() == [] and sym.mind.habits.listed()[0][0].key == listed.key


def test_counts_in_the_background_once_a_day(sym):
    mine = sym.mind.habits
    mine.wake()
    assert mine.stop() and [habit.cause for habit in mine.found] == ["кофе"]
    thread = mine._thread
    mine.wake()
    assert mine._thread is thread


def test_a_new_symbiont_starts_nothing(tmp_path):
    sym = life._open(tmp_path / "new", False)
    sym.converse(COFFEE)
    sym.mind.habits.wake()
    assert sym.mind.habits._thread is None and not sym.mind.habits.path.exists()
    sym.close()


def test_a_breakdown_never_stops_the_conversation(sym, monkeypatch):
    monkeypatch.setattr(sym.mind.habits, "remark", lambda *_: 1 / 0)
    assert ask(sym, "Сварил борщ") == "Запомнил."


def test_without_the_dictionary_it_is_silent(monkeypatch):
    monkeypatch.setattr(word_forms, "available", lambda: False)
    assert habits.concepts(COFFEE) == set() and find(past(60)) == []


# ------------------------------------------------------------------ полигон

def test_the_polygon(tmp_path):
    result = life.live(polygon.plan(70, seed=2, times=9), tmp_path / "sim", truth=polygon.pair_of)
    assert result["faults"] == [] and result["journal"]["ok"]
    assert result["noticed"] and all(item["real"] for item in result["noticed"])
    pairs = [polygon.pair_of(item["line"]) for item in result["noticed"]]
    assert len(pairs) == len(set(pairs))                        # об одном второй раз не спрашивает
    assert f"Сим заметил {len(pairs)}, ложных 0" in polygon.report_ru(result)
