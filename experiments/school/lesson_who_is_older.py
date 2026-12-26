"""Школа Сима, урок 1: «кто старше».

Опыт. Ядро этот файл не использует, и он ничего в ядре не меняет.

Чему учит урок:
    1. ЧИТАТЬ      «Аня старше Бори» -> кто: Аня, что: старше, кого: Боря.
    2. ОБРАЩАТЬ    «Боря младше Ани» — та же мысль другими словами.
    3. СКЛАДЫВАТЬ  Аня старше Бори, Боря старше Вити -> Аня старше Вити.
    4. НЕ СПЕШИТЬ  «любит» не складывается; нет данных — «не знаю», а не «нет».

Попробовать:  python3 -m experiments.school.lesson_who_is_older
"""
from __future__ import annotations

import re
from collections import namedtuple
from functools import lru_cache

from core import word_forms

# Кусочек пазла. Теперь у него есть края: видно, кто с какой стороны.
Fact = namedtuple("Fact", "who relation whom said")

# Слово и его обратное. Только эти отношения можно складывать в цепочку.
OPPOSITE = {"младше": "старше", "ниже": "выше", "легче": "тяжелее", "позже": "раньше", "медленнее": "быстрее", "дешевле": "дороже"}
CHAINS = set(OPPOSITE.values())

# «самый старший» -> на каком конце цепочки искать
MOST = {"старш": ("старше", "верх"), "младш": ("старше", "низ"),
        "высок": ("выше", "верх"), "низк": ("выше", "низ"),
        "тяжел": ("тяжелее", "верх"), "легк": ("тяжелее", "низ"),
        "быстр": ("быстрее", "верх"), "медленн": ("быстрее", "низ")}

# С такими словами фраза значит уже другое. Этого урок не проходил, поэтому не читает их вовсе.
NOT_LEARNED = {"не", "ни", "возможно", "может", "наверное", "кажется", "если", "бы", "был", "была", "было"}


# «на два года», «намного» — это насколько, а не кто кого. Главную мысль они не меняют.
HOW_MUCH = re.compile(r"\b(?:намного|гораздо|значительно|чуть|немного)\b|"
                      r"\bна\s+\w+\s+(?:год|лет|месяц|день|дн|час|минут|метр|сантиметр|килограмм|злот|руб)\w*",
                      re.IGNORECASE)


@lru_cache(maxsize=65536)
def same_word(first, second):
    """Спросить словарь один раз: с каждым новым знакомым таких вопросов становится больше."""
    return word_forms.same_word(first, second)


def words(text):
    return re.findall(r"[а-яa-z]+", str(text).lower().replace("ё", "е"))


class Lesson:
    def __init__(self):
        self.facts = []
        self.opposite = dict(OPPOSITE)  # какое слово какому обратно
        self.mutual = set()             # что верно сразу в обе стороны
        self.chains = set(CHAINS)       # что складывается в цепочку
        self.one_way = set(CHAINS)      # «А старше Б» значит, что Б не старше А
        self._map = None                # карта: кто с кем связан (см. links)
        self.names = {}         # «аня» -> «Аня»: имена, которые мы видели в начальной форме

    # ---------------------------------------------------------- 1. читать

    def learn(self, text):
        """Прочитать фразу. True — понял, False — таких фраз ещё не проходили."""
        plain = HOW_MUCH.sub(" ", str(text))
        w = words(plain)
        if "?" in plain or NOT_LEARNED & set(w):
            return False
        than = len(w) == 4 and w[2] == "чем"            # «Аня старше, чем Боря»
        if than:
            del w[2]
        if len(w) == 5 and "и" in (w[1], w[3]):         # «Аня и Лена старше Бори», «Аня старше Бори и Вити»
            both = [(w[0], *w[3:]), (w[2], *w[3:])] if w[1] == "и" else [(*w[:2], w[2]), (*w[:2], w[4])]
            if not all(self._is_relation(relation) for _, relation, _ in both):
                return False
        elif len(w) == 3 and self._is_relation(w[1]):
            both = [tuple(w)]
        else:
            return False
        shown = {word.lower().replace("ё", "е"): word for word in re.findall(r"[А-Яа-яЁёA-Za-z]+", plain)}
        for who, relation, whom in both:
            if not than:
                who, whom = self.sides(who, relation, whom)
            self.names[who] = shown[who]
            if than:
                self.names[whom] = shown[whom]
            self.facts.append(Fact(who, relation, whom, str(text).strip().rstrip(".")))
        return True

    @staticmethod
    def _is_relation(word):
        """Сравнение или глагол. «rm experiments tests» — не мысль."""
        return word in CHAINS | set(OPPOSITE) or str(word_forms.best_tag(word).POS) in ("VERB", "COMP")

    @classmethod
    def sides(cls, first, relation, second):
        """(кто, кого) по падежу, а не по порядку: «Бори старше Аня» и «Аня старше Бори» — одно и то же."""
        compares = relation in CHAINS | set(OPPOSITE) or str(word_forms.best_tag(relation).POS) == "COMP"
        whom = {"gent"} if compares else {"accs", "datv", "ablt", "gent"}
        if cls.base(first) != first and cls.base(second) == second:     # «Ани сильнее Дима»: в начальной форме — «кто»
            return second, first
        one, other = word_forms.cases(first), word_forms.cases(second)
        if one and "nomn" not in one and "nomn" in other:       # «Петра» — точно не «кто»
            return second, first
        if whom & one and other and not whom & other:           # «Аня» — точно не «кого»
            return second, first
        return first, second

    def name(self, word):
        """«Бори» -> «боря». Сначала ищем среди знакомых имён, потом спрашиваем словарь."""
        if word in self.names:
            return word
        for known in self.names:
            if same_word(known, word):
                return known
        return self.base(word)

    @staticmethod
    @lru_cache(maxsize=8192)
    def base(word):
        """Начальная форма: «Ани» -> «аня», «сарая» -> «сарай»."""
        if word[-1] in "иы":                    # словарь не уверен, что «Ани» — это «Аня»: примеряем имя сами
            for name in (word[:-1] + "я", word[:-1] + "а"):
                if word_forms.is_name(name) and name in word_forms.lemmas(word):
                    return name
        return word_forms.name_lemma(word) if word_forms.is_name(word) else word_forms.lemma(word)

    def show(self, name):
        return self.names.get(name, name).capitalize()          # с имени начинается ответ

    # ---------------------------------------------------------- 2. обращать

    def turned(self, who, relation, whom):
        """«Боря младше Ани» -> («аня», «старше», «боря»)."""
        who, whom = self.name(who), self.name(whom)
        if relation in self.opposite:
            return whom, self.opposite[relation], who
        return who, relation, whom

    # ---------------------------------------------------------- 3. складывать

    def links(self, relation):
        """{кто: [(кого, факт), …]}. Карту рисуем один раз и перерисовываем, только когда что-то изменилось."""
        now = (self.facts, self.opposite, self.mutual, self.names)
        if self._map is None or self._map[0] != now:
            drawn = {}
            for fact in self.facts:
                who, rel, whom = self.turned(*fact[:3])
                drawn.setdefault(rel, {}).setdefault(who, []).append((whom, fact))
                if rel in self.mutual:
                    drawn[rel].setdefault(whom, []).append((who, fact))
            self._map = tuple(part.copy() for part in now), drawn
        return self._map[1].get(relation, {})

    def path(self, start, relation, end):
        """Цепочка фактов от start до end или None. Идём от соседа к соседу и никуда не заходим дважды."""
        links = self.links(relation)
        queue, seen = [(start, [])], {start}
        while queue:
            here, steps = queue.pop(0)
            for whom, fact in links.get(here, ()):
                if whom == end:
                    return steps + [fact]
                if relation in self.chains and whom not in seen:     # «любит» дальше одного шага не ведёт
                    seen.add(whom)
                    queue.append((whom, steps + [fact]))
        return None

    def everyone(self, relation):
        found = []
        for fact in self.facts:
            who, rel, whom = self.turned(*fact[:3])
            if rel == relation:
                found += [name for name in (who, whom) if name not in found]
        return found

    # ---------------------------------------------------------- отвечать

    def ask(self, question):
        w = [word for word in words(question) if word not in ("чем", "из", "них", "всех")]
        if NOT_LEARNED & set(w):
            return "Такой вопрос я ещё не проходил."
        if len(w) == 3 and w[0] in ("кто", "что") and w[1].startswith("сам"):
            return self._most(w[2])                             # кто самый старший?
        if len(w) == 5 and w[0] in ("кто", "что") and w[3] == "или":
            return self._which(w[2], w[1], w[4])                # кто старше, Аня или Витя?
        if len(w) == 3 and w[0] in ("кто", "что"):
            return self._who(w[1], w[2])                        # кто старше Вити?
        if len(w) == 3 and w[0] in ("кого", "чего"):
            return self._whom(w[1], w[2])                       # кого любит Аня?
        if len(w) == 3:
            return self._is_it_so(*w)                           # Аня старше Вити?
        return "Такой вопрос я ещё не проходил."

    def _because(self, steps):
        said = "; ".join(f"«{fact.said}»" for fact in steps)
        return f"Ты говорил: {said}." if len(steps) == 1 else f"Вывод из: {said}."

    def _both_ways(self, first, relation, second):
        """Доказательство в обе стороны. Если нашлись оба, факты спорят друг с другом."""
        yes = self.path(first, relation, second)
        no = self.path(second, relation, first) if relation in self.one_way else None
        quarrel = f"Не знаю: факты спорят друг с другом. {self._because(yes + no)}" if yes and no else None
        return yes, no, quarrel

    def _is_it_so(self, who, relation, whom):
        who, whom = self.sides(who, relation, whom)
        first, relation, second = self.turned(who, relation, whom)
        yes, no, quarrel = self._both_ways(first, relation, second)
        if quarrel:
            return quarrel
        if yes:
            return f"Да. {self._because(yes)}"
        if no:
            return f"Нет. {self._because(no)}"
        return "Не знаю: из того, что ты говорил, это не следует."

    def _which(self, one, relation, other):
        yes = self.path(*self.turned(one, relation, other))
        no = self.path(*self.turned(other, relation, one))
        if yes and no:
            return f"Не знаю: факты спорят друг с другом. {self._because(yes + no)}"
        if not yes and not no:
            return "Не знаю: из того, что ты говорил, это не следует."
        winner = self.name(one) if yes else self.name(other)
        return f"{self.show(winner)}. {self._because(yes or no)}"

    def _whom(self, relation, who):
        return self._who(relation, who, asked_whom=True)

    def _who(self, relation, whom, asked_whom=False):
        whom = self.name(whom)
        found = []
        for name in self.everyone(self.opposite.get(relation, relation)):
            if name == whom:
                continue
            yes, _, quarrel = self._both_ways(
                *(self.turned(whom, relation, name) if asked_whom else self.turned(name, relation, whom)))
            if quarrel:
                return quarrel
            if yes:
                found.append((name, yes))
        if not found:
            return "Не знаю: об этом ты не говорил."
        steps = [fact for _, path in found for fact in path]
        return f"{', '.join(self.show(name) for name, _ in found)}. {self._because(list(dict.fromkeys(steps)))}"

    def _most(self, word):
        relation, end = next((where for root, where in MOST.items() if word.startswith(root)), (None, None))
        if relation in self.opposite:
            relation, end = self.opposite[relation], "низ" if end == "верх" else "верх"
        people = self.everyone(relation)
        for name in people:
            others = [other for other in people if other != name]
            pairs = [(name, other) if end == "верх" else (other, name) for other in others]
            paths = [self.path(a, relation, b) for a, b in pairs]
            if all(paths) and not any(self.path(b, relation, a) for a, b in pairs):
                steps = list(dict.fromkeys(fact for path in paths for fact in path))
                return f"{self.show(name)}. {self._because(steps)}"
        return "Не знаю: сравнить всех между собой не могу."


if __name__ == "__main__":
    lesson = Lesson()
    print("Говори «Аня старше Бори» или спрашивай «кто старше, Аня или Витя?». Пустая строка — выход.")
    while text := input("> ").strip():
        if "?" in text:
            print(lesson.ask(text))
        else:
            print("Понял." if lesson.learn(text) else "Таких фраз я ещё не проходил.")
