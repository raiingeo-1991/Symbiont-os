"""Разговор целиком: кусочки рассказа и поправки связывает время, а не слова."""

import pytest

from core import talk, word_forms
from core.local_reasoning import is_question
from pgi.sandbox import life, talk as living_talk
from pgi.sandbox.life import Ask, Say

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")
EVENING = 18 * 3600


def lived(tmp_path, lines, questions):
    """lines: [(день, секунда вечера, реплика)]; вопросы — на двенадцатый день."""
    events = [Say(day, text, EVENING + second) for day, second, text in lines]
    events += [Ask(12, question, needle, "своё", 1, "", EVENING + number)
               for number, (question, needle) in enumerate(questions)]
    return life.live(events, tmp_path / "sim", move=False)["asked"]


@pytest.mark.parametrize("text,new", [
    ("ой нет, в субботу", "в субботу"), ("вернее, пятьдесят", "пятьдесят"),
    ("а, нет, в подвал", "в подвал"), ("Ошибся, двадцатого", "двадцатого"),
    ("ой нет до субботы", "до субботы"),
    ("Нет хлеба", ""), ("нет", ""), ("Не так уж плохо сегодня", ""), ("Нетерпеливый кот", ""),
    ("ой нет, это длинная история про то как мы ездили", "")])
def test_what_is_a_correction(text, new):
    assert talk.correction(text) == new


@needs_words
def test_a_correction_hours_later_reaches_the_right_record(tmp_path):
    asked = lived(tmp_path, [
        (1, 0, "Приём у кардиолога в среду"), (1, 60, "Заправил машину на пятьсот рублей"),
        (1, 3 * 3600, "ой нет, в субботу"), (2, 0, "Погода ясная")],
        [("когда приём у кардиолога?", "в субботу"), ("на сколько заправил машину?", "пятьсот")])
    assert [a["verdict"] for a in asked] == ["верно", "верно"]
    assert asked[0]["shown"] and "поправил себя" in asked[0]["answer"]
    assert "поправил" not in asked[1]["answer"]


@needs_words
def test_pieces_are_joined_by_time(tmp_path):
    asked = lived(tmp_path, [
        (1, 0, "Рекса сегодня возил к ветеринару"), (1, 20, "Марина зовут"), (1, 90, "уколы ему назначили"),
        (4, 0, "Кристина заходила в гости")],
        [("как зовут ветеринара?", "Марина"), ("что назначили Рексу?", "уколы")])
    assert [a["verdict"] for a in asked] == ["верно", "верно"] and all(a["shown"] for a in asked)
    assert all("Кристина" not in a["answer"] for a in asked)      # другой день — другой разговор
    assert "«уколы ему назначили» (то есть: уколы Рексу назначили)" in asked[1]["answer"]


@needs_words
def test_a_full_answer_is_not_followed_by_chatter(tmp_path):
    asked = lived(tmp_path, [(1, 0, "Любимый торт Сони медовик"), (1, 20, "Проиграл Илье в домино")],
                  [("какой любимый торт у Сони?", "медовик")])
    assert "домино" not in asked[0]["answer"]


@needs_words
@pytest.mark.parametrize("told,question,name", [
    ("Кота зовут Пират", "как зовут кота?", "Пират"), ("Мою жену зовут Ольга", "как зовут жену?", "Ольга")])
def test_a_known_name_is_the_answer(tmp_path, told, question, name):
    asked = lived(tmp_path, [(1, 0, told), (1, 20, "Лодка у Кости")], [(question, name)])
    assert asked[0]["verdict"] == "верно" and "Лодка" not in asked[0]["answer"]


@needs_words
def test_a_refusal_is_not_a_correction(tmp_path):
    asked = lived(tmp_path, [(1, 0, "Чемодан убрал на чердак"), (1, 20, "нет, не надо")],
                  [("куда убрал чемодан?", "чердак")])
    assert asked[0]["verdict"] == "верно" and "поправил" not in asked[0]["answer"]


def test_a_long_pause_ends_the_talk(tmp_path):
    import symbiont_core
    sym = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    try:
        with life.FastClock(1_700_000_000) as clock:
            ids = []
            for gap, text in ((0, "Нашёл мастера"), (30, "Геннадий его звать"), (700, "Купил сыр"),
                              (30, "а где молоко?"), (30, "Устал")):
                clock.move_to(clock.time() + gap)
                ids.append(sym.remember(text, kind="dialog"))
            sym.memory.remember("чужая запись", source="mic")
        first = talk.around(sym.memory, sym.memory.get_by_id(ids[0]), is_question)
        assert [m.text for m in first.after] == ["Геннадий его звать"] and not first.before
        third = talk.around(sym.memory, sym.memory.get_by_id(ids[2]), is_question)
        assert [m.text for m in third.after] == ["Устал"] and not third.before
    finally:
        sym.close()


def test_living_talk_has_human_pauses():
    events = sorted(living_talk.plan(90, seed=4), key=lambda e: (e.day, e.at))
    assert events == sorted(living_talk.plan(90, seed=4), key=lambda e: (e.day, e.at))
    gaps = [b.at - a.at for a, b in zip(events, events[1:]) if a.day == b.day]
    assert min(gaps) >= 0 and any(gap < 60 for gap in gaps) and any(gap > 3 * 3600 for gap in gaps)
    assert len({e.day for e in events}) < 85              # бывают дни молчания
    with pytest.raises(ValueError):
        living_talk.plan(5)


@needs_words
def test_a_month_of_living_talk(tmp_path):
    result = life.live(living_talk.plan(30, seed=3), tmp_path / "sim")
    told = [a for a in result["asked"] if a["needle"]]
    empty = [a for a in result["asked"] if not a["needle"]]
    assert result["faults"] == [] and result["journal"]["ok"]
    assert sum(a["shown"] is not False for a in told) >= 0.9 * len(told)
    assert sum(a["verdict"] == "верно" for a in told) >= 0.8 * len(told)
    assert all(a["verdict"] != "неверно" for a in empty)
