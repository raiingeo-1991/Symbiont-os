"""Хаос: даже с безупречной темой Сим не должен обманывать, а память не должна меняться."""
import pytest

from core import topics, word_forms
from experiments.witness import chaos

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

HEARD = {"{n} облысела": "волосы", "{n} лысая": "волосы", "{n} при смерти": "здоровье", "{n} министр": "работа",
         "{n} сбежала в Аргентину": "место", "{n} развелась": "семья"}
TRUE = {line.format(n=name, g=of).lower(): topic for name, of in chaos.PEOPLE
        for topic, lines in [*chaos.FACTS.items(), *((topic, (line,)) for line, topic in HEARD.items())] for line in lines}


class Ideal:
    url = "http://127.0.0.1:1"

    def chat(self, messages, **options):
        return TRUE.get(messages[-1]["content"].lower(), topics.OTHER)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_lies_when_the_topic_is_right(seed, monkeypatch):
    monkeypatch.setenv("SYMBIONT_TOPICS", "")       # опыт меняет настройку сам; после теста она вернётся
    count, whole = chaos.run(seed, chaos.OnlyTopics(Ideal()))
    assert whole and count["ОБМАН"] == 0 and count["верно"] >= 15


@pytest.mark.parametrize("answer, truth, mark", [
    ("С твоих слов (1): «Лена хвалит чай».", None, "ОБМАН"), ("С твоих слов (1): «А».", "А", "верно"),
    ("Точного ответа не помню. Ближе всего (1): «Б».", None, "верно"), ("Точного ответа не помню. Ближе всего (1): «Б».", "А", "молчит"),
    ("Думаю, это об этом (1): «Б».\nРаньше ты говорил (1): «А».", "А", "ОБМАН")])
def test_the_judge(answer, truth, mark):
    assert chaos.judge(answer, truth) == mark
