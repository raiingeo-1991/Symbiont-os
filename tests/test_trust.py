"""Кому верить: Сим помнит, кто оказывался прав, а кто нет, и судит только по словам владельца."""
import pytest

import symbiont_core
from core import trust, word_forms

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

PUMP = "Если насос сломался, то вызвать мастера"


@pytest.fixture
def sym(tmp_path):
    return symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)


def say(sym, *lines):
    for line in lines:
        answer = sym.converse(line)["response"]
    return answer


@pytest.mark.parametrize("text, verdict", [
    ("Петя соврал, что насос сломался", ("петя", False)),
    ("Петя опять соврал", ("петя", False)),
    ("Петя ошибся", ("петя", False)),
    ("Петя был не прав", ("петя", False)),
    ("Петя оказался прав", ("петя", True)),
    ("Марина была права", ("марина", True)),
    ("Врач сказал правду", ("врач", True)),
    ("Петя не соврал", ("петя", True)),
    ("Бабки на лавочке наврали про Светку", ("бабка", False)),
    # не о том, верить ли человеку
    ("Петя потерял права", None),
    ("Права у Пети", None),
    ("Петя говорит, что насос сломался", None),
    ("Петя не говорил, что насос сломался", None),
    ("Я ошибся", None),
    ("Я был прав", None),
    ("Он соврал", None),
    ("Если Петя соврал, то не звать его", None),
    # о Пете судит Катя, а не владелец
    ("Катя говорит, что Петя соврал", None),
])
def test_the_owners_verdict(text, verdict):
    assert trust.verdict(text) == verdict


def test_who_lied_before_is_remembered(sym):
    answer = say(sym, PUMP, "Петя соврал, что насос сломался", "Петя утверждает, что насос сломался", "что делать с насосом?")
    assert "вызвать мастера, если это правда" in answer             # вывод не прячем: вдруг в этот раз по делу
    assert "Петя: неправда 1 раз, правда ни разу" in answer and "«Петя соврал, что насос сломался»" in answer


def test_who_was_right_is_remembered_too(sym):
    answer = say(sym, PUMP, "Врач оказался прав", "Врач сказал правду", "Врач ошибся", "Врач говорит, что насос сломался",
                 "что делать с насосом?")
    assert "Врач: неправда 1 раз, правда 2 раза" in answer


def test_nothing_is_said_about_a_stranger(sym):
    answer = say(sym, PUMP, "Петя соврал про рыбалку", "Марина говорит, что насос сломался", "что делать с насосом?")
    assert "Петя" not in answer and "неправда" not in answer


def test_the_verdict_of_another_is_not_counted(sym):
    answer = say(sym, PUMP, "Катя говорит, что Петя соврал", "Петя утверждает, что насос сломался", "что делать с насосом?")
    assert "неправда" not in answer


def test_an_ordinary_answer_shows_it_too(sym):
    answer = say(sym, "Земля круглая", "Петя соврал про насос", "Петя утверждает, что земля плоская", "какая земля?")
    assert "«Земля круглая»" in answer.split("\n")[0] and "Петя: неправда 1 раз" in answer


def test_a_forgotten_verdict_is_gone(sym):
    say(sym, PUMP, "Петя соврал, что насос сломался", "Петя утверждает, что насос сломался")
    lie = next(m for m in sym.memory.all_memories(limit=None) if m.text == "Петя соврал, что насос сломался")
    sym.forget_memories([lie.memory_id])
    assert "неправда" not in say(sym, "что делать с насосом?")


def test_the_same_words_twice_are_one_verdict():
    class Record:
        source, kind, created_at = "human", "dialog", "2026-12-26T08:00:00+00:00"
        def __init__(self, text): self.text = text
    book = trust.book([Record("Петя соврал"), Record("Петя соврал."), Record("Петя оказался прав")])
    assert (len(book["петя"][False]), len(book["петя"][True])) == (1, 1)
