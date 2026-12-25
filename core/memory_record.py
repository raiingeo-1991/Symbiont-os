"""Canonical MemoryRecord value object."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Any, Dict, List, Optional

from core.asking import news


@dataclass
class MemoryRecord:
    memory_id: str
    text: str
    kind: str
    importance: int
    created_at: str
    updated_at: str
    source: str = "internal"
    project: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    recall_count: int = 0
    last_recall: Optional[str] = None
    # Мысль целиком, если сказано куском или латиницей: «машина опять не заводится». Это не запись, а понятое рядом
    # с ней: наружу не уходит и стирается, когда владелец забывает то, из чего понято (таблица thoughts).
    whole = ""

    def export(self):
        return asdict(self)


SHOWN = "document"      # источник записи: текст, который владелец вставил, а не сказал сам


def is_shown(text):
    """В этом тексте несколько строк? Говорят и набирают одной строкой, а письмо, список или вывод программы вставляют.

    Кто его написал, не видно, поэтому он не речь владельца: ни правила, ни имени, ни дел из него не берётся.
    """
    return len(str(text).strip().splitlines()) > 1


LONG = 4000             # знаков, около двух страниц: столько же принимает и веб-чат


def in_sight(text):
    """Начало длинного текста, над которым Сим думает сам.

    Правила сравнивают слово с каждым словом, и вставленная таблица на сорок тысяч знаков подвешивала бы его на
    каждом следующем вопросе. Запись, поиск, проверка на беду и модель по-прежнему берут текст целиком.
    """
    text = str(text)
    if len(text) <= LONG:
        return text
    return text[:LONG].rsplit(None, 1)[0] if len(text[:LONG].split()) > 1 else text[:LONG]


_ASKED = ContextVar("слова вопроса, на который Сим сейчас отвечает", default=())


@contextmanager
def asked_about(words):
    """Пока Сим отвечает, длинные записи читаются с места, где речь об этих словах."""
    token = _ASKED.set(tuple(words))
    try:
        yield
    finally:
        _ASKED.reset(token)


def thought(record):
    """Мысль целиком, если сама запись — кусок, а если нет — её слова."""
    text = getattr(record, "whole", "") or record.text
    return _place(text, _ASKED.get()) if len(text) > LONG and _ASKED.get() else text


@lru_cache(maxsize=256)
def _place(text, words):
    """Длинный текст с того предложения, где больше всего слов вопроса: ответ бывает и на десятой странице."""
    low = text.lower().replace("ё", "е")
    starts = {word.lower().replace("ё", "е")[:max(4, len(word) - 2)] for word in words}
    if len(low) != len(text):
        return text
    best = max(re.finditer(r"[^.!?\n]{1,1000}", low), key=lambda part: sum(start in part[0] for start in starts), default=None)
    return text[best.start():].lstrip() if best else text


def meant(record):
    """Что этой записью рассказано: из «приехал Марек, что приготовить?» — «приехал Марек». Вопрос остаётся собой."""
    text = in_sight(thought(record))
    return news(text) or text
