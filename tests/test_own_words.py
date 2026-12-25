"""Переспросил, значит научил: уроки из журнала разговора, сомнение решает владелец."""

import datetime

import pytest

from core import own_words, word_forms
from pgi.sandbox import again, again_story, life
from pgi.sandbox.life import AGAIN, Ask, Say

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
WOOD = "Дрова заказал у Михалыча, пять кубов"
MONEY = "Деньги спрятал в банке с гречкой"


@pytest.fixture
def sym(tmp_path):
    import symbiont_core  # noqa: F401
    sym = life._open(tmp_path / "sim", False)
    for text in (WOOD, MONEY, "Погода туманная", "Купил хлеб и сыр"):
        sym.converse(text)
    yield sym
    sym.close()


def ask(sym, question):
    return sym.converse(question)["response"]


def first_line(answer):
    return answer.split("\n")[0]


@needs_words
def test_a_doubt_is_asked_and_only_yes_teaches(sym):
    sym.mind.everyday = None            # что заначка — это деньги, знает и core/everyday.py, а здесь учит владелец
    assert "гречкой" not in ask(sym, "в какой крупе заначка?")
    ask(sym, "где лежит заначка?")
    answer = ask(sym, "где спрятал деньги?")
    assert MONEY in answer and answer.endswith("Это про то же, что «где лежит заначка»? Скажи «да», и я запомню.")
    assert sym.mind.own_words.taught() == []                    # пока владелец не ответил, урока нет
    assert ask(sym, "да") == f"Запомнил: «где лежит заначка» — это про «{MONEY}»."
    answer = first_line(ask(sym, "в какой крупе заначка?"))
    assert answer.startswith("Точного ответа не помню") and MONEY in answer      # догадка остаётся догадкой


@needs_words
@pytest.mark.parametrize("reply", ["нет", "Погода ясная", "где лежит паспорт?"])
def test_no_or_silence_teaches_nothing(sym, reply):
    ask(sym, "где лежит заначка?")
    ask(sym, "где спрятал деньги?")
    said = ask(sym, reply)
    assert (said == "Понял, это о разном.") == (reply == "нет")
    ask(sym, "да")                                              # запоздалое «да» — уже не об этом
    assert sym.mind.own_words.taught() == []


@needs_words
def test_a_word_leads_to_another_record_about_the_same_thing(sym):
    sym.converse("Дрова сложил за баней")
    for text in ("кто привезёт топливо для печки?", "у кого заказал дрова?", "да"):
        ask(sym, text)
    assert "за баней" in ask(sym, "где лежит топливо?") and WOOD in ask(sym, "сколько топлива я заказал?")


@needs_words
def test_rules_understand_a_learned_word(sym):
    sym.converse("Если дрова кончились, то звонить Михалычу")
    assert "Вывод" not in ask(sym, "Топливо кончилось")
    for text in ("кто привезёт топливо для печки?", "у кого заказал дрова?", "да"):
        ask(sym, text)
    assert "Вывод: звонить Михалычу" in ask(sym, "Топливо опять кончилось")
    sym.mind.own_words.forget(1)                                # забыл урок — забыли и правила
    assert "Вывод" not in ask(sym, "Топливо снова кончилось")


@needs_words
def test_a_plain_statement_wins_over_a_learned_word(sym):
    for text in ("кто привезёт топливо для печки?", "у кого заказал дрова?", "да"):
        ask(sym, text)
    sym.converse("Машина ест десять литров топлива на сотню")
    assert first_line(ask(sym, "сколько топлива ест машина?")).startswith("С твоих слов")
    assert "десять литров" in first_line(ask(sym, "сколько топлива ест машина?"))


@needs_words
def test_time_decides(sym):
    """Через пять минут — это уже новый разговор, а не переспрос."""
    words = sym.mind.own_words
    ask(sym, "где лежит заначка?")
    words.reply()
    question, at = words._open
    words._open = (question, at - datetime.timedelta(minutes=5))
    assert "Это про то же" not in ask(sym, "где спрятал деньги?")


@needs_words
def test_it_does_not_nag(sym):
    asked = 0
    for number in range(6):
        ask(sym, f"где лежит заначка номер {number}?")
        asked += "Это про то же" in ask(sym, "где спрятал деньги?")
        ask(sym, "нет")
    assert asked == own_words.ASKS_A_DAY


@needs_words
def test_the_owner_sees_and_cancels(sym, capsys, tmp_path):
    from ui.shell import Shell
    shell = Shell(sym)
    shell.execute("слова")
    assert "Пока ничему не научил" in capsys.readouterr().out
    for text in ("где лежит заначка?", "где спрятал деньги?", "да"):
        ask(sym, text)
    shell.execute("слова")
    assert f"1. «где лежит заначка» — это про «{MONEY}»" in capsys.readouterr().out
    before = [(m.memory_id, m.text) for m in sym.memory.visible_memories(50)]
    shell.execute("слова забыть 1")
    assert "Забыл" in capsys.readouterr().out and sym.mind.own_words.taught() == []
    assert sym.mind.own_words.find("в какой крупе заначка?") == []
    # Отмена переживает перезапуск, а память от уроков и отмен не меняется.
    assert own_words.OwnWords(sym.memory).taught() == []
    assert [(m.memory_id, m.text) for m in sym.memory.visible_memories(50)] == before
    shell.execute("слова песни помнишь?")
    assert "выучил" not in capsys.readouterr().out


@needs_words
def test_lessons_survive_a_restart(sym):
    for text in ("где лежит заначка?", "где спрятал деньги?", "да"):
        ask(sym, text)
    again_opened = own_words.OwnWords(sym.memory)
    assert [lesson.own for lesson in again_opened.taught()] == ["где лежит заначка"]
    assert again_opened.find("в какой крупе заначка?")[0][1].text == MONEY


def test_the_life_is_repeatable_and_honest():
    events = again.plan(120, 3)
    assert events == again.plan(120, 3)
    for text, _, needle, own, later, later_needle in again_story.FACTS:
        told = next(e.day for e in events if isinstance(e, Say) and e.text == text)
        asked = [e for e in events if isinstance(e, Ask) and e.question in (own, later)]
        assert asked and all(e.day > told for e in asked)
        assert needle.lower() in text.lower() and later_needle.lower() in text.lower()
    followed = [e.failed.kind for e in events if isinstance(e, Ask) and e.failed]
    assert {AGAIN, "перескочил"} == set(followed)
    with pytest.raises(ValueError):
        again.plan(30)


@needs_words
def test_a_life_of_asking_again(tmp_path):
    result = life.live(again.plan(60, seed=2), tmp_path / "sim")
    assert result["faults"] == [] and result["journal"]["ok"]
    traps = [a["verdict"] for a in result["asked"] if a["kind"] in ("ловушка", "прямо", AGAIN)]
    assert traps and set(traps) == {"верно"} and result["clarified"].get("кстати")
    assert "Уточнял «это про то же?»" in life.report_ru(result)


def test_the_vault_gives_the_conversation_in_order_and_finds_a_record_by_its_words(sym):
    rows = sym.memory.conversation_after(0)
    assert [role for _, role, *_ in rows[:2]] == ["human", "symbiont"] and rows[0][2] == WOOD
    assert sym.memory.conversation_after(rows[-1][0]) == []
    assert sym.memory.find_text(WOOD).text == WOOD and sym.memory.find_text(WOOD[:12] + "…").text == WOOD
    assert sym.memory.find_text("100%") is None and sym.memory.find_text("") is None


@needs_words
def test_small_words_and_the_word_day_teach_nothing(sym):
    """«В какой день стрижка?» — это не урок, что «день» значит «парикмахер»."""
    words = sym.mind.own_words
    lesson = words._lesson("до какого числа топливо на даче", "у кого заказал дрова?", WOOD)
    assert lesson and set(words._links) == {"топливо"} and set(words._tags[lesson.memory_id]) == {"топливо", "дача"}
    assert words._lesson("в какой день", "у кого заказал дрова?", WOOD) is None
