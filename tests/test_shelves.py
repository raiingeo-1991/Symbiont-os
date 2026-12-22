"""Полки: что владелец любит, чего хочет и что ему надо сделать — со слов, сказанных между делом."""

import pytest

from core import shelves, word_forms
from core.change import Phrase
from core.shelves import DISLIKES, GOALS, LIKES, SHELVES, TASKS, Item, Shelves, closes, read
from pgi.sandbox import life
from pgi.sandbox import shelves as polygon
from pgi.sandbox import shelves_story as story

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


# ------------------------------------------------------------------ что куда ложится

@needs_words
@pytest.mark.parametrize("shelf,text", [
    *((LIKES, text) for text, *_ in story.LIKES), *((DISLIKES, text) for text, *_ in story.DISLIKES),
    *((GOALS, text) for text, *_ in story.GOALS), *((TASKS, text) for text, *_ in story.TASKS),
    (TASKS, "Выложил сайт, осталось подключить оплату"), (LIKES, "Очень нравится, как поёт Ольга"),
    (GOALS, "Цель на год: выплатить кредит"), (TASKS, "Напомни выключить котёл")])
def test_said_in_passing_finds_its_shelf(shelf, text):
    assert [reading.shelf for reading in read(text)] == [shelf]


@needs_words
@pytest.mark.parametrize("text", [
    *(text for decoys in story.DECOYS.values() for text, _ in decoys),
    "Надо было ехать поездом", "Нужный человек уволился", "Что я люблю?", "Не хочу никуда ехать",
    "Понадобилась лестница", "Решил задачу", "Думаю, что будет дождь", "Врач сказал: «надо меньше есть»"])
def test_strangers_moments_and_lookalikes_do_not(text):
    assert not any(reading.shelf for reading in read(text))


@needs_words
@pytest.mark.parametrize("told,later,done", [
    *((text, ending, True) for text, _, ending in story.GOALS + story.TASKS if ending),
    ("Надо вернуть книгу в библиотеку", "Закончил первую главу книги про деда", False),
    ("Нужно поменять масло в машине", "Помыл машину", False),
    ("Нужно поменять масло в машине", "Масло подорожало", False),
    ("Надо починить кран на кухне", "На кухне переклеил обои", False),
    ("Надо купить корм коту", "Кот опять съел весь корм", False),
    ("Надо прибить полку", "Купил полку за двадцать рублей", False),
    ("Надо заплатить за интернет", "Интернет пропал", False),
    ("Надо забрать посылку", "Посылку опять не привезли", False),
    ("Надо забрать посылку", "Посылку забрала жена", True),
    ("Должен отдать Серёге дрель", "Серёга вернул мне дрель", False),
    ("Хочу научиться играть на гитаре", "Купил гитару", False),
    ("Планирую построить баню", "Залил фундамент под баню", False),
    ("Планирую построить баню", "Баню достроили", True),
    ("Планирую построить баню", "Строил баню всё лето", False),
    ("Надо сходить в банк", "Сходил в банк, очередь ужасная", True),
    ("Надо написать отчёт", "Начал писать отчёт", False),
    ("Надо написать отчёт", "Закончил писать отчёт", True),
    ("Хочу купить мотоцикл", "Мотоцикл покупать не буду, дорого", True),
    ("Хочу купить мотоцикл", "Мотоцикл купить не могу, денег нет", False),
])
def test_only_the_thing_itself_closes_it(told, later, done):
    reading = next(reading for reading in read(told) if reading.shelf in (GOALS, TASKS))
    item = Item(reading.shelf, None, reading.about, reading.action)
    assert closes(item, Phrase(later)) is done


# ------------------------------------------------------------------ разговор

@pytest.fixture
def sym(tmp_path):
    import symbiont_core  # noqa: F401
    sym = life._open(tmp_path / "sim", False)
    yield sym
    sym.close()


def ask(sym, text):
    return sym.converse(text)["response"]


@needs_words
def test_a_list_question_gets_a_list_and_done_things_leave_it(sym):
    for text in ("Надо забрать посылку", "Хочу накопить на лодку", "Надо же, какой снег", "Нужно продлить полис"):
        ask(sym, text)
    answer = ask(sym, "что мне надо сделать?")
    assert answer.startswith("Что осталось сделать, с твоих слов:\n  • «Нужно продлить полис»")
    assert "посылку" in answer and "снег" not in answer and "лодку" not in answer
    ask(sym, "Посылку забрал")
    assert "посылку" not in ask(sym, "что осталось сделать?")
    ask(sym, "Полис продлил")
    assert ask(sym, "какие у меня дела?") == "Незакрытых дел не помню."
    assert "«Хочу накопить на лодку»" in ask(sym, "какие у меня цели?")
    ask(sym, "Накопил на лодку, завтра покупаю")
    assert "Твои цели" not in ask(sym, "какие у меня цели?")


@needs_words
def test_tastes_change(sym):
    for text in ("Обожаю рыбалку", "Соня любит какао", "Мне не нравится новый начальник"):
        ask(sym, text)
    assert ask(sym, "что я люблю?").split("\n")[1:] == [f"  • «Обожаю рыбалку» ({life.time.strftime('%d.%m')})"]
    ask(sym, "Рыбалку разлюбил, комары заели")
    ask(sym, "Начальник оказался нормальным мужиком, теперь нравится")
    assert "рыбалку» (" not in ask(sym, "что мне нравится?") and "Начальник оказался" in ask(sym, "что мне нравится?")
    assert "Чего ты не любишь" not in ask(sym, "чего я не люблю?")


@needs_words
@pytest.mark.parametrize("question", ["когда мне надо к врачу?", "зачем мне надо было ехать?", "что любит Соня?",
                                      "у кого я хотел взять дрель?", "Надо забрать посылку"])
def test_other_questions_are_not_about_shelves(question):
    assert shelves.asked(question) is None


@needs_words
def test_a_word_narrows_the_list(sym):
    for text in ("Надо купить батарейки", "Надо забрать посылку"):
        ask(sym, text)
    assert ask(sym, "что мне надо купить?").split("\n")[1].startswith("  • «Надо купить батарейки»")
    assert "посылку" not in ask(sym, "что мне надо купить?")


@needs_words
def test_the_model_and_the_night_see_only_what_is_open(sym):
    class Model:
        name, seen = "модель", []

        def is_available(self):
            return True

        def chat(self, messages, **_):
            self.seen.append(messages[0]["content"])
            return "Ответ."

    for text in ("Надо купить корм коту", "Нужно продлить полис", "Терпеть не могу укроп", "Мне надоело ждать автобус",
                 "Купил корм коту"):
        ask(sym, text)
    report = sym.night_worker.run()
    unfinished = report.split("Незавершённое из сегодняшних записей:")[1]
    assert "полис" in unfinished and "корм" not in unfinished and "автобус" not in unfinished
    sym.mind.llm = Model()
    ask(sym, "Доброе утро, что нового?")
    section = lambda title: Model.seen[-1].partition(f"\n\n{title}:\n")[2].split("\n\n")[0]
    tasks = section("Что ему осталось сделать")
    assert "полис" in tasks and "корм" not in tasks
    assert "укроп" in section("Что он любит и чего не любит")


def test_a_taste_is_not_a_rule(sym):
    """«Не люблю, когда звонят после десяти»: из звонка ничего не следует."""
    assert "правило" not in ask(sym, "Не люблю, когда звонят после десяти").lower()
    assert "правило" in ask(sym, "Если звонят после десяти, не бери трубку").lower()


@needs_words
def test_old_memory_is_read_and_what_is_hidden_stays_hidden(sym, capsys):
    from ui.shell import Shell
    for text in ("Мечтаю съездить на Байкал", "Надо забрать посылку"):
        sym.memory.remember(text, source="human")
    shell = Shell(sym)
    shell.execute("полки")
    shown = capsys.readouterr().out
    assert "Цели:\n  1. «Мечтаю съездить на Байкал»" in shown and "Дела:\n  2. «Надо забрать посылку»" in shown
    shell.execute("полки убрать 1")
    assert "Убрал с полки" in capsys.readouterr().out
    assert [item.text for item in Shelves(sym.memory).on(GOALS)] == []          # и после перезапуска
    assert any("Байкал" in m.text for m in sym.memory.visible_memories(10))     # а в памяти осталось
    shell.execute("полки убрать 9")
    assert "Такого номера нет" in capsys.readouterr().out


def test_without_the_dictionary_everything_is_as_before(sym, monkeypatch):
    monkeypatch.setattr(word_forms, "available", lambda: False)
    ask(sym, "Надо забрать посылку")
    assert read("Надо забрать посылку") == [] and all(sym.mind.shelves.on(shelf) == [] for shelf in SHELVES)
    sym.night_worker.run()
    assert [m.text for m in sym.mind.open_tasks(5)] == ["Надо забрать посылку"]


@needs_words
def test_a_breakdown_never_stops_the_conversation(sym, monkeypatch):
    monkeypatch.setattr(sym.mind.shelves, "on", lambda *_: 1 / 0)
    assert ask(sym, "Сварил борщ") == "Запомнил."


# ------------------------------------------------------------------ полигон

@needs_words
def test_the_polygon(tmp_path):
    result = life.live(polygon.plan(60, seed=1), tmp_path / "sim", move=False)
    assert result["faults"] == [] and result["journal"]["ok"]
    lists = [item for item in result["asked"] if "of" in item]
    assert len(lists) == 16 and all(not item["wrong"] and len(item["named"]) == item["of"] for item in lists)
    assert "лишнего 0" in polygon.report_ru(result)
