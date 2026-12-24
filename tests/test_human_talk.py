"""Тяжёлая живая речь на полигоне: экзамен честный, повторимый и ядра не трогает."""

import datetime
import random

import pytest

from pgi.sandbox import human, human_story, life
from pgi.sandbox.life import Ask, Say


def test_dates_are_counted_from_the_day_of_the_story():
    tuesday = datetime.date(2026, 12, 22)
    assert life.date_answer("@1", tuesday) == "23.12|23 декабря"
    assert life.date_answer("@-2", tuesday) == "20.12|20 декабря"
    assert life.date_answer("@пт", tuesday) == "25.12|25 декабря"
    assert life.date_answer("@вт", tuesday) == "29.12|29 декабря"
    assert life.date_answer("@11", tuesday) == "02.01|2 января"
    assert life.date_answer("в сумке", tuesday) == "в сумке" and life.date_answer(None, tuesday) is None


def test_judge_wants_the_very_date():
    ask = Ask(5, "когда?", "02.01|2 января", "когда")
    assert life.judge("Это было 2 января.", ask) == "верно"
    assert life.judge("С твоих слов (22.01 10:00): «Завтра еду»", ask) != "верно"
    assert life.judge("С твоих слов: «12 января»", ask) != "верно"
    assert life.judge("Точного ответа не помню. Ещё (02.01 17:00): «Купил сыр»", ask) != "верно"


def test_sloppy_text_keeps_the_answer_readable():
    rng = random.Random(1)
    text = "Отдал велосипед в ремонт на Садовую, квитанция в бардачке"
    made = {human.sloppy(text, rng, keep=("в бардачке",)) for _ in range(200)}
    assert len(made) > 50 and all("бардачке" in line.lower() for line in made)
    assert any("велосипед" not in line.lower() for line in made)


def test_life_is_repeatable_and_mistakes_do_not_change_it():
    assert human.plan(60, 3) == human.plan(60, 3)
    neat, typed = human.plan(60, 3, neat=True), human.plan(60, 3)
    assert [(e.day, type(e)) for e in neat] == [(e.day, type(e)) for e in typed]
    assert any(a != b for a, b in zip(neat, typed))
    with pytest.raises(ValueError):
        human.plan(10)


def test_questions_come_after_the_whole_story():
    for seed in range(5):
        events = sorted(human.plan(60, seed, neat=True), key=lambda e: (e.day, e.at))
        said = [e.text for e in events if isinstance(e, Say)]
        for kind, parts, asks in human_story.EPISODES + human_story.CONTROL:
            assert all(text in said for _, text in parts), kind
            last = max(e.day for e in events if isinstance(e, Say) and e.text == parts[-1][1])
            for question, *_ in asks:
                days = [e.day for e in events if isinstance(e, Ask) and e.question == question]
                assert days and min(days) > last, question


def test_a_month_of_heavy_talk(tmp_path):
    result = life.live(human.plan(40, seed=2), tmp_path / "sim")
    assert result["faults"] == [] and result["journal"]["ok"]
    assert {"намёк", "когда", "передумал", "всё сразу"} <= {a["kind"] for a in result["asked"]}
    assert "Полигон" in life.report_ru(result)
