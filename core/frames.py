"""В какой рамке сказано: сам знает, пересказывает или знает, что это неправда.

«Насос сломался» — о насосе. «Петя говорит, что насос сломался» — о Пете: про насос известно только с его слов.
«Петя соврал, что насос сломался» — о насосе не известно ничего. Без рамки все три фразы становятся одним
и тем же фактом, и противоречивые факты уживаются рядом.

Модуль только читает рамку. Что с ней делать, решает тот, кто спросил: правила делают условный вывод.
"""
from __future__ import annotations

import re
from collections import namedtuple
from functools import lru_cache

from . import word_forms

TOLD = "told"           # чужие слова: может, правда, а может, и нет
DENIED = "denied"       # владелец сам говорит, что это не так или что такого не говорили

Frame = namedtuple("Frame", "kind intro")       # intro — кто и как сказал: «Петя утверждает»
OWN = Frame(None, "")

_TELL = {"сказать", "говорить", "рассказать", "рассказывать", "утверждать", "сообщить", "сообщать", "писать", "написать",
         "уверять", "заверять", "клясться", "поклясться", "считать", "думать", "полагать", "заявить", "заявлять",
         "передать", "передавать", "жаловаться", "пожаловаться", "твердить", "болтать", "намекать", "намекнуть"}
_LIE = {"соврать", "врать", "наврать", "солгать", "лгать", "выдумать", "выдумывать"}
_HEAR = {"слышать", "услышать", "прочитать", "читать"}
_MAYBE = re.compile(r"(?:сказа|говор|расск|утвержд|сообщ|писа|пиш|увер|завер|кля|счита|дума|полага|заяв|переда|жалу|жалов|тверд|"
                    r"болта|намек|врал|врё|врет|врут|лга|лжё|лжет|лгут|выдум|придум|сочин|слыш|чита|якобы|дескать|словам|слов\b)")
_SENTENCE = re.compile(r"(?<=[^\d\s][.!?…])\s+|\n+")
_BACK = re.compile(r",\s*(?:а|но)\s+(?=(?:я|мы)\b)", re.IGNORECASE)         # «…, а я проверил»: снова говорит владелец
_THAT = re.compile(r",\s?(?:что|будто|мол|дескать|якобы)\b|:", re.IGNORECASE)
_BY_WORDS = re.compile(r"^\s*((?:по\s+словам|со\s+слов)\s+[^,:]{2,40}?)\s*[,:]\s*(?=\S)", re.IGNORECASE)
_THEY_SAY = re.compile(r"^\s*(говорят|поговаривают|пишут)\s*,?\s+(?=\S)", re.IGNORECASE)
_ALLEGEDLY = re.compile(r"\b(якобы|дескать)\b", re.IGNORECASE)
_LINK = re.compile(r"^[\s,:]*(?:(?:что|будто|мол|дескать|якобы)\b)?[\s,:]*", re.IGNORECASE)
_ME = {"я", "мы"}


def _own(words, verb_tag):
    """Говорит сам владелец: «я сказал», «сказал жене» (без подлежащего и не «сказали»)."""
    if _ME & set(words):
        return True
    if any(word_forms.can_be(word, "nomn") and (word_forms.is_noun(word) or word_forms.is_name(word)) for word in words) \
            or {"он", "она", "они", "кто-то", "все"} & set(words):
        return False
    return str(verb_tag.number) != "plur" and str(verb_tag.person) != "3per"


def _of_intro(intro):
    """Рамка по словам перед «что»: «Петя вчера сказал»."""
    words = re.findall(r"[а-яё-]+", intro.lower().replace("ё", "е"))
    for at, word in enumerate(words):
        tag = word_forms.best_tag(word)
        if str(getattr(tag, "POS", "")) != "VERB":
            continue
        verb, no = word_forms.lemma(word), at > 0 and words[at - 1] == "не"
        if verb in _HEAR:
            return Frame(DENIED if no else TOLD, intro)
        if verb in _LIE:
            return Frame(TOLD if no else DENIED, intro)
        if verb in _TELL:
            if _own(words[:at] + words[at + 1:], tag):
                return OWN
            return Frame(DENIED if no else TOLD, intro)
    return OWN


def _of_sentence(sentence):
    if not _MAYBE.search(sentence.lower()):
        return OWN
    by_words = _BY_WORDS.match(sentence)
    if by_words:
        return OWN if re.search(r"\bмо(?:им|их)\b", by_words[1].lower()) else Frame(TOLD, by_words[1])
    that = _THAT.search(sentence)
    if that and sentence[that.end():].strip():
        frame = _of_intro(sentence[:that.start()].strip())
        if frame.kind:
            return frame
    they = _THEY_SAY.match(sentence)
    if they:
        return Frame(TOLD, they[1])
    alleged = _ALLEGEDLY.search(sentence)
    return Frame(TOLD, alleged[1]) if alleged else OWN


@lru_cache(maxsize=16384)
def read(text):
    """((часть фразы, рамка), …). Одна часть с пустой рамкой — всё сказано от себя."""
    text = str(text or "")
    if not word_forms.available() or not _MAYBE.search(text.lower()):
        return ((text, OWN),)
    parts = []
    for sentence in _SENTENCE.split(text):
        pieces = _BACK.split(sentence)
        parts += [(piece, _of_sentence(piece)) for piece in pieces if piece.strip()]
    return tuple(parts) or ((text, OWN),)


def is_told(record):
    """Вся запись — пересказ чужих слов."""
    parts = read(getattr(record, "text", ""))
    return bool(parts) and all(frame.kind for _, frame in parts)


def own(text):
    """Только то, что владелец сказал от себя: «Меня зовут Мамед», но не «Марина сказала, что меня зовут Олег»."""
    parts = read(text)
    if not any(frame.kind for _, frame in parts):
        return str(text or "")
    return " ".join(part.strip() for part, frame in parts if not frame.kind)


def inside(part, frame):
    """Чужие слова без того, кто их передал: «Жена сказала, что надо купить хлеб» — «надо купить хлеб»."""
    part = part.strip()
    if not frame.intro or not part.startswith(frame.intro):
        return part
    return _LINK.sub("", part[len(frame.intro):])


def heard(text):
    """[чужие слова], которым владелец сам не отказал в правде."""
    return [inside(part, frame) for part, frame in read(text) if frame.kind == TOLD]


def label(record):
    """Подпись к записи, которая целиком о чужих словах, или ""."""
    if not is_told(record):
        return ""
    kinds = {frame.kind for _, frame in read(record.text)}
    return "владелец говорит, что это неправда" if kinds == {DENIED} else "чужие слова, владелец их не подтверждал"
