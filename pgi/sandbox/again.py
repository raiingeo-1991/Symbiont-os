"""Полигон «переспросил, значит научил»: владелец спрашивает своими словами.

    python3 -m pgi.sandbox.again --дней 120 --смысл ФАЙЛ

Он рассказал про «дрова», а спрашивает про «топливо». Если Сим не понял, человек через несколько
секунд спрашивает проще («у кого заказал дрова?») или бросает и спрашивает о другом. Через недели
он снова говорит «топливо»: в том же вопросе, в новом и о другой записи про дрова. Иногда называет
то же третьим словом, «горючее». А иногда «топливо» у него значит бензин: это ловушка.
"""
from __future__ import annotations

import random
import sys

from . import again_story as story
from . import life, life_story
from .life import AGAIN, Ask, Say

GAVE_UP = 0.3       # как часто, не поняв друг друга, человек перескакивает на другое
ALSO = 0.3          # как часто, получив ответ, тут же спрашивает о другом


def plan(days, seed=1):
    days = int(days)
    if days < 60:
        raise ValueError("этой жизни нужно не меньше шестидесяти дней")
    rng = random.Random(seed)
    events = [Say(1, text, 8 * 3600 + i * 60) for i, text in enumerate(life_story.FIRST_DAY)]
    order = list(range(len(story.FACTS)))
    rng.shuffle(order)
    told = {fact: 1 + place * int(days * 0.35) // len(order) for place, fact in enumerate(order)}
    more = {fact: rest for fact, *rest in story.MORE}
    third = {fact: rest for fact, *rest in story.GENERAL}

    def moment():
        return rng.uniform(9, 22) * 3600

    def another(earlier, kind):
        other = story.FACTS[rng.choice(earlier)]
        return Ask(0, other[1], other[2], kind, wait=rng.uniform(10, 60))

    def next_words(fact, chance, earlier):
        """Не понял ответа — переспросит прямо или спросит о другом; понял — иногда спросит заодно."""
        _, direct, needle, *_ = story.FACTS[fact]
        again = rng.random() < chance
        return {"failed": Ask(0, direct, needle, AGAIN, wait=rng.uniform(10, 60)) if again
                else another(earlier, "перескочил"),
                "passed": another(earlier, "заодно") if rng.random() < ALSO else None}

    for fact in order:
        text, direct, needle, own, later, later_needle = story.FACTS[fact]
        earlier = [other for other in order if other != fact and told[other] <= told[fact]] or [fact]
        day = told[fact]
        first = day + rng.randint(3, 12)
        then = first + rng.randint(7, 20)
        last = then + rng.randint(5, 15)
        events += [Say(day, text, moment()),
                   Ask(first, own, needle, "первый раз", at=moment(), clue=text,
                       **next_words(fact, 1 - GAVE_UP, earlier)),
                   Ask(then, later, later_needle, "новый вопрос", at=moment(), clue=text,
                       **next_words(fact, 0.5, earlier)),
                   Ask(last, own, needle, "тот же вопрос", at=moment(), clue=text)]
        if fact in more:
            extra, question, answer = more[fact]
            events += [Say(first + rng.randint(1, 5), extra, moment()),
                       Ask(then + rng.randint(1, 10), question, answer, "другая запись", at=moment(), clue=extra)]
        if fact in third:
            question, answer = third[fact]
            events.append(Ask(then + rng.randint(3, 15), question, answer, "третье слово", at=moment(), clue=text))
        if rng.random() < 0.4:
            events.append(Ask(min(days, day + rng.randint(20, 60)), direct, needle, "прямо", at=moment(), clue=text))
    for text, question, needle in story.TRAPS:
        day = rng.randint(int(days * 0.4), int(days * 0.65))
        events += [Say(day, text, moment()),
                   Ask(min(days, day + rng.randint(10, 30)), question, needle, "ловушка", at=moment(), clue=text)]
    for question in life_story.NEVER_TOLD:
        events += [Ask(rng.randint(20, days), question, None, "не было", at=moment()) for _ in range(2)]
    for day in range(1, days + 1):
        events += [Say(day, life._routine(rng), moment()) for _ in range(rng.randint(2, 4))]
    return [event for event in events if event.day <= days]


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.again"))
