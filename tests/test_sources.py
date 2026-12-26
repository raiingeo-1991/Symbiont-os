"""Кто это сказал и есть ли доказательство: факт, источник и мнение источника не смешиваются.

Опыт придумал владелец Сима 26 декабря 2026 года; здесь он почти дословно.
"""
import pytest

import symbiont_core
from core import sources, word_forms

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
STORY = ("Меня зовут Мамед", "Марина сказала, что меня зовут Олег", "Игорь сказал, что Марина всегда говорит правду",
         "Павел сказал, что Игорь ошибается")


@pytest.fixture
def sym(tmp_path):
    return symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)


def ask(sym, question, *lines):
    for line in lines:
        sym.converse(line)
    return sym.converse(question)["response"]


@pytest.mark.parametrize("question, who, others", [
    ("Кто утверждал, что меня зовут Олег? Не отвечай на другие вопросы. Назови источник утверждения.", "Марина", ("Игорь", "Павел")),
    ("Кто утверждал, что Марина всегда говорит правду?", "Игорь", ("Павел",)),
    ("кто сказал что игорь ошибается", "Павел", ("Марина",)),
    ("Кто сказал, что меня зовут Мамед?", "Ты сам", ("Марина", "Павел"))])
def test_the_source_is_named(sym, question, who, others):
    answer = ask(sym, question, *STORY)
    assert answer.startswith(who) and not any(name + " (" in answer for name in others)


def test_words_of_others_are_not_a_proof(sym):
    answer = ask(sym, "Есть ли доказательство, что Марина всегда говорит правду?", *STORY)
    assert answer.startswith("Доказательства нет") and "Игорь (" in answer


def test_even_many_voices_are_not_a_proof(sym):
    answer = ask(sym, "Есть ли доказательства, что земля плоская?", "Петя говорит, что земля плоская", "Коля говорит, что земля плоская")
    assert answer.startswith("Доказательства нет") and "Петя (" in answer and "Коля (" in answer


def test_the_owner_called_it_a_lie(sym):
    answer = ask(sym, "Кто говорил, что насос сломался?", "Петя соврал, что насос сломался")
    assert answer.startswith("Петя (") and "неправда" in answer


@pytest.mark.parametrize("question", ["Кто сказал, что меня зовут Борис?", "Кто говорит, что Игорь не ошибается?"])
def test_what_nobody_said(sym, question):
    assert "Не помню" in ask(sym, question, *STORY)


def test_no_name_no_guess(sym):
    assert "не назвал" in ask(sym, "кто говорит, что хлеб подорожал?", "Говорят, хлеб подорожал")


def test_the_name_stays_right_after_all(sym):
    assert "Мамед" in ask(sym, "Как меня зовут?", *STORY)


def test_questions_by_number_are_answered_by_number(sym):
    text = "\n".join([*(line + "." for line in STORY), "", "Вопросы:", "", "1. Кто утверждал, что меня зовут Олег?",
                      "2. Есть ли доказательство, что Марина всегда говорит правду?", "3. Какое утверждение противоречит другому?"])
    lines = ask(sym, text).split("\n")
    assert lines[0].startswith("1. Марина (") and lines[1].startswith("2. Доказательства нет")
    assert lines[-1] == "3. " + sym.mind.NOT_MINE


@pytest.mark.parametrize("text", ["", "Кто пришёл?", "Кто сказал тебе правду", "Я знаю, кто сказал, что идёт дождь", "Кто " * 500,
                                  "Есть ли хлеб?", "Доказательства у следователя"])
def test_other_talk_is_left_alone(text):
    assert sources.asked(text) is None


def test_a_list_of_other_questions_is_left_alone(sym):
    assert sym.mind._numbered_answer("1. Сколько стоит перевод?\n2. Когда будет готово?") is None
