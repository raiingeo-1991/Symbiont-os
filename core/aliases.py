"""Кто есть кто: «жена» и «Ольга» — одно лицо, если так сказал владелец.

Никаких догадок: связь появляется только из его собственных слов.

    «Мою жену зовут Ольга», «Кота зовут Пират»      роль и имя;
    «Костя — мой брат», «жена Ольга не ест орехи»   роль и имя;
    «Питомец — это кот»                             владелец научил: слова значат одно.

Нужен словарь pymorphy3; без него связи не строятся, остальное работает как раньше.
"""

from __future__ import annotations

import re
import threading
from collections import defaultdict

from core import word_forms

# Одно и то же лицо, как его ни назови.
SAME = (
    ("дочь", "дочка", "доченька"), ("сын", "сынок"), ("мама", "мать", "мамочка"),
    ("папа", "отец"), ("жена", "супруга"), ("муж", "супруг"), ("бабушка", "бабуля"),
    ("дедушка", "дед"), ("брат", "братишка"), ("сестра", "сестрёнка"), ("пёс", "собака"),
    ("начальник", "руководитель", "шеф"), ("машина", "автомобиль", "авто"),
)
TITLES = frozenset(("пан", "пани", "господин", "госпожа", "товарищ", "человек"))      # это обращение, а не кто он
_NAME = r"([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+)?)"
_CALLED = re.compile(r"((?:[а-яё]+\s+){1,4})зовут\s+" + _NAME, re.IGNORECASE)
_IS_MY = re.compile(_NAME + r"\s*(?:[—–-]\s*(?:это\s+)?|это\s+)(?:мо[йяё]|наш[ае]?)\s+([а-яё]+)")
_MEANS = re.compile(r"^\s*([а-яё]+)\s*(?:[—–=-]\s*(?:это\s+)?|это\s+)(?:(?:мо[йяё]|наш[ае]?)\s+)?([а-яё]+)\s*[.!]?\s*$",
                    re.IGNORECASE)
_WORD = re.compile(r"[А-ЯЁа-яё]+")


class Aliases:
    """Связи из слов владельца. Живут в оперативной памяти, источник — MemoryVault."""

    def __init__(self, vault):
        self.vault = vault
        self._lock = threading.RLock()
        self.start_over()

    def start_over(self):
        """Прочитать память заново: так бывает, когда владелец что-то забыл."""
        with self._lock:
            self._same = defaultdict(set)
            self._names = defaultdict(set)      # роль -> имена
            self._roles = defaultdict(set)      # имя -> роли
            self._loaded = False
            for group in SAME:
                words = [word.replace("ё", "е") for word in group]
                for word in words:
                    self._same[word].update(words)

    def add(self, record):
        """Новая запись. Чужая, пока владелец её не подтвердил, связей не создаёт."""
        if self._loaded and (not hasattr(self.vault, "is_visible") or self.vault.is_visible(record.memory_id)):
            with self._lock:
                self._read(record)

    def _load(self):
        with self._lock:
            if not self._loaded:
                self._loaded = True
                hidden = self.vault.excluded_memory_ids() if hasattr(self.vault, "excluded_memory_ids") else set()
                for record in self.vault.all_memories(limit=None):
                    if "*" not in hidden and record.memory_id not in hidden:
                        self._read(record)

    def _read(self, record):
        if (getattr(record, "source", "") or "human") != "human" or not word_forms.available():
            return
        links = self.links_in(record.text)
        for role, name in links:
            self._names[role].add(name)
            self._roles[name].add(role)
        # «Костя — мой брат» связывает роль с именем, а не делает слова одинаковыми:
        # иначе два брата стали бы одним человеком.
        for first, second in () if links else self.synonyms_in(record.text):
            both = self._same[first] | self._same[second] | {first, second}
            for word in both:
                self._same[word] = both

    @staticmethod
    def links_in(text):
        """[(роль, имя)] в начальной форме: [("жена", "ольга")]."""
        text = str(text)
        found = set()

        def link(role, name):
            for word in _WORD.findall(name):
                found.add((word_forms.lemma(role), word_forms.lemma(word)))

        for left, name in _CALLED.findall(text):
            people = [w for w in left.split() if word_forms.is_person(w) and not word_forms.is_name(w)]
            # «Сына моей сестры зовут Артём» — это не мой сын: два лица сразу не разбираем.
            if len(people) == 1 and name[0].isupper():
                link(people[0], name)
        for name, role in _IS_MY.findall(text):
            if word_forms.is_person(role):
                link(role, name)
        words = list(_WORD.finditer(text))
        for first, second in zip(words, words[1:]):
            role, name = first.group(), second.group()
            # «Звонили мошенники. Богдан не взял трубку»: через точку и запятую имя уже о другом.
            if (name[0].isupper() and text[first.end():second.start()].isspace()
                    and word_forms.is_name(name) and word_forms.is_person(role) and not word_forms.is_name(role)
                    and word_forms.lemma(role) not in TITLES and word_forms.names_it(role, name)):
                link(role, name)
        return found

    @staticmethod
    def synonyms_in(text):
        """[(слово, слово)] — владелец сказал, что они значат одно."""
        match = _MEANS.match(str(text))
        if not match or not all(word_forms.is_noun(word) for word in match.groups()):
            return []
        first, second = (word_forms.lemma(word) for word in match.groups())
        return [(first, second)] if first != second else []

    def of(self, lemma):
        """Все слова, которыми владелец называет то же самое, включая само слово."""
        self._load()
        with self._lock:
            same = set(self._same.get(lemma, ())) | {lemma}
            # Один шаг через роль: «Рустам» — мастер, но другой мастер — не Рустам.
            return same | {name for word in same for name in self._names.get(word, ())} \
                | {role for word in same for role in self._roles.get(word, ())}
