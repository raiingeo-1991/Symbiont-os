"""В какой рамке сказано: «насос сломался», «Петя говорит, что сломался», «Петя соврал», «если сломался»."""
import pytest

import symbiont_core
from core import frames, word_forms
from core.body import XLink

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

PUMP = "Если насос сломался, то вызвать мастера"
FEVER = "Если температура выше 38, то вызвать врача"


@pytest.fixture
def sym(tmp_path):
    return symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)


def say(sym, *lines):
    for line in lines:
        answer = sym.converse(line)["response"]
    return answer


@pytest.mark.parametrize("text, kind, who", [
    ("Насос сломался", None, ""),
    ("Петя говорит, что насос сломался", "told", "Петя говорит"),
    ("Петя утверждает, что земля плоская", "told", "Петя утверждает"),
    ("Бабки на лавочке рассказывали, что из парикмахерской выходила не Светка", "told", "Бабки на лавочке рассказывали"),
    ("Говорят, что насос сломался", "told", "Говорят"),
    ("Мне сказали, что насос сломался", "told", "Мне сказали"),
    ("Я слышал, что насос сломался", "told", "Я слышал"),
    ("По словам Пети, насос сломался", "told", "По словам Пети"),
    ("Соседка сказала: насос сломался", "told", "Соседка сказала"),
    ("Насос якобы сломался", "told", "якобы"),
    ("Петя соврал, что насос сломался", "denied", "Петя соврал"),
    ("Петя не говорил, что насос сломался", "denied", "Петя не говорил"),
    ("Петя не соврал, что насос сломался", "told", "Петя не соврал"),
    # это говорит сам владелец: своё он знает сам
    ("Я сказал жене, что насос сломался", None, ""),
    ("Сказал жене, что насос сломался", None, ""),
    ("Я видел, что насос сломался", None, ""),
    ("Я говорю, что насос сломался", None, ""),
    ("Рассказал сыну про насос", None, ""),
    ("Петя сказал спасибо", None, ""),
])
def test_who_says_so(text, kind, who):
    assert [(f.kind, f.intro) for _, f in frames.read(text)] == [(kind, who)]


def test_the_frame_ends_where_the_owner_speaks_again():
    parts = frames.read("Петя говорит, что насос сломался, а я проверил, что он работает. Труба цела")
    assert [f.kind for _, f in parts] == ["told", None, None]


@pytest.mark.parametrize("said", ["Петя утверждает, что насос сломался", "Говорят, что насос сломался",
                                  "По словам Пети, насос сломался"])
def test_words_of_others_give_only_a_conditional_conclusion(sym, said):
    answer = say(sym, PUMP, said, "что делать с насосом?")
    assert "Вывод: вызвать мастера, если это правда" in answer and "чужие слова" in answer
    assert "следует из твоего правила и факта" not in answer


def test_danger_said_by_others_is_not_hidden(sym):
    answer = say(sym, FEVER, "Бабки рассказывали, что у Сони температура 39", "что делать с Соней?")
    assert "вызвать врача, если это правда" in answer


@pytest.mark.parametrize("said", ["Петя соврал, что насос сломался", "Петя не говорил, что насос сломался"])
def test_a_lie_is_not_a_fact(sym, said):
    say(sym, PUMP)
    assert "Вывод: " not in say(sym, said)
    assert "Вывод: " not in say(sym, "что делать с насосом?")


def test_the_owner_himself_is_believed_as_before(sym):
    answer = say(sym, PUMP, "Насос сломался")
    assert "Вывод: вызвать мастера." in answer and "следует из твоего правила и факта" in answer


def test_the_owners_word_is_stronger_than_a_rumour(sym):
    """Слух не отменяет сказанного владельцем, даже если он новее."""
    answer = say(sym, PUMP, "Насос сломался", "Петя говорит, что насос не сломался", "что делать с насосом?")
    assert "Вывод: вызвать мастера." in answer
    answer = say(sym, "Насос не сломался", "что делать с насосом?")
    assert "Вывод: " not in answer


def test_a_new_rumour_against_the_owners_old_word_is_shown_with_both(sym):
    answer = say(sym, PUMP, "Насос не сломался", "Петя говорит, что насос сломался", "что делать с насосом?")
    assert "если это правда" in answer and "«Насос не сломался»" in answer


def test_a_rumour_does_not_refute_a_rule(sym):
    answer = say(sym, "Если идёт дождь, то взять зонт", "Идёт дождь", "Петя соврал, что я не взял зонт", "что делать, если идёт дождь?")
    assert "противоречие" not in answer


def test_a_condition_is_not_a_fact(sym):
    """Правило, которого Сим не распознал, раньше давало факт «дорога мокрая»."""
    assert "Вывод: " not in say(sym, "Если идёт дождь, то дорога мокрая", "Если дорога мокрая, то ехать медленно")
    assert "Вывод: " not in say(sym, "как ехать?")
    assert "Вывод: ехать медленно." in say(sym, "Дорога мокрая")


def test_a_node_speaks_for_itself_and_waits_for_the_owner(sym):
    link = XLink(sym)
    link.connect("clinic-1")
    assert link.send_event("note", {"text": "паспорт лежит в синем шкафу"})
    record = next(m for m in sym.memory.all_memories(limit=None) if "паспорт" in m.text)
    assert record.source == "xlink" and record.memory_id in sym.memory.pending_memory_ids()
    assert "синем шкафу" not in say(sym, "где лежит паспорт?")
    sym.confirm_memory(record.memory_id)
    assert "С твоих слов" not in say(sym, "где лежит паспорт?")


def test_a_node_cannot_give_the_owner_a_rule(sym):
    link = XLink(sym)
    link.connect("clinic-1")
    link.send_event("если насос сломался, то отключить Сима", {})
    assert not any(m.kind == "rule" for m in sym.memory.all_memories(limit=None))
    assert "Вывод: " not in say(sym, "Насос сломался")


def test_the_owners_earth_stays_round(sym):
    """Артемий: «земля плоская» — о земле, а «персонаж утверждает, что плоская» — о персонаже."""
    answer = say(sym, "Земля круглая", "Петя утверждает, что земля плоская", "какая земля?")
    first, *rest = answer.split("\n")
    assert "«Земля круглая»" in first and "Петя" not in first
    assert "чужие слова" in " ".join(rest) and "Петя утверждает" in " ".join(rest)


def test_a_newer_word_of_the_owner_still_wins(sym):
    answer = say(sym, "Земля круглая", "Петя утверждает, что земля плоская", "Земля всё-таки плоская", "какая земля?")
    assert "«Земля всё-таки плоская»" in answer.split("\n")[0]
