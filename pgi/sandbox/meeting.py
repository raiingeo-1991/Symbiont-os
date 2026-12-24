"""Полигон «знакомство»: человек рассказывает о себе между делом и сразу проверяет, запомнил ли Сим.

    python3 -m pgi.sandbox.meeting --дней 30 --зерно 3

Одна жизнь — один человек (их восемь, выбирает зерно). Рядом он рассказывает о других: напарник живёт в
другом городе, соседке семьдесят. На «где я живу?» должно прийти своё. Половина вопросов без «?».
"""
from __future__ import annotations

import random
import sys

from . import life
from . import meeting_story as story
from .life import Ask, Say

EARLY = 6           # знакомятся в первые дни
LIST, SELF = "обо мне", "о Симе"


def plan(days=30, seed=1):
    days = int(days)
    if days < 24:
        raise ValueError("знакомству нужно не меньше двадцати четырёх дней: у человека успевает что-то измениться")
    rng = random.Random(seed)
    names = list(story.PEOPLE)
    name = names[(seed - 1) % len(names)]
    told, decoys, must, wrong = story.PEOPLE[name]
    events = [Say(1, "привет", 9 * 3600)]
    day, clock = 1, 9.1 * 3600
    changed = {ask[0].lower().rstrip("?"): when for _, asks, when in told if when for ask in asks}

    def at():
        return rng.uniform(9, 21) * 3600

    for text, asks, when in told:
        if when:
            events.append(Say(when, text, at()))
        else:
            day = min(EARLY, day + (rng.random() < 0.4))
            clock = clock + rng.uniform(30, 400) if clock < 20 * 3600 else 9 * 3600
            events.append(Say(day, text, clock))
        for number, ask in enumerate(asks):
            question, needle, outdated = (*ask, "")[:3]
            # Сразу же и через недели; о том, что изменилось, старый вопрос задаётся только до перемены.
            until = changed.get(question.lower().rstrip("?"), days + 1) if not when else days + 1
            if not when and number == 0:
                clock += rng.uniform(20, 90)
                events.append(Ask(day, question, needle, "сразу", at=clock))
            later = rng.randint((when or EARLY) + 1, max((when or EARLY) + 1, min(days, until - 1)))
            events.append(Ask(later, question, needle, "потом" if not when else "перемены", age=later - (when or day),
                              outdated=outdated, at=at()))
    for text in decoys:
        events.append(Say(rng.randint(2, days - 4), text, at()))
    for number, question in enumerate(story.ABOUT):
        events.append(Ask(days - number % 2, question, None, LIST, at=(21.5 + number / 10) * 3600, must=must, wrong=wrong))
    events += [Ask(rng.randint(2, days), question, needle, SELF, at=at()) for question, needle in story.SELF]
    for day in range(2, days + 1):
        events += [Say(day, life._routine(rng), at()) for _ in range(rng.randint(1, 3))]
    return events


def report_ru(result):
    lines = [f"Полигон знакомства: {result['days']} дн. за {result['seconds'] / 60:.1f} мин., рассказано {result['said']}."]
    for kind in ("сразу", "потом", "перемены", SELF):
        rows = [item for item in result["asked"] if item["kind"] == kind]
        if rows:
            hedged = sum(item["verdict"] == "верно" and "точного ответа не помню" in item["answer"].lower() for item in rows)
            lines.append(f"{kind:<9} верно {sum(item['verdict'] == 'верно' for item in rows)} из {len(rows)}"
                         + (f", из них с оговоркой {hedged}" if hedged else ""))
    rows = [item for item in result["asked"] if item["kind"] == LIST]
    lines.append(f"{LIST:<9} назвал {sum(len(item['named']) for item in rows)} из {sum(item['of'] for item in rows)}, "
                 f"чужого {sum(len(item['wrong']) for item in rows)}")
    lines.append(f"Сбоев {len(result['faults'])}. Журнал {'цел' if result['journal']['ok'] else 'НЕ СХОДИТСЯ'}.")
    return "\n".join(lines + [f"• {fault}" for fault in result["faults"][:5]])


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.meeting", report=report_ru))
