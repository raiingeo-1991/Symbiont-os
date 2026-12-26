"""Кому верить: чьи слова раньше подтвердились, а чьи нет.

Сим не выставляет оценок людям и не выдумывает процентов. Он помнит, что о них сказал владелец: «Петя соврал»,
«врач оказался прав», и напоминает об этом рядом с их новыми словами. Чужой приговор («Катя говорит, что Петя
соврал») не считается. Отдельной записи о людях нет: всё берётся из памяти, и удалённое владельцем исчезает и здесь.
"""
from __future__ import annotations

import re
from collections import namedtuple
from functools import lru_cache

from . import frames, word_forms
from .asking import news

Verdict = namedtuple("Verdict", "who true")
_WRONG = {"соврать", "врать", "наврать", "солгать", "лгать", "обмануть", "обманывать", "ошибиться", "ошибаться", "напутать",
          "перепутать", "выдумать"}
_MAYBE = re.compile(r"врал|врё|врет|врут|солга|лга|лжё|лжет|обман|ошиб|напута|перепута|выдума|прав")
_RIGHT = re.compile(r"\b(?:оказал(?:ся|ась|ись|ось)|был[аи]?)\s+(не\s?)?прав[аы]?\b|\b(не\s?)?прав[ыа]?$")
_TRUTH = re.compile(r"\b(?:сказал[аи]?|говорил[аи]?|говорит|говорят)\s+(не)?правду\b")
_NOBODY = {"я", "мы", "ты", "вы", "он", "она", "они", "кто", "все", "никто"}


def _who(words):
    """О ком речь: подлежащее в начальной форме. Местоимение — никто: гадать, кто «он», нельзя."""
    for word in words:
        if word in _NOBODY:
            return ""
        if (word_forms.is_name(word) or word_forms.is_noun(word)) and word_forms.can_be(word, "nomn"):
            return word_forms.name_lemma(word) if word_forms.is_name(word) else word_forms.lemma(word)
    return ""


def speaker(intro):
    """«Бабки на лавочке рассказывали» -> «бабка», «по словам Пети» -> «петя», «мне сказали» -> пусто."""
    words = re.findall(r"[а-я-]+", str(intro).lower().replace("ё", "е"))
    if words[:2] in (["по", "словам"], ["со", "слов"]) and len(words) > 2:
        return word_forms.name_lemma(words[2]) if word_forms.is_name(words[2]) else word_forms.lemma(words[2])
    return _who(words)


@lru_cache(maxsize=16384)
def verdict(text):
    """(кто, прав ли) — если владелец сам сказал, что человек был прав или неправ. Иначе None."""
    low = str(text or "").lower().replace("ё", "е").strip(" .!")
    if not _MAYBE.search(low) or not word_forms.available() or re.match(r"(?:если|когда)\b", low):
        return None
    main = re.split(r",\s?(?:что|будто)\b|:", low, maxsplit=1)[0].strip()      # «Катя говорит, что Петя соврал» — о Кате
    words = re.findall(r"[а-я-]+", main)
    who = _who(words)
    if not who:
        return None
    for at, word in enumerate(words):
        if str(getattr(word_forms.best_tag(word), "POS", "")) == "VERB" and word_forms.lemma(word) in _WRONG:
            return Verdict(who, words[at - 1] == "не" if at else False)
    said = _TRUTH.search(main)
    if said:
        return Verdict(who, not said[1])
    right = _RIGHT.search(main)
    if right and not (right[0].endswith("права") and len(words) > 2 and right[0] == "права"):
        return Verdict(who, not (right[1] or right[2]))
    return None


def book(records):
    """{кто: {True: [записи], False: [записи]}} — только по словам владельца, новые последними."""
    found, seen = {}, set()
    for record in sorted(records or [], key=lambda r: str(getattr(r, "created_at", ""))):
        if str(getattr(record, "source", "") or "human") not in ("human", "night_worker"):
            continue
        for sentence in re.split(r"(?<=[.!?…])\s+|\n+", news(str(getattr(record, "text", "")))):
            one = verdict(sentence)
            key = (sentence.lower().strip(" .!"), str(getattr(record, "created_at", ""))[:10])
            if one and key not in seen:
                seen.add(key)
                found.setdefault(one.who, {True: [], False: []})[one.true].append(record)
    return found


def _times(count):
    if not count:
        return "ни разу"
    return f"{count} раза" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else f"{count} раз"


def remember(intro, records, when=str):
    """Что Сим помнит о том, чьи это слова: «Петя: неправда 1 раз, правда ни разу. …». Нечего помнить — пусто."""
    who = speaker(intro)
    past = book(records).get(who) if who else None
    if not past:
        return ""
    last = max(past[True] + past[False], key=lambda r: str(r.created_at))
    return (f"{who.capitalize()}: неправда {_times(len(past[False]))}, правда {_times(len(past[True]))}. "
            f"Последнее ({when(last.created_at)}): «{str(last.text).strip().rstrip('.')}»")


def of_record(record, records, when=str):
    """То же для целой записи: «Петя утверждает, что земля плоская»."""
    intro = next((frame.intro for _, frame in frames.read(getattr(record, "text", "")) if frame.kind == frames.TOLD), "")
    return remember(intro, records, when) if intro else ""
