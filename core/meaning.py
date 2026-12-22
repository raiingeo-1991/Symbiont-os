"""Поиск по смыслу: «кличка питомца» находит «кота зовут Пират».

Смысл приходит снаружи, память наружу не уходит. Карта слов — готовый файл Navec
(около 25 МБ, русский язык, лицензия MIT): у каждого слова 300 чисел, и у близких по
смыслу слов они близки. Файл читается с диска, в сеть этот модуль не ходит и ничего
не сохраняет: векторы записей живут только в оперативной памяти и строятся заново.

Одного смысла мало. За год «кот спал» и «кот мяукал» встречаются десятки раз, и нужная
запись тонет среди похожих. Поэтому счёт складывается из трёх частей:

    смысл      насколько близки вопрос и запись;
    редкость   насколько слова записи редки в памяти самого владельца: будни отступают;
    слова      какая часть вопроса есть в записи буквально (с формами и «кто есть кто»).

Счёт не отличает верную догадку от неверной: это похоже, а не точно. Поэтому такие
записи всегда подаются как догадка, и модели, и владельцу.
"""

from __future__ import annotations

import gzip
import json
import math
import mmap
import re
import struct
import sys
import tarfile
import threading
from array import array
from collections import Counter
from functools import lru_cache
from operator import mul
from pathlib import Path

from core import word_forms

RARITY = 0.4            # вес редкости; подобран на полигоне жизни
SHARED = 0.4            # вес буквально совпавших слов
FREQUENT = 1e-3         # слово, которое в языке встречается чаще, значит меньше
MIN_CLOSENESS = 0.12    # ниже этого запись с вопросом не связана вовсе
MAX_WORDS = 2_000_000

_dot = getattr(math, "sumprod", None) or (lambda a, b: sum(map(mul, a, b)))


class WordMapError(ValueError):
    """Файл не похож на карту слов; причина — в тексте."""


class WordMap:
    """Карта слов в формате Navec, без сторонних библиотек."""

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_file():
            raise WordMapError(f"нет файла {self.path}")
        try:
            with tarfile.open(self.path, "r:") as tar:
                members = {member.name: member for member in tar.getmembers() if member.isfile()}
                meta = json.loads(tar.extractfile(members["meta.json"]).read(100_000))
                vocabulary = gzip.decompress(tar.extractfile(members["vocab.bin"]).read())
                numbers = members["pq.bin"]
                start, size = numbers.offset_data, numbers.size
        except (tarfile.TarError, KeyError, OSError, ValueError, EOFError) as exc:
            raise WordMapError("это не карта слов Navec") from exc
        if meta.get("protocol") != 1:
            raise WordMapError("незнакомая версия карты слов")
        self.name = str(meta.get("id") or self.path.stem)

        count, = struct.unpack_from("<I", vocabulary)
        self._file = self.path.open("rb")
        self._data = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
        rows, self.size, self._parts, centroids = struct.unpack_from("<4I", self._data, start)
        good = (0 < count <= MAX_WORDS and rows == count and 0 < centroids <= 256 and self._parts > 0
                and 0 < self.size <= 4096 and self.size % self._parts == 0)
        self._step = self.size // self._parts if good else 0
        if not good or size != 16 + rows * self._parts + self._parts * centroids * self._step * 4:
            self.close()
            raise WordMapError("файл карты слов повреждён")
        self._rows = start + 16
        self._centroids = centroids
        self._codes = self._numbers("f", self._data[self._rows + rows * self._parts:start + size])
        self._frequency = self._numbers("I", vocabulary[4:4 + 4 * count])
        self._total = float(sum(self._frequency)) or 1.0
        words = vocabulary[4 + 4 * count:].decode("utf-8").split("\n")
        self._index = {word: number for number, word in enumerate(words[:count])}
        self.vector = lru_cache(maxsize=20_000)(self._vector)

    @staticmethod
    def _numbers(kind, raw):
        values = array(kind)
        values.frombytes(raw)
        if sys.byteorder == "big":
            values.byteswap()
        return values

    def close(self):
        self._data.close()
        self._file.close()

    def __len__(self):
        return len(self._index)

    def find(self, *spellings):
        """Номер слова: первое написание, которое есть в карте («ё» и «е» равны)."""
        for word in spellings:
            for spelling in (word, word.replace("ё", "е")):
                number = self._index.get(spelling)
                if number is not None:
                    return number
        return None

    def rarity(self, number):
        """От 0 до 1: частые в языке слова («очень», «день») значат мало."""
        return FREQUENT / (FREQUENT + self._frequency[number] / self._total)

    def _vector(self, number):
        """300 чисел слова, приведённые к длине 1."""
        start = self._rows + number * self._parts
        values = array("f")
        step, centroids = self._step, self._centroids
        for part, code in enumerate(self._data[start:start + self._parts]):
            place = (part * centroids + code) * step
            values.extend(self._codes[place:place + step])
        length = math.sqrt(_dot(values, values)) or 1.0
        return array("f", (value / length for value in values))


def _key(text):
    return re.sub(r"\W+", " ", str(text).lower().replace("ё", "е")).strip()


class MeaningIndex:
    """Записи владельца, разложенные по смыслу. Источник истины — MemoryVault."""

    def __init__(self, words, vault, aliases=None):
        self.words = words
        self.vault = vault
        self.aliases = aliases
        self._entries = {}          # memory_id -> (вектор, начальные формы слов)
        self._seen_in = Counter()   # в скольких записях встречается слово
        self._lock = threading.RLock()
        self._loaded = False

    def __len__(self):
        return len(self._entries)

    def _sentence(self, terms):
        total = [0.0] * self.words.size
        for word, lemma, weight in terms:
            number = self.words.find(lemma, word)
            if number is None:
                continue
            part = weight * self.words.rarity(number)
            total = [a + part * b for a, b in zip(total, self.words.vector(number))]
        length = math.sqrt(_dot(total, total))
        return array("f", (value / length for value in total)) if length else None

    @staticmethod
    def _is_statement(record):
        return ((getattr(record, "source", "") or "") != "symbiont"
                and str(getattr(record, "kind", "")).lower() not in ("rule", "open_loop", "night")
                and not str(record.text).rstrip().endswith("?"))

    def add(self, record):
        """Новая запись. Вопросы владельца и ответы Сима — не сведения."""
        if not self._loaded:
            return                  # всё равно прочитаем всю память при первом поиске
        with self._lock:
            self._add(record)

    def _add(self, record):
        if record.memory_id in self._entries or not self._is_statement(record):
            return
        terms = word_forms.content_terms(record.text)
        vector = self._sentence(terms)
        lemmas = frozenset(lemma for _, lemma, _ in terms)
        if vector is None or not lemmas:
            return
        self._entries[record.memory_id] = (vector, lemmas)
        self._seen_in.update(lemmas)

    def _load(self):
        with self._lock:
            if not self._loaded:
                self._loaded = True
                for record in self.vault.all_memories(limit=None):
                    self._add(record)

    def search(self, question, limit=5, exclude_ids=()):
        """[(счёт, запись)] — похожие по смыслу, лучшие первыми, одинаковые тексты один раз."""
        self._load()
        terms = word_forms.content_terms(question)
        wanted = self._sentence(terms)
        hidden = self.vault.excluded_memory_ids() if hasattr(self.vault, "excluded_memory_ids") else set()
        if wanted is None or "*" in hidden:
            return []
        asked = [(self.aliases.of(lemma) if self.aliases else {lemma}, weight)
                 for _, lemma, weight in terms]
        whole = sum(weight for _, weight in asked) or 1.0
        scored = []
        with self._lock:
            for memory_id, (vector, lemmas) in self._entries.items():
                if memory_id in hidden or memory_id in exclude_ids:
                    continue
                closeness = _dot(wanted, vector)
                shared = sum(weight for names, weight in asked if names & lemmas) / whole
                if closeness < MIN_CLOSENESS and not shared:
                    continue
                rare = sum(1.0 / math.sqrt(self._seen_in[lemma]) for lemma in lemmas) / len(lemmas)
                scored.append((closeness + RARITY * rare + SHARED * shared, memory_id))
        scored.sort(reverse=True)
        found, texts = [], set()
        for score, memory_id in scored:
            record = self.vault.get_by_id(memory_id)
            if record is None or _key(record.text) in texts:
                continue
            texts.add(_key(record.text))
            found.append((score, record))
            if len(found) >= limit:
                break
        return found
