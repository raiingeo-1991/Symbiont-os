"""Контрольная к урокам 5 и 6 школы Сима: тетрадь и любопытство."""
import random

import pytest

from core import word_forms
from experiments.school.lesson_curious import Curious
from experiments.school.lesson_notebook import Keeper
from tests.test_school_two_sides import CHAIN, LOVE, ONE_WAY, OPPOSITE

pytestmark = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

ALL = CHAIN + OPPOSITE + ONE_WAY
FACTS = ("Слон сильнее быка", "Коза слабее быка")


def say(pupil, *lines):
    last = ""
    for line in lines:
        last = pupil.hear(line)
    return last


@pytest.fixture
def book(tmp_path):
    return tmp_path / "notebook.txt"


@pytest.mark.parametrize("order", [ALL, OPPOSITE + ONE_WAY + CHAIN, ONE_WAY + CHAIN + OPPOSITE])
def test_tomorrow_it_understands_the_same(book, order):
    first = Keeper(book)
    say(first, *order)
    second = Keeper(book)
    assert second.knows() == first.knows() and not second.not_mine
    assert say(second, *FACTS, "коза сильнее слона?").startswith("Нет.")
    text = book.read_text(encoding="utf-8")
    second.save()
    assert book.read_text(encoding="utf-8") == text


def test_facts_do_not_go_into_the_notebook(book):
    say(Keeper(book), *ALL, *FACTS)
    assert "Слон" not in book.read_text(encoding="utf-8") and Keeper(book).facts == []


def test_a_question_left_from_yesterday_is_asked_again(book):
    say(Keeper(book), *LOVE)
    pupil = Keeper(book)
    assert "остался вопрос" in pupil.morning() and "Бывает ли" in pupil.unasked()
    say(pupil, "бывает")
    assert Keeper(book).dropped and Keeper(book).unasked() == ""


@pytest.mark.parametrize("lines", [CHAIN + ("Кот сильнее мыши, мышь сильнее мухи → кот сильнее мухи? нет", "да"),
                                   OPPOSITE + ("Бык сильнее козы → коза слабее быка? нет", "да")])
def test_what_was_settled_is_not_asked_every_morning(book, lines):
    say(Keeper(book), *lines)
    assert Keeper(book).unasked() == "" and not Keeper(book).confirmed and not Keeper(book).ideas


def test_a_refuted_rule_stays_refuted_with_its_reason(book):
    say(Keeper(book), "Аня знает Борю, Боря знает Витю → Аня знает Витю? да",
        "Марк знает Лену, Лена знает Олега → Марк знает Олега? да",
        "Соня знает Нину, Нина знает Риту → Соня знает Риту? да", "бывает")
    assert "Помню почему" in say(Keeper(book), "Дима знает Катю, Катя знает Тому → Дима знает Тому? да")


@pytest.mark.parametrize("strike", [lambda line: "# " + line, lambda line: ""])
def test_a_struck_line_is_forgotten(book, strike):
    say(Keeper(book), *ALL)
    lines = book.read_text(encoding="utf-8").splitlines()
    book.write_text("\n".join(strike(x) if x.startswith("складывается") else x for x in lines), encoding="utf-8")
    pupil = Keeper(book)
    assert not pupil.chains and not pupil.not_mine and pupil.opposite


def test_an_altered_line_is_not_believed_and_not_lost(book):
    say(Keeper(book), *LOVE, "бывает")
    book.write_text(book.read_text(encoding="utf-8").replace("отвергнуто: ", "подтверждено ", 1), encoding="utf-8")
    pupil = Keeper(book)
    assert len(pupil.not_mine) == 1 and not pupil.one_way and "Не поверил" in pupil.morning()
    say(pupil, *CHAIN)
    assert pupil.not_mine[0] in book.read_text(encoding="utf-8")


def test_it_tells_a_missing_understanding_from_a_missing_fact(book):
    pupil = Curious(book)
    assert "не перевёртыши ли" in say(pupil, *FACTS, "кто сильнее, коза или слон?")
    assert "Кстати, теперь могу ответить" in say(pupil, *OPPOSITE, *CHAIN)
    assert "волка" in say(pupil, "слон сильнее волка?")
    assert "Не хватает факта" in say(pupil, "Лев сильнее быка", "слон сильнее льва?")
    assert "Кстати, теперь могу ответить на «слон сильнее льва?» Да." in say(pupil, "Слон сильнее льва")


def test_supposing_changes_nothing(book):
    pupil = Curious(book)
    say(pupil, *FACTS)
    before = set(pupil.chains), dict(pupil.opposite), list(pupil.facts)
    pupil.hear("кто сильнее, коза или слон?")
    assert (set(pupil.chains), dict(pupil.opposite), list(pupil.facts)) == before


def test_the_fact_it_asks_for_really_helps(book):
    """Случайные компании: если Сим говорит «помогло бы узнать, А или Б», один из ответов решает вопрос."""
    names = "Боря Витя Дима Катя Лена Марк Нина Олег Рита Соня".split()
    asked = 0
    for seed in range(60):
        rnd, pupil = random.Random(seed), Curious(book)
        if not pupil.confirmed:
            say(pupil, *ALL)
        people = rnd.sample(names, 6)
        for _ in range(5):
            one, other = sorted(rnd.sample(people, 2), key=people.index)
            say(pupil, f"{one} сильнее {word_forms.inflect(other, 'gent').capitalize()}")
        one, other = rnd.sample(people, 2)
        question = f"{one} сильнее {word_forms.inflect(other, 'gent').capitalize()}?"
        answer = pupil.hear(question)
        if "Помогло бы" not in answer:
            continue
        asked += 1
        first, second = answer.rsplit(": ", 1)[1].rstrip(".").split(" или ")
        helped = []
        for a, b in ((first, second), (second, first)):
            facts = list(pupil.facts)
            pupil.hear(f"{a} сильнее {word_forms.inflect(b, 'gent').capitalize()}")
            helped.append(pupil.ask(question).startswith(("Да.", "Нет.")))
            pupil.facts = facts
        assert any(helped), (question, answer)
    assert asked > 10


def test_a_torn_notebook_does_not_stop_the_school(book):
    say(Keeper(book), *ALL)
    whole = book.read_bytes()
    torn = whole[:whole.rindex("да".encode()) + 1]          # оборвалась посреди буквы
    book.write_bytes(torn)
    pupil = Keeper(book)
    assert pupil.broken.read_bytes() == torn and "испорчена" in pupil.morning()
    assert pupil.confirmed or pupil.opposite


def test_a_crowd_does_not_slow_it_down(book):
    import time
    from experiments.school.stress import NAMES, of
    pupil = Curious(book)
    say(pupil, *ALL, *(f"{a} сильнее {of(b)}" for a, b in zip(NAMES, NAMES[1:]) if b != NAMES[25]))
    began = time.time()
    assert "Не хватает факта" in pupil.hear(f"{NAMES[0]} сильнее {of(NAMES[-1])}?")
    assert time.time() - began < 3
