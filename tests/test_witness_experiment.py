"""Свидетелю не верят на слово: чего нет во фразе, того он сказать не мог."""
import json

import pytest

from core import word_forms
from experiments.witness import try_model as witness

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
PHRASE = "Петя соврал, что насос сломался"
GOOD = {"о_ком": "насос", "тема": "поломка", "рамка": "ложь", "кто_сказал": "Петя", "цитата": "насос сломался"}


def test_a_good_note_is_taken_even_with_talk_around():
    note, problem = witness.read("Вот:\n```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```", PHRASE)
    assert not problem and witness.grade(note, "насос", "поломка", "ложь", "петя") == []


@pytest.mark.parametrize("change", [{"цитата": "насос сгорел"}, {"о_ком": "труба"}, {"кто_сказал": "Вася"},
                                    {"рамка": "сомнение"}, {"цитата": ""}])
def test_what_was_not_said_is_refused(change):
    note, problem = witness.read(json.dumps({**GOOD, **change}, ensure_ascii=False), PHRASE)
    assert note is None and problem


@pytest.mark.parametrize("answer", [None, "", "не знаю", "[1, 2]", "{плохо", '{"о_ком": "насос"}'])
def test_garbage_is_refused(answer):
    assert witness.read(answer, PHRASE)[0] is None
