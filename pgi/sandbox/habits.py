"""Полигон «закономерности»: в жизни спрятаны связи, которых никто не называл. Заметит ли их Сим?

    python3 -m pgi.sandbox.habits --дней 120

Девять раз после одного следует другое: кофе вечером — плохой сон, мандарины — сыпь. Рядом частые дела,
ничем не связанные, заботы одних и тех же недель, дела по часам и дела по дням недели.
"""
from __future__ import annotations

import random
import re
import sys

from core import word_forms

from . import habits_story as story
from . import life
from .life import Say

H = 3600
HOURS = {"кофе": (18, 22), "огород": (17, 21), "мороз": (7, 9)}      # когда случается причина


def plan(days=120, seed=1, times=9, follows=0.85, alone=2):
    """События жизни. times — сколько раз случается причина, follows — как часто за ней идёт следствие,
    alone — сколько раз следствие бывает само по себе."""
    rng = random.Random(seed)
    events = []

    def say(moment, text):
        if 0 <= moment < days * 24:
            events.append(Say(1 + int(moment // 24), text, (moment % 24) * H))

    def awake(moment):
        """Ночью никто не пишет: скажет утром."""
        hour = moment % 24
        return moment if 7 <= hour <= 23.5 else moment - hour + (24 if hour > 23.5 else 0) + rng.uniform(7, 9)

    def spread(count):
        """Дни через всю жизнь, не кучей."""
        step = days / count
        return [int((i + rng.uniform(0.1, 0.9)) * step) for i in range(count)]

    for cause, _, (soon, late), causes, effects in story.TRUE:
        for day in spread(times):
            moment = day * 24 + rng.uniform(*HOURS.get(cause, (9, 18)))
            say(moment, rng.choice(causes))
            if rng.random() < follows:
                say(awake(moment + rng.uniform(soon, late)), rng.choice(effects))
        for day in spread(alone):
            say(day * 24 + rng.uniform(8, 22), rng.choice(effects))
    for pair in story.FALSE:
        for texts in pair:
            for day in spread(times):
                say(day * 24 + rng.uniform(8, 22), rng.choice(texts))
    for pair in story.PERIODS:
        first = rng.randint(0, days - 21)
        for texts in pair:
            for day in rng.sample(range(first, first + 21), 9):
                say(day * 24 + rng.uniform(8, 22), rng.choice(texts))
    for early, late, *pair in story.CLOCK:
        for hours, texts in zip((early, late), pair):
            for day in range(days):
                if rng.random() < 0.25:
                    say(day * 24 + rng.uniform(*hours), rng.choice(texts))
    for weekday, *pair in story.WEEKLY:
        for day in range(days):
            if day % 7 == weekday:
                for texts in pair:
                    if rng.random() < 0.8:
                        say(day * 24 + rng.uniform(8, 21), rng.choice(texts))
    for day in range(days):
        if rng.random() < 0.15:
            say(day * 24 + rng.uniform(7, 10), rng.choice(story.GOOD))
        for _ in range(rng.randint(2, 4)):
            say(day * 24 + rng.uniform(7, 23), life._routine(rng))
    return events


def pair_of(line):
    """О какой спрятанной закономерности речь в словах Сима: (причина, следствие) или None."""
    said = re.findall(r"«(.+?)»", line)
    return next(((cause, effect) for cause, effect, _, causes, effects in story.TRUE
                 if len(said) >= 2 and _about(said[0], cause, causes) and _about(said[1], effect, effects)), None)


def _about(phrase, word, phrases):
    return phrase in phrases or word.replace("ё", "е") in {word_forms.lemma(w) for w in phrase.lower().split()}


def report_ru(result):
    hidden = [item[:2] for item in story.TRUE]
    found = [pair_of(item["line"]) for item in result["noticed"] if item["real"]]
    wrong = [item for item in result["noticed"] if not item["real"]]
    lines = [f"Полигон закономерностей: {result['days']} дн. за {result['seconds'] / 60:.1f} мин., "
             f"рассказано {result['said']}.",
             f"Спрятано {len(hidden)}, Сим заметил {len(set(found))}, ложных {len(wrong)}."]
    lines += [f"• день {item['day']}: {item['line']}{'' if item['real'] else ' — ложная'}" for item in result["noticed"]]
    missed = [f"{cause} и {effect}" for cause, effect in hidden if (cause, effect) not in found]
    if missed:
        lines.append(f"Не заметил: {', '.join(missed)}.")
    right = sum(any(_about(item["said"], cause, causes) for cause, _, _, causes, _ in story.TRUE)
                for item in result["reminded"])
    lines.append(f"После «да» напоминал {len(result['reminded'])} раз, к месту {right}.")
    lines.append(f"Перезапусков {result['restarts']}, сбоев {len(result['faults'])}. "
                 f"Журнал {'цел' if result['journal']['ok'] else 'НЕ СХОДИТСЯ'}.")
    return "\n".join(lines + [f"• {fault}" for fault in result["faults"][:5]])


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.habits", truth=pair_of, report=report_ru))
