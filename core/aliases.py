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

from core import frames, word_forms
from core.about_owner import KIN
from core.memory_record import meant

# Одно и то же лицо, как его ни назови.
SAME = (
    ("дочь", "дочка", "доченька"), ("сын", "сынок"), ("мама", "мать", "мамочка"),
    ("папа", "отец"), ("жена", "супруга"), ("муж", "супруг"), ("бабушка", "бабуля"),
    ("дедушка", "дед"), ("брат", "братишка"), ("сестра", "сестрёнка"), ("пёс", "собака"),
    ("начальник", "руководитель", "шеф"), ("машина", "автомобиль", "авто"),
)
ORDER = {word.replace("ё", "е"): place for place, word in enumerate(word for group in SAME for word in group)}
SPOUSE = frozenset(("супруг", "супруга"))             # «супруга» — и жена, и «нет супруга»
TITLES = frozenset(("пан", "пани", "господин", "госпожа", "товарищ", "человек"))      # это обращение, а не кто он
_NAME = r"([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+)?)"
_CALLED = re.compile(r"((?:[а-яё]{1,30}\s{1,9}){1,4})зовут\s+" + _NAME, re.IGNORECASE)
_IS_MY = re.compile(_NAME + r"\s*(?:[—–-]\s*(?:это\s+)?|это\s+)(?:мо[йяё]|наш[ае]?)\s+([а-яё]+)")
_MY_IS = re.compile(r"\b(?:мо[йяё]|наш[ае]?)\s+([а-яё]+)\s*[—–-]\s*(?:это\s+)?" + r"([А-ЯЁ][а-яё]+)")       # «мой дедушка — Казимир»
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
            self._persons = defaultdict(set)    # роль -> как названы люди: {{"ольга", "ковальчик"}}
            self._spelled = {}                  # «эль» -> «эля»: словарь принимает имя за другое слово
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

    def names(self):
        """Имена, которые владелец назвал: «собаку зовут Гром»."""
        self._load()
        return frozenset(self._roles)

    def _read(self, record):
        if (getattr(record, "source", "") or "human") != "human" or not word_forms.available():
            return
        text = frames.own(meant(record))        # «Бабки говорят, что моя жена Ольга» жену не называет
        links = self.links_in(text)
        for word in _WORD.findall(text) if links else ():
            base, name = word_forms.lemma(word), word_forms.name_itself(word)
            if word[0].isupper() and base != name and any(base == other for _, other in links):
                self._spelled[base] = name
        for role, name in links:
            self._names[role].add(name)
            self._roles[name].add(role)
        for role in {role for role, _ in links}:
            names = frozenset(name for other, name in links if other == role)
            first = {frozenset((name,)) for name in names if word_forms.is_name(name)}
            self._persons[role] |= first if len(first) > 1 else {names}
        # «Костя — мой брат» связывает роль с именем, а не делает слова одинаковыми:
        # иначе два брата стали бы одним человеком.
        for first, second in () if links else self.synonyms_in(text):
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
        for name, role in _IS_MY.findall(text) + [(name, role) for role, name in _MY_IS.findall(text[:1].lower() + text[1:]) if word_forms.is_name(name)]:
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

    def meant(self, text):
        """{слово фразы: {как ещё называют того же}} — только там, где речь точно о нём.

        «Ольга заболела» — жена. «Соседка Ольга» и «Ольга Петровна из школы» — другие Ольги, их здесь
        нет. «Жена Степана», «сын соседа» — чужие: у таких слов ответ пустой.
        """
        self._load()
        text, out = str(text), {}
        words = list(_WORD.finditer(text))

        def beside(i, step):
            """Соседнее слово, если между ними только пробел: «Ольга, жена Степана» — о разных."""
            first, second = sorted((i, i + step))
            near = 0 <= first and second < len(words) and text[words[first].end():words[second].start()].isspace()
            return words[i + step].group() if near else ""

        with self._lock:
            for i, found in enumerate(words):
                word, lemma = found.group(), word_forms.lemma(found.group())
                after = beside(i, 1)
                if lemma in self._roles:
                    first = i                                   # «соседка Анна Ивановна»: чья она, сказано перед именем
                    while self._roles.get(word_forms.lemma(beside(first, -1)), set()) & self._roles[lemma]:
                        first -= 1
                    others = self._same_person(words[first].group(), word, beside(first, -1), after)
                elif word_forms.is_person(word) and not word_forms.is_name(word):
                    if after and self._whose(word, after):
                        out[word] = set()
                        continue
                    others = self.of(lemma) - {lemma}
                    if self._people(lemma) > 1:
                        others -= self._names_of(lemma)         # сыновей двое: о ком речь, не сказано
                else:
                    others = self.of(lemma) - {lemma}
                    if others and after and self._whose(word, after):
                        continue                                # «тачка соседа» — не своя
                if others:
                    out[word] = others
        return out

    def _same_person(self, name, word, before, after):
        """Кто это для владельца: name — первое слово имени, word — это. Пусто, если речь о его тёзке."""
        lemma = word_forms.lemma(word)
        roles = self._whom(lemma)
        if not name[0].isupper() and not word_forms.is_name(name) or len(roles & KIN) > 1:
            return set()                                    # «гремел гром» — гроза, а не пёс; и мама, и жена — Ольги
        if before and word_forms.is_person(before) and not word_forms.is_name(before):
            role = word_forms.lemma(before)
            if word_forms.names_it(before, name):
                return set(self._same.get(role) or {role})  # «соседка Ольга» — о соседке, а не о жене
            if self._whose(before, name):
                return set()                                # «у брата Игоря» — о брате, а не об Игоре
        known = set().union(*(self._names_of(role) for role in roles))
        if (after and (after[0].isupper() or word_forms.is_person(after)) and word_forms.same_form(word, after)
                and word_forms.lemma(after) not in known):
            return set()                                    # «Ольга Петровна», «Ольга Ковальчик»
        return {other for role in roles for other in self._same.get(role) or {role}}

    def _whom(self, name):
        """Кого так зовут. Родня важнее: «Ольга» без слова «соседка» — жена."""
        roles = {self._main(role) for role in self._roles.get(name, ())}
        roles = roles - SPOUSE or roles
        return roles & KIN or roles

    def _whose(self, role, after):
        """«Жена Степана», «сын соседа»: дальше сказано, чьи они. Но «сына Давида» — его самого, если так зовут сына."""
        if word_forms.lemma(after) in self._names_of(word_forms.lemma(role)):
            return False
        return ((word_forms.is_name(after) or word_forms.is_person(after)) and "gent" in word_forms.cases(after)
                and not word_forms.names_it(role, after))

    def _names_of(self, role):
        return {name for word in self._same.get(role) or {role} for name in self._names.get(word, ())}

    def _people(self, role):
        """Сколько людей владелец так называет: «Ольга» и «Ольга Ковальчик» — одна, коты Вася и Барсик — двое."""
        people = []
        for names in {names for word in self._same.get(role) or {role} for names in self._persons.get(word, ())}:
            same = [person for person in people if person & names]
            people = [person for person in people if person not in same] + [names.union(*same)]
        return len(people)

    def one(self, lemma):
        """Одно слово на одно лицо: «ольга» и «дочка» — «жена» и «дочь». Имена двух сыновей остаются разными."""
        self._load()
        with self._lock:
            roles = self._whom(lemma)
            if len(roles) == 1:
                role = roles.pop()
                if self._people(role) == 1:
                    return role
            return self._main(lemma)

    def _main(self, word):
        """Главное из слов, которые значат одно и то же."""
        if word in SPOUSE:
            return word
        return min(self._same.get(word) or {word}, key=lambda item: (ORDER.get(item, len(ORDER)), item))

    def of(self, lemma):
        """Все слова, которыми владелец называет то же самое, включая само слово."""
        self._load()
        with self._lock:
            asked, lemma = lemma, next((base for base, name in self._spelled.items() if name == lemma), lemma)
            same = set(self._same.get(lemma, ())) | {lemma}
            # Один шаг через роль: «Рустам» — мастер, но другой мастер — не Рустам.
            found = same | {name for word in same for name in self._names.get(word, ())} \
                | {role for word in same for role in self._roles.get(word, ())}
            return found | {asked} | {self._spelled[name] for name in found if name in self._spelled}
