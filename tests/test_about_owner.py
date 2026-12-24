"""Знакомство в разговоре: владелец называет себя между делом, и Сим это помнит. И кто такой сам Сим."""

import json

import pytest

from core import about_owner, about_sim, shelves, word_forms
from core.about_owner import (
    ADDRESS, AGE, BIRTHDAY, FAMILY, HABIT, HEALTH, HOME, NAME, ORIGIN, STUDY, WITH_WHOM, WORK, WORKED,
)
from core.shelves import ABOUT
from pgi.sandbox import life, meeting
from pgi.sandbox import meeting_story as story

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


def told(text, close=False):
    return {(*reading.about, reading.action) for reading in shelves.read(text, close) if reading.shelf == ABOUT}


@pytest.fixture
def sym(tmp_path):
    import symbiont_core
    one = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    yield one
    one.close()


def say(sym, *lines):
    for line in lines:
        answer = sym.converse(line)["response"]
    return answer


# ------------------------------------------------------------------ о чём фраза

@needs_words
@pytest.mark.parametrize("text,expected", [
    ("меня зовут Тимур", (NAME, "Тимур")), ("меня Рустам зовут", (NAME, "Рустам")), ("здравствуй, я Марина", (NAME, "Марина")),
    ("меня все зовут Аней", (NAME, "Аня")), ("я кстати Артур", (NAME, "Артур")), ("привет меня зовут оля", (NAME, "Оля")),
    ("зови меня Палыч", (ADDRESS, "Палыч")), ("можно просто Марго", (ADDRESS, "Марго")),
    ("мне 41", (AGE, "")), ("сорок четыре стукнуло в ноябре", (AGE, "")), ("лет мне 31", (AGE, "")),
    ("я живу в Кракове", (HOME, "")), ("снимаю комнату в Питере", (HOME, "")), ("переехал в Варшаву", (HOME, "")),
    ("сам я с Урала", (ORIGIN, "")), ("переехала сюда из Воронежа", (ORIGIN, "")), ("живу один", (WITH_WHOM, "")),
    ("работаю сварщиком на стройке", (WORK, "кем где")), ("таксую по ночам", (WORK, "кем")), ("я программист", (WORK, "кем")),
    ("всю жизнь токарем проработал", (WORKED, "")), ("учусь на хирурга", (STUDY, "")),
    ("родилась 12 октября", (BIRTHDAY, "")), ("день рождения отмечаю 9 сентября", (BIRTHDAY, "")),
    ("жену зовут Алина", (FAMILY, "жена имя алина")), ("супругу Светой зовут", (FAMILY, "жена имя света")),
    ("внук Лёшка учится в Туле", (FAMILY, "внук имя лешка")), ("ещё есть собака, её зовут Джек", (FAMILY, "собака имя джек")),
    ("у нас две дочки, Вера и Надя", (FAMILY, "дочь имя надя")), ("девушка Мане, она врач", (FAMILY, "девушка работа")),
    ("у меня рыжий кот Персик", (FAMILY, "кот имя персик")), ("у меня кот барсик", (FAMILY, "кот имя барсик")),
    ("собаку зовуут найда", (FAMILY, "собака имя найда")), ("жене Свете подарил серьги", (FAMILY, "жена имя света")), ("гипертония у меня", (HEALTH, "гипертония")),
    ("по вечерам учу польский", (HABIT, "учить польский")), ("не ем глютен", (HABIT, "есть глютен"))])
def test_what_is_said_about_oneself(text, expected):
    assert expected in told(text)


@needs_words
@pytest.mark.parametrize("text", [
    "меня зовут на день рождения", "меня зовут гулять", "друга зовут Олег", "мне 5 лет не звонили", "мне 300 рублей должны",
    "мне было двадцать лет, когда я женился", "брат живёт в Киеве", "напарник Вадим живет в Клину", "у вадима жена Лариса",
    "жена Вадима Лариса", "сестра жены Лена приехала", "собака соседа лаяла", "у Ильи день рождения 3 мая", "Соня работает врачом",
    "работаю сегодня до шести", "переехал в новый кабинет", "я сегодня играю в футбол", "я дурак", "я устал",
    # Опечатка — не имя, а «устроился» после «свояк ушёл» — не о владельце.
    "мама звонида жаловалась на погоду", "кот опяьт мяукал под дверью", "дедушка жиёт в калуге", "тёща прееехала к нам",
    "Свояк ушёл из аптеки, устроился в депо", "косстя устроился на новую работу",
    "я из дома вышел в восемь", "сантехник в пять", "врач в отпуске", "у меня есть вопрос", "как меня зовут?"])
def test_strangers_and_passing_things_are_not_about_the_owner(text):
    assert told(text) == set() and told(text, close=True) == set()


@needs_words
def test_a_fragment_is_understood_only_inside_a_talk_about_oneself(sym):
    assert not told("инженер на нефтезаводе") and told("инженер на нефтезаводе", close=True)
    say(sym, "живу в Уфе", "инженер на нефтезаводе")
    assert "инженер" in say(sym, "кем я работаю")


# ------------------------------------------------------------------ разговор

@needs_words
def test_the_first_minute(sym):
    assert say(sym, "привет", "меня зовут Тимур", "как меня зовут") == "Тебя зовут Тимур."
    assert say(sym, "привет") == "Привет, Тимур! Я здесь."
    say(sym, "мне 35 лет", "у меня двое детей, сын и дочка")
    assert "«мне 35 лет»" in say(sym, "сколько мне лет")
    assert "двое детей" in say(sym, "сколько у меня детей?")
    everything = say(sym, "что ты обо мне знаешь")
    assert everything.startswith("Вот что ты сам мне рассказал:")
    assert all(piece in everything for piece in ("Тимур", "35 лет", "двое детей"))


def test_a_stranger_is_asked_for_a_name(sym):
    assert "зовут" in say(sym, "как меня зовут?") and "знаком" in say(sym, "что ты обо мне знаешь?")


@needs_words
def test_the_acquaintance_dialogue_still_comes_first(sym):
    sym.owner.update({"name": "Алекс", "age": 40}, complete=True)
    assert say(sym, "меня зовут Саша", "как меня зовут?") == "Тебя зовут Алекс."
    assert "40" in say(sym, "сколько мне лет?")


@needs_words
def test_the_newest_is_true_and_the_former_is_past(sym):
    say(sym, "живу в Твери", "работаю в школе", "переехал в Калугу", "уволился из школы, устроился на завод")
    home = say(sym, "где я живу")
    assert home.startswith("С твоих слов") and home.index("Калугу") < home.index("Раньше ты говорил") < home.index("Твери")
    assert "завод" in say(sym, "где я работаю").split("Раньше")[0]


@needs_words
def test_other_people_do_not_answer_for_the_owner(sym):
    say(sym, "напарник Вадим живет в Клину", "вадиму пятьдесят", "у вадима жена Лариса")
    assert "Лариса" not in say(sym, "как зовут мою жену").split("Ближе всего")[0]
    say(sym, "жену зовут Света", "живу в Твери")
    assert say(sym, "как зовут мою жену").startswith("С твоих слов") and "Света" in say(sym, "как зовут мою жену")
    everything = say(sym, "что ты обо мне знаешь")
    assert "Твери" in everything and "Клину" not in everything and "Лариса" not in everything


@needs_words
def test_there_may_be_two_brothers_but_one_wife(sym):
    say(sym, "брат Костя приехал", "брат Миша служит", "жена Лена", "жене Лене подарил серьги")
    brothers = say(sym, "как зовут моего брата")
    assert "Костя" in brothers and "Миша" in brothers
    assert "«жена Лена»" in say(sym, "как зовут мою жену")


@needs_words
def test_the_same_verb_answers_only_in_the_same_role(sym):
    say(sym, "езжу к маме по субботам")
    assert "Точного ответа не помню" in say(sym, "на чём я езжу?")
    say(sym, "езжу на ладе")
    assert say(sym, "на чём я езжу").startswith("С твоих слов") and "ладе" in say(sym, "на чём я езжу")


@needs_words
def test_the_model_sees_who_the_owner_is(sym):
    say(sym, "меня зовут Тимур", "живу в Кракове", "сосед Игорь программист")
    say(sym, "у меня диабет", "жену зовут Алина")
    system = lambda question: sym.mind._llm_messages(question, [])[0]["content"]
    usual = system("что посоветуешь на выходные?")
    assert "«меня зовут Тимур»" in usual and "«живу в Кракове»" in usual and "Игорь" not in usual
    # Здоровье и родные уходят в модель, только когда о них спросили.
    assert "диабет" not in usual and "Алина" not in usual
    assert "диабет" in system("чем я болею?") and "Алина" in system("как зовут мою жену?")


@needs_words
def test_removed_from_the_shelf_is_no_longer_told(sym):
    say(sym, "меня зовут Тимур", "мне 35 лет")
    item = next(item for item in sym.mind.shelves.on(ABOUT) if AGE in item.about)
    sym.mind.shelves.hide(item)
    assert "35" not in say(sym, "что ты обо мне знаешь?")
    assert json.loads(sym.mind.shelves.path.read_text(encoding="utf-8"))["hidden"] == [item.record.memory_id]


def test_without_the_dictionary_it_does_not_deny_what_it_was_told(sym, monkeypatch):
    say(sym, "меня зовут Тимур")
    monkeypatch.setattr(word_forms, "available", lambda: False)
    assert "Тимур" in say(sym, "как меня зовут?")


# ------------------------------------------------------------------ кто такой Сим

@pytest.mark.parametrize("question,kind", [
    ("ты кто", about_sim.WHO), ("А кто ты такой?", about_sim.WHO), ("расскажи о себе", about_sim.WHO), ("Как тебя зовут?", about_sim.NAME),
    ("что ты умеешь", about_sim.SKILLS), ("чем ты можешь помочь?", about_sim.SKILLS), ("ты человек или программа", about_sim.HUMAN),
    ("кто тебя создал", about_sim.MAKER), ("ты тут?", about_sim.HERE), ("ты купил хлеб?", None), ("кто ты по мнению Сони?", None),
    ("что ты умеешь готовить?", None), ("расскажи о себе в письме заказчику", None)])
def test_questions_about_sim(question, kind):
    assert about_sim.asked(question) == kind


def test_who_sim_is_does_not_depend_on_the_model(sym):
    class Model:
        name = "чужая модель"
        last_problem = None

        def is_available(self):
            return True

        def chat(self, *args, **kwargs):
            return "Я Qwen, меня создала Alibaba."

    before = say(sym, "ты кто")
    sym.mind.llm = Model()
    assert "Симбионт" in before and say(sym, "ты кто").startswith(before.split(" Сейчас в моей памяти")[0])
    assert "не человек" in say(sym, "ты человек?")
    assert "llm on" not in say(sym, "что ты умеешь?")


# ------------------------------------------------------------------ целая жизнь

@needs_words
@pytest.mark.parametrize("seed", range(1, len(story.PEOPLE) + 1))
def test_the_polygon(tmp_path, seed):
    result = life.live(meeting.plan(30, seed), tmp_path / "sim")
    plain = [item for item in result["asked"] if item["kind"] != meeting.LIST]
    assert [item["question"] for item in plain if item["verdict"] != "верно"] == []
    lists = [item for item in result["asked"] if item["kind"] == meeting.LIST]
    assert all(len(item["named"]) == item["of"] and not item["wrong"] for item in lists)
    assert not result["faults"] and result["journal"]["ok"]
    assert "знакомства" in meeting.report_ru(result)


def test_the_polygon_needs_time_for_a_change():
    with pytest.raises(ValueError):
        meeting.plan(10)
