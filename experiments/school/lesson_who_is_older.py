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


def words(text):
    return re.findall(r"[а-яa-z]+", str(text).lower().replace("ё", "е"))


class Lesson:
    def __init__(self):
        self.facts = []
        self.names = {}         # «аня» -> «Аня»: имена, которые мы видели в начальной форме

    # ---------------------------------------------------------- 1. читать

    def learn(self, text):
        """Прочитать фразу. True — понял, False — таких фраз ещё не проходили."""
        w = words(text)
        if "?" in str(text) or NOT_LEARNED & set(w):
            return False
        than = len(w) == 4 and w[2] == "чем"            # «Аня старше, чем Боря»
        if than:
            del w[2]
        if len(w) != 3:
            return False
        if w[1] not in CHAINS | set(OPPOSITE) and str(word_forms.best_tag(w[1]).POS) != "VERB":
            return False                                # «rm experiments tests» — не мысль
        shown = re.findall(r"[А-Яа-яЁёA-Za-z]+", str(text))
        self.names[w[0]] = shown[0]
        if than:
            self.names[w[2]] = shown[-1]
        self.facts.append(Fact(w[0], w[1], w[2], str(text).strip().rstrip(".")))
        return True

    def name(self, word):
        """«Бори» -> «боря». Сначала ищем среди знакомых имён, потом спрашиваем словарь."""
        if word in self.names:
            return word
        for known in self.names:
            if word_forms.same_word(known, word):
                return known
        return word_forms.name_lemma(word) if word_forms.is_name(word) else word_forms.lemma(word)

    def show(self, name):
        return self.names.get(name, name).capitalize()          # с имени начинается ответ

    # ---------------------------------------------------------- 2. обращать

    def turned(self, who, relation, whom):
        """«Боря младше Ани» -> («аня», «старше», «боря»)."""
        who, whom = self.name(who), self.name(whom)
        if relation in OPPOSITE:
            return whom, OPPOSITE[relation], who
        return who, relation, whom

    # ---------------------------------------------------------- 3. складывать

    def path(self, start, relation, end):
        """Цепочка фактов от start до end или None. Идём от соседа к соседу и никуда не заходим дважды."""
        queue, seen = [(start, [])], {start}
        while queue:
            here, steps = queue.pop(0)
            for fact in self.facts:
                who, rel, whom = self.turned(*fact[:3])
                if rel != relation or who != here:
                    continue
                if whom == end:
                    return steps + [fact]
                if relation in CHAINS and whom not in seen:     # «любит» дальше одного шага не ведёт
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
        if len(w) == 3:
            return self._is_it_so(*w)                           # Аня старше Вити?
        return "Такой вопрос я ещё не проходил."

    def _because(self, steps):
        said = "; ".join(f"«{fact.said}»" for fact in steps)
        return f"Ты говорил: {said}." if len(steps) == 1 else f"Вывод из: {said}."

    def _both_ways(self, first, relation, second):
        """Доказательство в обе стороны. Если нашлись оба, факты спорят друг с другом."""
        yes = self.path(first, relation, second)
        no = self.path(second, relation, first) if relation in CHAINS else None
        quarrel = f"Не знаю: факты спорят друг с другом. {self._because(yes + no)}" if yes and no else None
        return yes, no, quarrel

    def _is_it_so(self, who, relation, whom):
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
        first, rel, second = self.turned(one, relation, other)
        yes, no, quarrel = self._both_ways(first, rel, second)
        if quarrel:
            return quarrel
        if not yes and not no:
            return "Не знаю: из того, что ты говорил, это не следует."
        winner = self.name(one) if yes else self.name(other)
        return f"{self.show(winner)}. {self._because(yes or no)}"

    def _who(self, relation, whom):
        whom = self.name(whom)
        found = []
        for name in self.everyone(OPPOSITE.get(relation, relation)):
            if name == whom:
                continue
            yes, _, quarrel = self._both_ways(*self.turned(name, relation, whom))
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
