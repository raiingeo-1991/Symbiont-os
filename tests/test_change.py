"""Новое важнее старого: отвечает последнее сказанное, прежнее названо прошлым, память цела."""

import pytest

from core import change, talk, word_forms
from core.change import LATER, REPLACED
from pgi.sandbox import change_pairs, change_story, changes, life
from pgi.sandbox.life import Ask, Say

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")

CHANGED = change_story.CHANGED + change_story.CHANGED_CONTROL + [
    pair for pairs in change_pairs.SETS.values() for pair in pairs.changed]
STAYED = change_story.STAYED + change_story.STAYED_CONTROL + [
    pair for pairs in change_pairs.SETS.values() for pair in pairs.stayed]


def same(first, second):
    return bool(word_forms.likeness(first, second))


def compare(question, old, new):
    return change.compare(question, old, new, same)


# ------------------------------------------------------------------ само правило

@needs_words
def test_what_is_still_true_is_never_called_past():
    wrong = [(question, new) for old, new, question, *_ in STAYED if compare(question, old, new) == REPLACED]
    assert wrong == []


@needs_words
def test_most_changes_are_noticed():
    found = [compare(question, old, new) for old, new, question, *_ in CHANGED]
    assert len(found) == 120 and found.count(REPLACED) >= 80 and found.count(None) <= 8


@needs_words
@pytest.mark.parametrize("question,old,new,expected", [
    ("кому сдаю гараж?", "Гараж сдаю Михаилу", "Михаил съехал, гараж теперь у Семёна", REPLACED),
    ("сколько мне должен Костя?", "Костя должен мне пять тысяч", "Костя вернул долг", REPLACED),
    ("во сколько я встаю?", "Встаю в шесть", "Встаю теперь в семь", REPLACED),
    ("когда у жены йога?", "Йога у жены по утрам", "Йогу жена перенесла на воскресенье", REPLACED),
    ("где принимает стоматолог?", "Стоматолог принимает на Мира пять", "Стоматолог переехал на Лесную", REPLACED),
    # О том же, но что это значит, решать не Симу.
    ("за сколько продаём участок?", "Участок продаём за миллион", "За участок уже просим восемьсот", LATER),
    ("когда отпуск?", "Отпуск в июле", "Отпуск перенесли", LATER),
    ("до какого месяца действует пропуск?", "Пропуск действует до мая", "Пропуск продлили до сентября", LATER)])
def test_a_change_is_seen(question, old, new, expected):
    assert compare(question, old, new) == expected


@needs_words
@pytest.mark.parametrize("question,old,new", [
    # чужое и другое
    ("у кого моя пила?", "Пилу одолжил Аркадию", "Аркадий продал свою дачу"),
    ("где живёт Костя?", "Костя живёт в Туле", "Костя теперь ездит в Калугу"),
    ("во сколько встаёт Вадим?", "Вадим встаёт в шесть", "Вадим ложится в десять"),
    # два разных ключа, две разные таблетки
    ("где ключ от подвала?", "Ключ от подвала под ковриком", "Ключ от вагончика перенесли в сейф"),
    ("где таблетки от давления?", "Таблетки от давления в тумбочке", "Таблетки от кашля переложил в аптечку"),
    # другая мера
    ("сколько весит велосипед?", "Велосипед весит девять кило", "Велосипеду уже двенадцать лет"),
    ("сколько стоит бензин?", "Бензин стоит пятьдесят", "Бензина осталось на сорок километров"),
    # событие, а не положение дел
    ("где стоит шкаф?", "Шкаф стоит в коридоре", "Шкаф купили в Икее"),
    ("когда отпуск?", "Отпуск в июле", "Про отпуск спрашивали в марте"),
    # ещё не случилось
    ("кому сдаю гараж?", "Гараж сдаю Михаилу", "Гараж продам весной"),
    ("сколько мне должен Костя?", "Костя должен мне пять тысяч", "Костя вернёт долг в пятницу"),
    # о прошлом спрашивают навсегда
    ("кто красил забор?", "Забор красил Толик", "Толик уехал на север"),
    ("сколько поднимается тесто?", "Тесто поднимается час", "Тесто убрал в холодильник"),
    # опечатка в глаголе: не понял — не утверждай
    ("где живёт Костя?", "Костя живёт в Туле", "Костя теперь хоидт в спортзал")])
def test_the_same_words_about_something_else(question, old, new):
    assert compare(question, old, new) is None


def test_without_the_dictionary_it_stays_silent(monkeypatch):
    monkeypatch.setattr(word_forms, "available", lambda: False)
    assert compare("кому сдаю гараж?", "Гараж сдаю Михаилу", "Гараж теперь у Семёна") is None


@needs_words
def test_what_a_question_waits_for():
    assert talk.wanted("до какого месяца действует пропуск?")[0] == "время"
    assert talk.wanted("в каком году построен дом?")[0] == "время"
    assert talk.wanted("почём бензин?")[0] == "число"
    assert talk.wanted("какой кофе беру?")[0] == "предмет"
    assert talk.found("когда гости?", "Гости приедут в воскресенье", same) == [3]
    assert talk.found("где стоматолог?", "Стоматолог переехал на Лесную", same) == [3]
    assert talk.found("где очки?", "Очки нашёл в последний раз", same) == []


# ------------------------------------------------------------------ в живой памяти

@pytest.fixture
def sym(tmp_path):
    import symbiont_core  # noqa: F401
    sym = life._open(tmp_path / "sim", False)
    yield sym
    sym.close()


def told(sym, *texts):
    for text in texts:
        sym.converse(text)
    return lambda question: sym.converse(question)["response"]


@needs_words
def test_the_new_comes_first_and_the_old_is_called_past(sym):
    answer = told(sym, "Гараж сдаю Михаилу", "Купил хлеб и молоко", "Михаил съехал, гараж теперь у Семёна",
                  "Семён съехал, пустил Рустама")("кому сдаю гараж?")
    # Последняя фраза не называет ни гаража, ни Михаила: до неё ведёт цепочка перемен.
    assert answer.index("Рустама") < answer.index("у Семёна") < answer.index("сдаю Михаилу")
    assert answer.count("Раньше ты говорил") == 2 and "хлеб" not in answer


@needs_words
def test_a_doubtful_change_is_named_but_decides_nothing(sym):
    ask = told(sym, "Участок продаём за миллион", "За участок уже просим восемьсот",
               "Удочки в сарае", "Удочки одолжил Матвею")
    for question, first, later in (("за сколько продаём участок?", "миллион", "восемьсот"),
                                   ("где удочки?", "в сарае", "Матвею")):
        answer = ask(question)
        assert answer.index(first) < answer.index("Позже ты говорил") < answer.index(later)


@needs_words
def test_what_stays_true_is_answered_plainly(sym):
    answer = told(sym, "Велосипед весит девять кило", "Велосипеду уже двенадцать лет")("сколько весит велосипед?")
    assert "девять кило" in answer and "Раньше" not in answer and "двенадцать" not in answer


@needs_words
def test_memory_keeps_both_and_the_model_sees_the_change(sym):
    ask = told(sym, "Гараж сдаю Михаилу", "Михаил съехал, гараж теперь у Семёна")
    before = {m.memory_id: (m.text, m.created_at, m.source) for m in sym.memory.visible_memories(50)}
    sym.mind.llm = probe = life.Probe()
    ask("кому сдаю гараж?")
    after = {m.memory_id: (m.text, m.created_at, m.source) for m in sym.memory.visible_memories(50)}
    assert "ПОТОМ СТАЛО ИНАЧЕ" in probe.prompt
    assert before and {key: after[key] for key in before} == before     # Закон, статья 5


@needs_words
def test_only_the_owner_can_change_the_answer(sym):
    ask = told(sym, "Гараж сдаю Михаилу")
    for source in ("symbiont", "microphone", "file"):
        sym.memory.remember("Михаил съехал, гараж теперь у Семёна", source=source)
    assert [m.text for m in sym.memory.owner_later(["гараж"], "2000")] == ["Гараж сдаю Михаилу"]
    assert "Раньше ты говорил" not in ask("кому сдаю гараж?")


# ------------------------------------------------------------------ полигон

def test_the_exam_asks_after_the_change():
    events = sorted(changes.plan(60, 3, neat=True), key=lambda event: (event.day, event.at))
    said = [event.text for event in events if isinstance(event, Say)]
    for old, new, question, *_ in change_story.CHANGED + change_story.STAYED:
        assert said.index(old) < said.index(new)
        asked = [event.day for event in events if isinstance(event, Ask) and event.question == question]
        assert asked and min(asked) > next(event.day for event in events
                                           if isinstance(event, Say) and event.text == new)
    assert changes.plan(60, 3) == changes.plan(60, 3)


@needs_words
def test_a_life_full_of_changes(tmp_path):
    result = life.live(changes.plan(45, seed=2, neat=True), tmp_path / "sim")
    verdicts = {kind: [a["verdict"] for a in result["asked"] if a["kind"].startswith(kind)]
                for kind in ("новое отменяет", "старое верно")}
    assert result["faults"] == [] and result["journal"]["ok"]
    assert verdicts["новое отменяет"].count("верно") >= 0.9 * len(verdicts["новое отменяет"]) > 0
    assert verdicts["старое верно"].count("верно") >= 0.9 * len(verdicts["старое верно"]) > 0
