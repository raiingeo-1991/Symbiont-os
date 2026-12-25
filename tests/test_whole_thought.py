"""Люди говорят кусками: «Ольга лежит», «у неё температура», «38 и 5». Сим складывает мысль целиком."""

import time

import pytest

from core import word_forms
from core.talk import whole
from pgi.sandbox import life

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
KNOWN = ("Мою жену зовут Ольга", "Если жена заболела, то купить мандарины", "Если у жены температура выше 38, то вызвать врача",
         "Если машина не заводится, то проверить аккумулятор", "Если давление ниже 2 бар, то чистить фильтр")
DAY = 86400


def said(before, text):
    return whole(text, (before,), (before,), (before,))


@pytest.mark.parametrize("before, text, thought", [
    ("машина опять", "не заводится", "машина опять не заводится"),
    ("Марек", "продал машину", "Марек продал машину"),
    ("ключи от гаража", "положил в синюю куртку", "ключи от гаража положил в синюю куртку"),
    ("премию", "дали", "премию дали"),
    ("Соня проснулась", "плачет", "Соня плачет"),
    ("отдал куртку Мареку", "вернёт в пятницу", "Марек вернёт в пятницу"),
    ("у Ольги температура", "38 и 5", "у Ольги температура 38 и 5"),
    ("в теплице", "8 градусов", "в теплице 8 градусов"),
    ("у тёщи", "давление 180", "у тёщи давление 180"),
    ("тёща приедет", "в субботу", "тёща приедет в субботу"),
    ("Ольга лежит", "у неё температура 38,5", "у Ольги температура 38,5"),
    ("Вышел к машине", "она не заводится", "машина не заводится"),
    ("Рекс убежал", "его нашли у реки", "Рекса нашли у реки"),
    ("маме плохо", "у неё давление", "у мамы давление"),
    ("проверил давление", "оно 1,5 бар", "давление 1,5 бар"),
    ("зашёл в теплицу", "там 8 градусов", "в теплице 8 градусов"),
    ("Масло купил за 120", "ой, за 140", "Масло купил за 140"),
    ("отдал Олегу 400", "стоп, 450", "отдал Олегу 450"),
    ("Соня взяла телефон", "она его уронила", "Соня телефон уронила"),
    ("памперсы", "закончились", "памперсы закончились"),
    ("насос брали за 900", "вру, за 800", "насос брали за 800"),
    ("купил синюю краску", "ой, зелёную", "купил зелёную краску"),
    ("Барсик", "второй день не ест", "Барсик второй день не ест"),
    ("на улице", "минус 12", "на улице минус 12"),
    ("машина не заводится", "завёл", "завёл машину"),
    ("сахар кончился", "уже купил", "уже купил сахар"),
    ("Ольга купила хлеб", "не хлеб, а булку", "Ольга купила булку")])
def test_pieces_make_one_thought(before, text, thought):
    assert said(before, text) == thought


@pytest.mark.parametrize("before, text", [
    ("Купил хлеб и сыр", "забыл молоко"),
    ("Марина на работе", "устал"),
    ("Погода туманная", "в гараже холодно"),
    ("В теплице порядок", "на улице 5 градусов"),
    ("Влажность 80", "у родителей отключали газ"),
    ("начальник злой", "премии не будет"),
    ("Снег", "вечером поеду домой"),
    ("Был у Олега", "шумит в ушах"),
    ("Чинил забор", "болит спина"),
    ("Ольга купила хлеб", "ой, кот убежал"),
    ("Марек звонил", "его телефон сломался"),
    ("Марек звонил", "его новый телефон сломался"),
    ("Прислали счёт", "он приехал к десяти"),
    ("Экран треснул", "отправлю им денег"),
    ("Марина в гостях", "Соня поссорилась с подругой, сидели с ней час"),
    ("Оксана пришла", "ремень порвался, надо её поменять"),
    ("у меня диабет", "жену зовут Алина"),
    ("Ольга заболела", "купил"),
    ("Погода туманная", "нашёл"),
    ("машина не заводится", "купил хлеб"),
    ("заплатил за свет", "200 злотых отдал за газ")])
def test_other_thoughts_stay_apart(before, text):
    assert said(before, text) == text


@pytest.fixture
def talk(tmp_path):
    """talk((пауза в секундах, реплика), …) — ответ на последнюю."""
    with life.FastClock(time.time() - 200 * DAY) as clock:
        sym = life._open(tmp_path / "sim", False)

        def say(*steps):
            for pause, line in steps:
                clock.move_to(clock.time() + pause)
                answer = sym.converse(line)["response"] or ""
            return answer
        say(*((600, line) for line in KNOWN), (DAY, "Погода туманная"))
        say.sym = sym
        yield say
        sym.close()


def test_rules_hear_the_whole_thought(talk):
    assert "Вывод: проверить аккумулятор" in talk((60, "машина опять"), (5, "не заводится"))
    assert "Вывод: вызвать врача" in talk((900, "Ольга лежит"), (6, "у неё температура"), (5, "38 и 5"))
    assert "Вывод: вызвать врача" in talk((60, "и что мне делать?"))        # вслед за рассказом


def test_latin_letters_are_heard_as_russian(talk):
    """С ноутбука он пишет и латиницей: сказанное остаётся как есть, понято — по-русски."""
    talk((60, "Esli nasos gudit, to viklyuchit ego iz rozetki"))
    assert "Вывод: выключить его из розетки" in talk((60, "nasos"), (5, "opyat gudit"))
    record, = [m for m in talk.sym.memory.all_memories() if m.text == "opyat gudit"]
    assert record.whole == "насос опять гудит"
    answer = talk((60, "postavil velosiped v garazh"), (3600, "где велосипед?"))
    assert "«postavil velosiped v garazh» (то есть: поставил велосипед в гараж)" in answer
    assert "Ольга" in talk((60, "kak zovut moyu zhenu"))


def test_old_latin_records_are_read_once(tmp_path):
    sym = life._open(tmp_path / "sim", False)
    sym.converse("postavil velosiped v garazh")
    sym.memory.db.execute("DROP TABLE thoughts")                # так выглядит память, записанная прежней версией
    sym.memory.db.commit()
    sym.close()
    for _ in range(2):
        sym = life._open(tmp_path / "sim", False)
        assert "(то есть: поставил велосипед в гараж)" in sym.converse("где велосипед?")["response"]
        sym.close()


def test_whose_reading_it_is(talk):
    """«У Кати давление 170» — не о маме, а без имени — предположение."""
    talk((60, "Если у мамы давление выше 160, то дать таблетку"))
    assert "Вывод" not in talk((60, "у Кати давление 170"))
    assert "Статус: следует из твоего правила" in talk((60, "у мамы давление сто семьдесят на сто"))
    assert "Вывод" not in talk((DAY, "давление у неё уже нормальное"), (60, "что делать с мамой?"))
    assert "Статус: предположение: о чём эти цифры, ты не сказал" in talk((9 * DAY, "давление 170"))


def test_frost(talk):
    talk((60, "Если на улице ниже минус 10, то укрыть розы"))
    assert "Вывод: укрыть розы" in talk((60, "на улице 12 градусов мороза")) and "Вывод" not in talk((DAY, "на улице минус 5"))


def test_a_danger_told_in_pieces_and_a_rule_about_it(talk):
    """Беда узнаётся и кусками, и латиницей. А правило о беде не теряется."""
    assert "звони 112" in talk((60, "мама упала"), (5, "с лестницы")) and "звони 112" in talk((60, "na kuxne gazom paxnet"))
    answer = talk((60, "Если пахнет газом, то открыть окна"))
    assert "звони 112" in answer and "Запомнил правило" in answer


def test_what_the_rule_asked_for_is_done(talk):
    talk((60, "Если принтер мигает, то заменить картридж"), (60, "принтер мигает"), (3600, "поменял картридж"))
    answer = talk((60, "что делать с принтером?"))
    assert answer.startswith("Уже сделано") and "«поменял картридж»" in answer
    assert talk((DAY, "принтер мигает")).startswith("Вывод: заменить картридж")


def test_a_reason_is_looked_for_nearby(talk):
    talk((60, "начальник урезал премию"), (6, "говорит из-за брака"))
    assert "из-за брака" in talk((3600, "почему урезали премию?")).split("\n")[0]


def test_hours_later_it_is_still_the_same_thing(talk):
    talk((60, "Если котёл погас, то позвонить мастеру"), (60, "Котёл погас"), (600, "Виктор приехал"))
    assert "Вывод" not in talk((3 * 3600, "он снова работает"), (900, "что с котлом?"))
    talk((DAY, "машина не заводится"), (3 * 3600, "завёл"))
    assert "(то есть: завёл машину)" in talk((60, "что с машиной?")).split("\n")[0]


def test_words_stay_as_they_were_said(talk):
    talk((60, "машина опять"), (5, "не заводится"))
    record, = [m for m in talk.sym.memory.all_memories() if m.text == "не заводится"]
    assert record.whole == "машина опять не заводится" and "whole" not in record.export()


def test_forgetting_takes_the_understanding_with_it(talk):
    """«Забудь, что Марина заболела»: «ей лучше» и «она на работе» остаются, но что это о Марине, больше не видно."""
    talk((60, "Марина заболела"), (60, "ей лучше"), (60, "она на работе"))
    assert "Марина на работе" in talk((60, "как Марина?")) and "«Марина заболела»" in talk((60, "что я говорил за неделю?"))
    talk((60, "забудь, что Марина заболела"), (5, "да"))
    assert "Марин" not in talk((60, "что я говорил за неделю?"))
    memory = talk.sym.memory
    assert [m.whole for m in memory.all_memories() if m.text in ("ей лучше", "она на работе")] == ["", ""]
    assert not memory.db.execute("SELECT * FROM thoughts").fetchall()
    assert not [m.text for m in memory.all_memories() if "Марин" in m.text and not m.text.endswith("?")]
    assert "Марин" not in talk((60, "как Марина?"))


def test_she_is_the_one_we_talked_about(talk):
    talk((60, "Ольга заболела"), (4 * DAY, "ей лучше"))
    first = talk((3600, "как Ольга?")).split("\n")[0]
    assert "«ей лучше» (то есть: Ольге лучше)" in first and "мандарин" not in first
    talk((60, "Марек работает в банке"), (60, "Марек продал машину"), (3600, "кто продал машину?"))
    assert "банке" in talk((10, "а где он работает?"))


@pytest.mark.parametrize("told, question, days, still", [
    ("Ольга заболела", "что делать с Ольгой?", 3, True), ("Ольга заболела", "что делать с Ольгой?", 60, False),
    ("Давление 1,5 бар", "что делать с фильтром?", 1, True), ("Давление 1,5 бар", "что делать с фильтром?", 7, False)])
def test_every_kind_of_fact_has_its_own_time(talk, told, question, days, still):
    """Показание живёт дни, болезнь недели: старое не выдаётся за сегодняшнее."""
    answer = talk((60, told), (days * DAY, question))
    assert answer.startswith("Вывод: ") is still
    assert still or f"так было {days} дн. назад, как сейчас, не знаю" in answer
