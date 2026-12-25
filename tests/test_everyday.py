"""Спросили другими словами: «где мои документы?» — «паспорт лежит в синей папке» (core/everyday.py)."""

import time

import pytest

from core import everyday, talk, word_forms
from core.everyday import clauses, fits, is_mine, read
from pgi.sandbox import life

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

THINK = "Думаю, ты об этом"


@pytest.fixture
def sym(tmp_path):
    with life.FastClock(time.time() - 60 * 86400) as clock:
        sym = life._open(tmp_path / "sim", False)
        sym.clock = clock
        yield sym
        sym.close()


def say(sym, *lines, pause=4000):
    answer = ""
    for line in lines:
        sym.clock.move_to(sym.clock.time() + pause)
        answer = sym.converse(line)["response"] or ""
    return answer


# ------------------------------------------------------------------ понимает

@pytest.mark.parametrize("told, question, needle", [
    ("Паспорт лежит в синей папке", "где мои документы?", "синей папке"),
    ("Молоток под раковиной", "чем забить гвоздь?", "под раковиной"),
    ("Велосипед взял за 3890", "сколько стоил велик?", "3890"),
    ("Лекарство от давления пить утром и вечером", "как принимать таблетки?", "утром и вечером"),
    ("Код от подъезда 82К19", "как войти в подъезд?", "82К19"),
    ("Продал мотоцикл, чтобы закрыть ипотеку", "почему я избавился от байка?", "ипотеку"),
    ("Гараж сдаю Виктору за три тысячи", "кто снимает у меня гараж?", "Виктору"),
    ("Шапку оставил в раздевалке", "куда делся мой головной убор?", "в раздевалке"),
    ("Градусник лежит в тумбочке", "чем померить температуру ребёнку?", "в тумбочке"),
    ("Мёд берём у пасечника Захара", "как зовут пасечника?", "Захара"),
    ("Дрова осиновые, привёз Семёныч", "кто доставил топливо?", "Семёныч")])
def test_other_words(sym, told, question, needle):
    answer = say(sym, "Сегодня дождливо", told, "Смотрел кино про море", question)
    assert answer.startswith(THINK) and needle in answer.split("\n")[0]


def test_a_person_by_his_role(sym):
    """«Дочку зовут Эля» сказано один раз, и дальше «документы дочки» — это свидетельство Эли."""
    say(sym, "Дочку зовут Эля", "Свидетельство о рождении Эли в красной папке", "Эля родилась 14 июня")
    assert "красной папке" in say(sym, "где документы дочки?")
    assert "14 июня" in say(sym, "когда поздравлять дочку?")


def test_the_place_itself(sym):
    say(sym, "Моего брата зовут Артур", "Артур работает сварщиком в Гданьске", "Артур любит рыбалку")
    assert say(sym, "в каком городе брат?").startswith("С твоих слов") and "Гданьске" in say(sym, "в каком городе брат?")
    assert talk.asked_which("в каком городе брат?") == {"городе": "место"}
    assert talk.asked_which("до какого числа страховка?") == {"числа": "время"}
    assert not talk.asked_which("какой банк дал кредит?")


# ------------------------------------------------------------------ не выдаёт похожее за ответ

@pytest.mark.parametrize("told, question", [
    ("Соня боится уколов", "какой у меня страх?"),                          # не о себе
    ("Грома взяли щенком 23 июля", "сколько стоила собака?"),               # число — не цена
    ("Фильтры на притоке забило пухом", "где лежат фильтры?"),              # место — не их
    ("В садике у Давида группа «Пчёлки»", "на какой улице садик?"),         # не улица
    ("В салоне пахнет мокрой собакой, отдал 110 злотых", "сколько стоил пёс?"),     # две разные мысли
    ("Синяя папка на столе", "где красная папка?"),
    ("Кот лежал на батарее", "какое у нас отопление?"),                     # о коте, а не об отоплении
    ("Заснул перед телевизором", "какой у нас телевизор?"),
    ("Купил сметану и хлеб. Пакет порвался у самой машины. Зато холодильник полный", "где мы купили холодильник?")])
def test_not_about_that(sym, told, question):
    assert not say(sym, told, "Купил хлеб", question).startswith((THINK, "С твоих слов"))


def test_the_same_words_are_first(sym):
    """Житейская связь — подсказка. Если о том же сказано прямо, отвечает прямое."""
    say(sym, "Паспорт лежит в синей папке", "Документы на гараж лежат в столе")
    assert say(sym, "где документы на гараж?").startswith("С твоих слов") and "в столе" in say(sym, "где документы на гараж?")


def test_nothing_is_written_down(sym):
    """Отсюда Сим ничего не узнаёт о владельце: в память ложатся только его слова."""
    say(sym, "Паспорт лежит в синей папке")
    before = {m.text for m in sym.mind.memory.all_memories(limit=None) if m.source == "human"}
    say(sym, "где мои документы?")
    after = {m.text for m in sym.mind.memory.all_memories(limit=None) if m.source == "human"}
    assert after - before <= {"где мои документы?"}


def test_forgotten_is_forgotten(sym):
    say(sym, "Паспорт лежит в синей папке", "забудь про паспорт", "да")
    assert "синей" not in say(sym, "где мои документы?")


# ------------------------------------------------------------------ файл с подсказками

def test_the_file_is_plain_lines():
    lines = read("= ноутбук ноут\nдокумент > паспорт\nчем: гвоздь >> молоток\nубор [головной] > шапка\nкакая-то ерунда\n# слово > слово")
    assert lines["ноут"][0].means == ("ноутбук",)
    assert lines["гвоздь"][0].asks == {"чем"} and lines["гвоздь"][0].alone
    assert lines["убор"][0].whole and "головной" in lines["убор"][0].when
    assert "ерунда" not in lines and "слово" not in lines


def test_the_owner_adds_his_own_line(sym, tmp_path):
    """«Берлога» — это гараж, но только у этого владельца."""
    own = tmp_path / "everyday.txt"
    own.write_text(everyday.FILE.read_text(encoding="utf-8") + "\n= берлога гараж\n", encoding="utf-8")
    sym.mind.everyday = everyday.Everyday(sym.mind.memory, own)
    assert "замок" in say(sym, "На гараж повесил новый замок", "Гараж закрыт на синий замок", "чем закрыта берлога?")


def test_every_line_of_the_file_is_read():
    for number, row in enumerate(everyday.FILE.read_text(encoding="utf-8").splitlines(), 1):
        row = row.split("#")[0].strip()
        assert not row or read(row), f"строка {number}: {row}"


def test_a_missing_file_is_not_a_trouble(sym, tmp_path):
    sym.mind.everyday = everyday.Everyday(sym.mind.memory, tmp_path / "нет.txt")
    assert "синей" not in say(sym, "Паспорт лежит в синей папке", "где мои документы?")


def test_without_the_dictionary_it_stays_silent(sym, monkeypatch):
    say(sym, "Паспорт лежит в синей папке")
    monkeypatch.setattr(word_forms, "_analyzer", lambda: None)
    assert everyday.Everyday(sym.mind.memory).find("где мои документы?", lambda a, b: a == b) == []


# ------------------------------------------------------------------ мелочи, на которых это держится

def test_one_thought_at_a_time():
    assert clauses("В салоне пахнет собакой, отдал 110") == ["В салоне пахнет собакой", "отдал 110"]
    assert clauses("Дрова у Михалыча, пять кубов. Устал") == ["Дрова у Михалыча, пять кубов", "Устал"]


def test_whose_story_it_is():
    assert is_mine("Купил очки") and is_mine("Очки у меня минус полтора") and is_mine("Паспорт лежит в папке")
    assert not is_mine("Соня боится уколов") and not is_mine("Размер обуви у Ильи сорок третий")


def test_what_a_number_is():
    same = lambda a, b: a == b
    assert fits("сколько отдали за самокат?", "290 отдали", same) and not fits("во сколько обошлась полка?", "Взял 5 дюбелей", same)
    assert fits("со скольки смена?", "Смена с семи утра", same) and not fits("со скольки смена?", "Вымел 7 мешков, устал на смене", same)
    assert fits("сколько стоил диван?", "Диван взяли за 2300", same) and not fits("сколько стоил диван?", "Диван собирали 23 июля", same)
    assert fits("когда экзамен?", "Экзамен 14 июня", same) and not fits("когда экзамен?", "На экзамене было 30 градусов", same)
