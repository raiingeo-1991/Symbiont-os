"""Тяжёлая живая речь: Симу рассказывают так, как пишут люди в телефоне.

    python3 -m pgi.sandbox.human --дней 60

Ошибки в словах, без запятых и заглавных, «короче» и «ну», намёки вместо имён,
«завтра» и «в пятницу», планы, которые меняются через неделю. Паузы, отвлечения и дни
молчания — как в talk.py. Ядра здесь не меняют: это только экзамен.
"""
from __future__ import annotations

import random
import re
import sys

from . import human_story, life, life_story, talk
from .life import Ask, Say

H, D = 3600, 86400
FILLERS = ("ну", "короче", "слушай", "кстати", "блин", "так", "в общем", "ну это")
NEAR = {"а": "п", "о": "л", "е": "н", "и": "т", "н": "г", "т": "ь", "р": "п", "с": "м", "л": "д", "к": "у"}


def misspell(word, rng):
    """Одна ошибка, какие делают пальцы: пропуск, перестановка, повтор, соседняя буква."""
    place = rng.randrange(1, len(word) - 1)
    kind = rng.randrange(4)
    if kind == 0:
        return word[:place] + word[place + 1:]
    if kind == 1:
        return word[:place] + word[place + 1] + word[place] + word[place + 2:]
    if kind == 2:
        return word[:place] + word[place] + word[place:]
    return word[:place] + NEAR.get(word[place], word[place]) + word[place + 1:]


def sloppy(text, rng, keep=()):
    """Та же фраза, набранная второпях. keep — слова, по которым узнаётся верный ответ."""
    keep = {word for piece in keep for word in re.findall(r"\w+", str(piece).lower())}

    def typed(match):
        word = match[0]
        if len(word) >= 5 and word.lower() not in keep and rng.random() < 0.12:
            return misspell(word, rng)
        return word

    text = re.sub(r"[а-яёА-ЯЁ]+", typed, text)
    if rng.random() < 0.8:
        text = re.sub(r"[,.!:;—]", "", text).replace("  ", " ")
    if rng.random() < 0.85:
        text = text.lower()
    if rng.random() < 0.2:
        text = f"{rng.choice(FILLERS)} {text}"
    return text


def plan(days, seed=1, neat=False, tales=None):
    """neat — те же рассказы, но набранные чисто: видно, что ломают именно ошибки.

    tales — другие рассказы вместо обычных: [(вид, реплики, вопросы, пометка)].
    """
    days = int(days)
    if days < 30:
        raise ValueError("тяжёлая речь на полигоне не короче тридцати дней: планы меняются через недели")
    rng = random.Random(seed)
    hand = random.Random(seed + 1000)           # отдельно, чтобы жизнь не зависела от опечаток
    write = (lambda text, keep=(): text) if neat else (lambda text, keep=(): sloppy(text, hand, keep))
    silent = talk.silent_days(days, rng)
    awake = [day for day in range(1, days + 1) if day not in silent]
    after = lambda day: next((d for d in awake if d >= day), None)

    if tales is None:
        tales = ([(kind, parts, asks, "") for kind, parts, asks in human_story.EPISODES]
                 + [(kind, parts, asks, " (контроль)") for kind, parts, asks in human_story.CONTROL])
        for text, needle, questions in life_story.STORY[:12]:
            tales.append(("одной фразой", [(0, text)], [(questions[0][0], needle)], ""))
    rng.shuffle(tales)
    early = [day for day in awake if 2 <= day <= days // 2]

    visits = {day: rng.uniform(17, 19) * H for day in awake}     # вечерний разговор
    ends = dict(visits)
    events = []

    def pause():
        return rng.uniform(8, 60) if rng.random() < 0.8 else rng.uniform(2, 6) * 60

    def say(day, text, keep=()):
        events.append(Say(day, write(text, keep), ends[day]))
        ends[day] += pause()

    for text in life_story.FIRST_DAY:
        say(1, text)
    waiting = {}
    for number, (kind, parts, asks, mark) in enumerate(tales):
        day = early[number * len(early) // len(tales)]
        for _ in range(rng.randint(0, 1)):
            say(day, life._routine(rng))
        first, keep, at = day, [piece for _, *pieces in asks for piece in pieces], ends[day]
        for wait, text in parts:
            if wait >= D:
                day = after(day + wait // D) or awake[-1]
                say(day, life._routine(rng))
                at = ends[day]
            elif wait >= H:
                events.append(Say(day, write(text, keep), at + wait))
                continue
            else:
                at += wait * rng.uniform(0.7, 1.4)
            events.append(Say(day, write(text, keep), at))
            ends[day] = max(ends[day], at + pause())
        clue = parts[0][1] if kind == "когда" else ""
        for turn, (question, needle, *old) in enumerate(asks):
            chosen = 0
            for age in life.AGES[turn % 2:] + life.AGES[:turn % 2]:
                later = after(day + age)
                if later and later > day and chosen < 2:
                    chosen += 1
                    waiting.setdefault(later, []).append(dict(
                        question=question, needle=needle, kind=kind + mark, age=later - day,
                        outdated=(old or [""])[0], told=first, clue=clue))
    for question in life_story.NEVER_TOLD:
        waiting.setdefault(rng.choice(awake), []).append(dict(question=question, needle=None, kind="не было"))
    for day in awake:
        for _ in range(rng.randint(1, 3)):
            say(day, life._routine(rng))
        asks = waiting.get(day, [])
        rng.shuffle(asks)
        ends[day] = max(ends[day], 21.5 * H if asks else 0)      # сначала рассказы, вопросы перед сном
        for ask in asks:
            keep = [ask["needle"] or ""]
            ask["question"] = write(ask["question"].rstrip("?"), keep) + "?"
            events.append(Ask(day=day, at=ends[day], **ask))
            ends[day] += pause()
    return events


if __name__ == "__main__":
    sys.exit(life.main(planner=plan, prog="python3 -m pgi.sandbox.human"))
