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


@lru_cache(maxsize=8192)
def _lemmas(word: str) -> frozenset:
    """Начальные формы известного словарю слова («ё» как «е»); пусто, если слово незнакомо."""
    analyzer = _analyzer()
    if analyzer is None or not _RUSSIAN_WORD.fullmatch(word) or not analyzer.word_is_known(word):
        return frozenset()
    return frozenset(parse.normal_form.replace("ё", "е") for parse in analyzer.parse(word)
                     if parse.score >= MIN_PARSE_SCORE)


_ENDING = re.compile(r"(ться|ть|ти|ый|ий|ой|[аеиоуыэюяьй])$")


@lru_cache(maxsize=8192)
def _stem(word: str) -> tuple[str, str]:
    """(начальная форма без окончания, часть речи) самого вероятного разбора."""
    parse = _analyzer().parse(word)[0]
    return _ENDING.sub("", parse.normal_form.replace("ё", "е")), str(parse.tag.POS)


def _same_root(first: str, second: str) -> bool:
    """Однокоренные: «мечта» и «мечтает». Наречия не в счёт: «завтра» — не «завтрак»."""
    (short, pos_a), (long, pos_b) = _stem(first), _stem(second)
    if "ADVB" in (pos_a, pos_b):
        return False
    if len(short) > len(long):
        short, long = long, short
    verbs = sum(pos in ("VERB", "INFN") for pos in (pos_a, pos_b))
    # У пары «предмет — действие» хватает четырёх букв, двум предметам нужно пять:
    # иначе «карта» оказалась бы роднёй «картины», а «полка» — «полковника».
    return long.startswith(short) and len(short) >= (4 if verbs == 1 else 5)


def compare(first: str, second: str):
    """True — одно слово, False — разные, None — словарь не может решить.

    «деньги» и «день», «марка» и «Марек» похожи по буквам, но это разные слова: без
    такой проверки Сим уверенно отвечал не о том.
    """
    first = str(first or "").lower().replace("ё", "е")
    second = str(second or "").lower().replace("ё", "е")
    if first == second:
        return True
    a, b = _lemmas(first), _lemmas(second)
    if a and b:
        return bool(a & b) or _same_root(first, second)
    if (a or b) and first[:5] != second[:5]:
        return False    # одно слово словарю известно, другое нет, и начало у них разное
    return None


@lru_cache(maxsize=4096)
def weight(word: str) -> float:
    """Сколько слово значит в вопросе: предмет — 1, действие — половина, местоимение — 0.

    «Где лежит паспорт?»: запись, где просто что-то «лежит», — не ответ про паспорт.
    """
    analyzer = _analyzer()
    if analyzer is None or not _RUSSIAN_WORD.fullmatch(str(word or "").lower()):
        return 1.0
    tag = analyzer.parse(str(word).lower())[0].tag
    pos = str(tag.POS)
    if pos in ("NPRO", "PREP", "CONJ", "PRCL", "INTJ") or "Apro" in tag:
        return 0.0      # «я», «до», «и», «какого», «этот»
    return 0.5 if pos in ("VERB", "INFN", "ADVB", "PRED", "PRTF", "PRTS", "GRND") else 1.0
