"""Полигон «полки»: что я люблю, чего хочу, что надо сделать и чем занят.

    python3 -m pgi.sandbox.shelves --дней 90

Владелец никогда не говорит «запиши в цели». Он говорит «хочу накопить на лодку», а через месяц
«накопил, завтра покупаю». Рядом чужие желания, минутное «хочу спать» и «надоело», где «надо» только
по буквам. На вопрос «какие у меня цели?» должны прийти свои, ещё не закрытые, и ничего лишнего.
"""
from __future__ import annotations

import random
import sys

from . import life
from . import shelves_story as story
from .life import Ask, Say

SHELVES = {"люблю": "LIKES", "не люблю": "DISLIKES", "цели": "GOALS", "дела": "TASKS"}


def plan(days=90, seed=1):
    days = int(days)
    if days < 60:
        raise ValueError("этой жизни нужно не меньше шестидесяти дней")
    rng = random.Random(seed)
    events, told = [], {}
    half = days // 2

    def moment():
        return rng.uniform(8, 22) * 3600

    for shelf, name in SHELVES.items():
        told[shelf] = []
        for text, sign, ending in getattr(story, name):
            day = rng.randint(1, half)
            over = day + rng.randint(8, half - 5) if ending else None
            told[shelf].append((day, over, sign))
            events.append(Say(day, text, moment()))
            if ending:
                events.append(Say(over, ending, moment()))
    for shelf, decoys in story.DECOYS.items():
        for text, sign in decoys:
            day = rng.randint(1, days * 2 // 3)
            events.append(Say(day, text, moment()))
            told[shelf].append((day, 0, sign))              # 0 — не об этом с самого начала
    for check in (days // 3, days // 2 + 5, days * 3 // 4, days):
        for shelf, questions in story.QUESTIONS.items():
            must = tuple(sign for day, over, sign in told[shelf] if day < check and (over is None or over > check))
            wrong = tuple(sign for day, over, sign in told[shelf]
                          if day < check and over is not None and over < check and sign not in must)
            events.append(Ask(check, rng.choice(questions), None, shelf, at=23 * 3600, must=must, wrong=wrong))
    for _, questions, news, steps in story.PROJECTS:
        day = rng.randint(2, 10)
        for step in steps:
            events.append(Say(day, step, moment()))
            day += rng.randint(4, half // len(steps))
        for question in rng.sample(questions, 2):
            events.append(Ask(rng.randint(day, days), question, news, "проекты", at=moment(), clue=steps[-1]))
    for day in range(1, days + 1):
        events += [Say(day, life._routine(rng), moment()) for _ in range(rng.randint(2, 4))]
    return events


def report_ru(result):
    lines = [f"Полигон полок: {result['days']} дн. за {result['seconds'] / 60:.1f} мин., рассказано {result['said']}."]
    for shelf in SHELVES:
        rows = [item for item in result["asked"] if item["kind"] == shelf]
        named, whole = sum(len(item["named"]) for item in rows), sum(item["of"] for item in rows)
        lines.append(f"{shelf:<9} назвал {named} из {whole}, лишнего {sum(len(item['wrong']) for item in rows)}")
    rows = [item for item in result["asked"] if item["kind"] == "проекты"]
    lines.append(f"{'проекты':<9} последняя новость первой {sum(item['verdict'] == 'верно' for item in rows)} из {len(rows)}")
    lines.append(f"Сбоев {len(result['faults'])}. Журнал {'цел' if result['journal']['ok'] else 'НЕ СХОДИТСЯ'}.")
    return "\n".join(lines + [f"• {fault}" for fault in result["faults"][:5]])


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.shelves", report=report_ru))
