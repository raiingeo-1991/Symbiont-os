"""Формы русских слов для поиска по памяти: «ребёнок» находит «дети», «пёс» находит «псом».

Необязательная помощь: нужен пакет pymorphy3 (pip install pymorphy3). Без него функция
возвращает пустой список, и поиск работает по основам слов, как раньше. Сеть не нужна.
Память и индекс не меняются: расширяется только запрос.

Идея брать словарные формы и все варианты разбора подсмотрена в библиотеке assoc
проекта Ava (Artemy Voikhansky, MIT): https://github.com/artemyvo/ProjectAva
"""

from __future__ import annotations

import re
from functools import lru_cache

# Местоимения, союзы и предлоги не расширяем: они есть почти в каждой записи.
CONTENT_POS = frozenset({"NOUN", "ADJF", "ADJS", "COMP", "VERB", "INFN"})
MIN_PARSE_SCORE = 0.1
MAX_FORMS = 60
_RUSSIAN_WORD = re.compile(r"[а-яё]{3,}")


@lru_cache(maxsize=1)
def _analyzer():
    try:
        import pymorphy3
        return pymorphy3.MorphAnalyzer()
    except Exception:
        return None


def available() -> bool:
    return _analyzer() is not None


@lru_cache(maxsize=4096)
def forms_of(word: str) -> tuple[str, ...]:
    """Другие формы слова, с «ё» и с «е»; пусто, если словаря нет или слово служебное."""
    word = str(word or "").lower()
    if not _RUSSIAN_WORD.fullmatch(word):
        return ()
    analyzer = _analyzer()
    if analyzer is None:
        return ()
    forms: dict[str, None] = {}
    for parse in analyzer.parse(word):
        if parse.score < MIN_PARSE_SCORE or str(parse.tag.POS) not in CONTENT_POS:
            continue
        for form in parse.lexeme:
            if str(form.tag.POS) in CONTENT_POS:
                forms.setdefault(form.word)
                forms.setdefault(form.word.replace("ё", "е"))
    forms.pop(word, None)
    return tuple(forms)[:MAX_FORMS]


def same_word(first: str, second: str) -> bool:
    """Формы одного слова: «ребёнок» и «дети». Без словаря — всегда False."""
    second = str(second or "").lower().replace("ё", "е")
    return second in forms_of(str(first or "").lower())
