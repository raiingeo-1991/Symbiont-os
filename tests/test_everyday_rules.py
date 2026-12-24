"""Правила домашнего языка: «если Соня болеет» и «Соня заболела», «38 и 5», «160 на 90»."""

import pytest

from core import word_forms
from core.local_reasoning import spoken_numbers

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


@needs_words
@pytest.mark.parametrize("said,meant", [
    ("температура 38 и 5", "температура 38.5"),
    ("Температура 36 и 6, вчера была 37 и 2.", "Температура 36.6, вчера была 37.2."),
    ("температура тридцать восемь и пять", "температура 38.5"),
    ("38 с половиной градусов", "38.5 градусов"),
    ("Давление сегодня 160 на 90", "Давление сегодня 160"),
    ("давление 160/90", "давление 160"),
])
def test_numbers_as_people_say_them(said, meant):
    assert spoken_numbers(said) == meant


@pytest.mark.parametrize("text", [
    "температура 39 и 2 дня держится", "38 и 5 дней кашель, температура", "купил 38 и 5 яблок", "Стол 120 на 60",
    "температура 38.5", "температура 38,5"])
def test_other_numbers_are_left_alone(text):
    assert spoken_numbers(text) == text


@pytest.fixture
def sym(tmp_path):
    import symbiont_core
    sym = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    yield sym
    sym.close()


BATH = "если Соня болеет, отменить бассейн"
FEVER = "если температура выше 38, вызывать врача"
PRESSURE = "если давление выше 150, пить таблетку"
CALL = "если Костя звонит, говорить что я на работе"


@needs_words
@pytest.mark.parametrize("rule,fact,fires", [
    (BATH, "Соня заболела", True), (BATH, "Соня выздоровела", False), (BATH, "Соня не болеет", False),
    (BATH, "Костя заболел", False),
    (FEVER, "У Сони температура 38 и 5.", True), (FEVER, "2 дня температура 39", True),
    (FEVER, "Температура 37 и 5", False), (FEVER, "39 дней без отпуска", False),
    (PRESSURE, "Давление сегодня 160 на 90", True), (PRESSURE, "Давление 130 на 80", False),
    (CALL, "Костя позвонил", True), (CALL, "Костя не позвонил", False),
    ("когда заканчивается корм, заказать в Лапке", "Корм закончился", True),
    ("если тёща приезжает, прятать сигареты", "Тёща уехала домой", False),
])
def test_a_rule_fires_when_it_should_and_only_then(sym, rule, fact, fires):
    sym.converse(rule)
    assert sym.converse(fact)["response"].startswith("Вывод: ") is fires


@needs_words
@pytest.mark.parametrize("first,second,same", [
    ("болеет", "заболела", True), ("заканчивается", "закончился", True), ("звонит", "позвонил", True),
    ("опаздывает", "опоздал", True), ("ломается", "сломалась", True), ("приезжает", "приехала", True),
    ("приехал", "уехал", False), ("бьёт", "забил", False), ("болеет", "выздоровела", False),
    ("купил", "продал", False), ("дом", "дома", False),
])
def test_the_same_action(first, second, same):
    assert word_forms.same_action(first, second) is same
    assert word_forms.same_action(second, first) is same


def test_without_the_dictionary_only_exact_forms_count(monkeypatch):
    monkeypatch.setattr(word_forms, "_analyzer", lambda: None)
    word_forms.same_action.cache_clear()
    assert word_forms.same_action("болеет", "заболела") is False
    word_forms.same_action.cache_clear()


@needs_words
def test_a_verb_is_not_a_machines_name():
    from core.local_reasoning import find_entities, tokens
    assert [name for *_, name in find_entities(tokens("Холодильник чинил мастер Рустам"))] == ["Рустам"]
    assert [name for *_, name in find_entities(tokens("насос гамма перегрелся"))] == ["насос гамма"]
