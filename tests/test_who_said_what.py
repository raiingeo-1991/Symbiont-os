"""Модель всегда видит, чьи это слова: «я делаю обход» сказал владелец, а не она."""

import re

import pytest

from core import talk
from pgi.sandbox import life

SAID = ("я щас делаю обход на работе", "мне врач сказал бросить кофе", "надо мне забрать справку")


class Model:
    """Стоит на месте модели и запоминает всё, что ей показали."""

    name = model = "проверка"
    can_think, last_problem = False, None

    def __init__(self):
        self.seen = []

    def is_available(self):
        return True

    def chat(self, messages, **options):
        self.seen.append("\n".join(message["content"] for message in messages))
        return "Понял."


@pytest.fixture
def sym(tmp_path):
    import symbiont_core  # noqa: F401
    sym = life._open(tmp_path / "sim", False)
    for text in SAID:
        sym.converse(text)
    sym.remember_heard("я завтра продам гараж")
    sym.mind.llm = Model()
    yield sym
    sym.close()


def lines_with(prompt, text):
    return [line for line in prompt.splitlines() if text in line]


def test_a_memory_is_never_shown_without_its_speaker(sym):
    sym.converse("что мне сказал врач про гараж?")
    prompt = sym.mind.llm.seen[-1]
    assert talk.WHOSE_WORDS in prompt
    records = [line for line in prompt.splitlines() if line.startswith("• [")]
    assert records and all(re.search(r"\] (владелец|услышано): «", line) for line in records)
    assert lines_with(prompt, "услышано: «я завтра продам гараж»")
    assert "Оператор" not in prompt         # человек в подсказке назван одним словом


def test_the_night_review_names_who_did_it(sym):
    report = sym.night_worker.run()
    prompt = sym.mind.llm.seen[-1]
    assert talk.WHOSE_WORDS in prompt and "Не пиши «я», «ты»" in prompt
    for text in SAID:
        assert all(f"владелец: «{text}»" in line for line in lines_with(prompt, text)) and lines_with(prompt, text)
    # Сам владелец читает разбор без подписей: он и так знает, что это его слова.
    assert f"• {SAID[0]}" in report and "владелец: «" not in report


def test_a_hint_on_its_own_initiative_knows_whose_memory_it_is(sym):
    sym.mind.think_proactive()
    prompt = sym.mind.llm.seen[-1]
    assert talk.WHOSE_WORDS in prompt and "мою память" not in prompt


def test_own_replies_are_not_the_owners_habits(sym):
    assert "запомнил" not in [word for word, _ in sym.mind.notice_words(min_count=2)]


@pytest.mark.parametrize("source,name", [
    ("human", "владелец"), ("night_worker", "владелец"), ("mic", "услышано"), ("symbiont", "Симбионт"), ("", "запись")])
def test_who_said(source, name):
    class Record:
        text = "я\nпришёл"
    Record.source = source
    assert talk.signed(Record) == f"{name}: «я пришёл»"
