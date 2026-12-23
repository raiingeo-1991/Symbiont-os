"""Правила домашнего языка: «если Соня болеет» и «Соня заболела», «38 и 5», «160 на 90»."""

import pytest

from core import asking, word_forms
from core.local_reasoning import is_rule_statement, spoken_numbers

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


# ------------------------------------------------------------------ обычная речь со словами «если» и «когда»
# Год на 7906 разных фраз: правилами стали 80 с лишним, настоящих из них было шесть.

SPEECH = [
    "Если честно, сегодня вообще ничего не хотелось делать", "Ерунда, если честно", "Не знаю, если честно, зачем им столько бумаг",
    "Если подумать, год был неплохой", "Если коротко, то собрание прошло впустую", "Рулетка в бардачке, если что",
    "Стоял в пробке 21 минуту. Красиво было, если не спешить", "Красота, если смотреть из окна",
    "Страшно представить, если дойдёт до нас", "Диана спросила, если переедем, где будет учиться Эля",
    "Нина говорит, что если учить каждый день, через год заговоришь", "Когда закончу Сима, покажу его Артуру",
    "Когда выключили свет, дети обрадовались, стали играть в темноте", "Когда Диана поёт на кухне, Давид подпевает",
    "Когда смотрю на старые фото, не верю, что это я", "Когда получается сам, радости больше, чем от зарплаты",
]
ORDERS = [
    "Если в птичнике выше 30 градусов, надо открыть заслонки", "если температура выше 30, открываем заслонки",
    "Если Гром заболеет, отвезу к Ренате", "Если Гром не ест второй день, то звонить Ренате",
    "когда заканчивается корм, заказываем в Лапке", "если холодно, закрыть окна", "если нет воды, поилки не работают",
    "если давление упало, фильтр забился", "Насос Гамма шумит, когда забит фильтр", "если звонят после десяти, не бери трубку",
    "Сегодня жарко. Если температура выше 30, открыть форточку", "при перегреве сервер Бета прекращает работу",
]


@needs_words
def test_ordinary_speech_is_not_a_rule():
    assert [text for text in SPEECH if is_rule_statement(text)] == []
    assert [text for text in ORDERS if not is_rule_statement(text)] == []


@needs_words
def test_a_saying_saved_earlier_as_a_rule_stays_silent(sym):
    sym.memory.remember(SPEECH[0], kind="rule", importance=10)
    assert sym.converse("Весь день возился с насосом")["response"] == "Запомнил."


@needs_words
def test_a_rule_does_not_answer_for_the_memory(sym):
    for text in ("Если в птичнике выше 30 градусов, надо открыть заслонки", "в птичнике сейчас 32 градуса"):
        sym.converse(text)
    for story in ("У нас работает пять птичников", "Свет в птичниках гасим в 22", "Обошёл птичник четыре раза"):
        assert sym.converse(story)["response"] == "Запомнил."
    assert "пять" in sym.converse("сколько птичников у нас работает?")["response"]
    assert "в 22" in sym.converse("во сколько гасим свет в птичниках?")["response"]
    assert "открыть заслонки" in sym.converse("что делать в птичнике?")["response"]
    assert sym.converse("Взвешивали птицу в птичнике. Посмотрим, что будет")["response"] == "Запомнил."
    assert sym.converse("в птичнике снова 33 градуса")["response"].startswith("Вывод: надо открыть заслонки")


@needs_words
def test_a_rule_about_somebody_is_not_the_answer_about_him(sym):
    for text in ("Если Давид кашляет, то дать ему сироп", "Давид кашляет с утра", "Самокат у Давида красный"):
        sym.converse(text)
    assert "красный" in sym.converse("какого цвета самокат у Давида?")["response"]
    assert "сироп" in sym.converse("что делать с Давидом?")["response"]


@needs_words
def test_another_thing_switched_off_does_not_argue_with_a_rule(sym):
    for text in ("Если влажность выше 75, включить обогрев", "влажность 80"):
        sym.converse(text)
    assert sym.converse("у родителей отключали газ")["response"] == "Запомнил."
    assert "противоречие" in sym.converse("обогрев отключили")["response"]


@needs_words
def test_a_word_is_taken_apart_once():
    """Пар «слово правила — слово записи» тысячи: разбирать каждое слово заново — это секунды на ответ."""
    assert word_forms._parses("заслонками") is word_forms._parses("заслонками")


@pytest.mark.parametrize("text,asks", [
    ("Спросил, спят ли рыбы, потом заснул прямо на ковре", False), ("посмотрим, надолго ли", False),
    ("Диана уже знала. Посмотрим, что будет", False), ("не знаю, приедет ли Костя", False),
    ("спят ли рыбы", True), ("не знаешь, приедет ли Костя", True), ("скажи, приедет ли Костя", True),
    ("Возраст, что ли", False), ("узнай, приедет ли Костя", True), ("если температура 90, что будет", True), ("выключил ли я утюг", True)])
def test_a_retold_question_is_a_story(text, asks):
    assert asking.is_question(text) is asks


@pytest.mark.parametrize("text,asks", [
    ("дальше", True), ("что дальше?", True), ("Продолжим работу", True), ("где мы остановились", True), ("с чего начать", True),
    ("какой следующий шаг?", True), ("Живём дальше", False), ("Завтра продолжу", False), ("когда следующий отпуск?", False),
    ("дальше шёл сплошной поток фур", False), ("В следующий раз меньше соли", False), ("", False)])
def test_only_a_request_to_go_on_goes_on(text, asks):
    assert asking.goes_on(text) is asks
