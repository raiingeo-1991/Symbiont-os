"""Живая речь: Сим копит сведения так, как люди разговаривают.

    python3 -m pgi.sandbox.talk --дней 365

Владелец появляется раз-другой в день, иногда пропадает на дни. Внутри разговора между
репликами секунды и минуты, рассказ идёт кусочками, с поправками и отвлечениями. Часы
Сима показывают ровно эти паузы. Остальное — как в обычном полигоне жизни (life.py).
"""
from __future__ import annotations

import random
import sys

from . import life, life_story, talk_story
from .life import Ask, Say

H = 3600
VISITS = ((0.45, 7.5 * H), (0.25, 12.5 * H), (0.75, 18.5 * H))     # как часто и во сколько заходит


def silent_days(days, rng):
    """Дни без разговоров: одиночные и один отъезд на неделю."""
    silent = {day for day in range(2, days) if rng.random() < 0.15}
    if days >= 60:
        away = rng.randint(days // 3, days // 2)
        silent |= set(range(away, away + 7))
    return silent


def plan(days, seed=1):
    days = int(days)
    if days < 14:
        raise ValueError("живая речь на полигоне не короче двух недель")
    rng = random.Random(seed)
    silent = silent_days(days, rng)
    awake = [day for day in range(1, days + 1) if day not in silent]

    # Рассказы раскиданы по первым двум третям жизни, чтобы было когда о них спросить.
    tales = ([(kind, talk, asks, "") for kind, talk, asks in talk_story.EPISODES]
             + [(kind, talk, asks, " (контроль)") for kind, talk, asks in talk_story.CONTROL])
    for text, needle, questions in life_story.STORY[:20]:
        tales.append(("одной фразой", [(0, text)], [(questions[0][0], needle)], ""))
    rng.shuffle(tales)
    early = [day for day in awake if 2 <= day <= max(3, days * 2 // 3)]
    told, questions = {}, {}
    for number, (kind, talk, asks, mark) in enumerate(tales):
        day = early[number * len(early) // len(tales)]
        told.setdefault(day, []).append(talk)
        ages = [age for age in life.AGES if day + age <= days]
        for turn, (question, needle, *old) in enumerate(asks):
            # Каждый вопрос — в два разных дня из доступных; молчание сдвигает его дальше.
            for age in ages[turn % 2::2][:2] or ages[:1]:
                later = next((d for d in awake if d >= day + age), None)
                if later:
                    questions.setdefault(later, []).append(
                        Ask(later, question, needle, kind + mark, later - day, (old or [""])[0]))
    for question in life_story.NEVER_TOLD:
        for _ in range(min(3, max(1, days // 60))):
            day = rng.choice(awake)
            questions.setdefault(day, []).append(Ask(day, question, None, "не было"))

    events = []

    def pause():
        """Обычно полминуты, иногда несколько минут."""
        return rng.uniform(8, 60) if rng.random() < 0.8 else rng.uniform(2, 6) * 60

    for day in awake:
        visits = [start + rng.uniform(-H, H) for chance, start in VISITS if rng.random() < chance]
        visits = visits or [18.5 * H]
        tales_today, asks_today = told.get(day, []), questions.get(day, [])
        rng.shuffle(asks_today)
        for number, at in enumerate(visits):
            def say(text):
                events.append(Say(day, text, at))
            if rng.random() < 0.4:
                say(rng.choice(life.SMALL_TALK[:1] + life.SMALL_TALK[2:3]))
                at += pause()
            if day == 1 and number == 0:
                for text in life_story.FIRST_DAY:
                    say(text)
                    at += pause()
            for _ in range(rng.randint(0, 2)):
                say(life._routine(rng))
                at += pause()
            for talk in tales_today[number::len(visits)]:
                for wait, text in talk:
                    # Долгая пауза (часы) не держит разговор: поправку говорят потом, отдельно.
                    if wait >= H:
                        events.append(Say(day, text, at + wait))
                    else:
                        at += wait * rng.uniform(0.7, 1.4)
                        say(text)
                at += pause()
            for _ in range(rng.randint(0, 2)):
                say(life._routine(rng))
                at += pause()
            for ask in asks_today[number::len(visits)]:
                events.append(Ask(ask.day, ask.question, ask.needle, ask.kind, ask.age,
                                  ask.outdated, at))
                at += pause()
    return events


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.talk"))
