"""Школа Сима, урок 4: посмотри с другой стороны.

Опыт. Ядро этот файл не использует, в память Сима он ничего не пишет.

До сих пор мы сами говорили Симу, что «младше» — это «старше» наоборот. Теперь он не знает о словах
ничего и понимает из примеров, где меняются местами двое:

    Аня старше Бори → Боря младше Ани? да       ПЕРЕВЁРТЫШИ   старше и младше — одно и то же с двух сторон
    Аня старше Бори → Боря старше Ани? нет      В ОДНУ СТОРОНУ  если Аня старше, то Боря точно нет
    Аня обнимает Борю → Боря обнимает Аню? да   ВЗАИМНО       верно сразу для обоих

Как и в уроке 3, Сим сначала ищет возражение у себя, а потом спрашивает про случай: «бывает ли, что…».
Для перевёртышей нужны примеры в обе стороны: из «воспитывает» следует «знает», но не наоборот.

Попробовать:  python3 -m experiments.school.lesson_two_sides
"""
from __future__ import annotations

from collections import namedtuple

from experiments.school import lesson_from_examples as lesson2
from experiments.school.lesson_seek_against import Doubter, inside
from experiments.school.lesson_who_is_older import Lesson, words

Case = namedtuple("Case", "relation who whom")
Idea = namedtuple("Idea", "kind words")         # kind: перевёртыши | одна сторона | взаимно

SAYS = {
    "перевёртыши": "«{0}» и «{1}» — одно и то же с двух сторон",
    "одна сторона": "«{0}» бывает только в одну сторону",
    "взаимно": "«{0}» всегда взаимно",
}


class TwoSides(Doubter):
    def __init__(self):
        super().__init__()
        self.opposite = {}
        self.turns = {}             # пара слов -> {случай: да или нет}
        self.told = {}              # (пара слов, случай) -> (фраза, вопрос) теми словами, какими их сказали
        self.ideas = {}             # пара слов -> подтверждённая мысль
        self.dropped = {}           # мысль -> почему неверна
        self.idea = None            # о какой мысли Сим сейчас спросил
        self.strange = None         # (пара, случай): в этом примере нет ли ошибки?

    # ---------------------------------------------------------- учиться

    def example(self, text):
        self.idea = self.strange = None
        case = self._turned_case(text)
        if case is None:
            return super().example(text)
        pair, case, yes, told = case
        self.waiting = self.doubt = None
        self.turns.setdefault(pair, {})[case] = yes
        self.told[pair, case] = told
        return self._think_turn(pair)

    def _turned_case(self, text):
        """«Аня старше Бори → Боря младше Ани? да»: одна фраза, и двое поменялись местами. Иначе None."""
        parts = lesson2.ARROW.split(str(text))
        asked = lesson2.re.fullmatch(r"\s*(.+?)\?\s*(да|нет)[\s.!]*", parts[-1], lesson2.re.IGNORECASE)
        if len(parts) != 2 or not asked:
            return None
        task = Lesson()
        task.opposite = {}
        if not task.learn(parts[0]) or len(task.facts) != 1 or not task.learn(asked[1]) or len(task.facts) != 2:
            return None
        said, question = (Case(fact.relation, task.name(fact.who), task.name(fact.whom)) for fact in task.facts)
        if (said.who, said.whom) != (question.whom, question.who):
            return None
        pair = tuple(sorted({said.relation, question.relation}))
        return pair, said, asked[2].lower() == "да", (parts[0].strip(), asked[1].strip())

    def _think_turn(self, pair):
        cases = self.turns[pair]
        yes, no = ([case for case, answer in cases.items() if answer is wanted] for wanted in (True, False))
        many, few = (yes, no) if len(yes) >= len(no) else (no, yes)
        kind = "перевёртыши" if len(pair) == 2 else "взаимно" if many is yes else "одна сторона"
        idea = Idea(kind, pair)
        if kind == "перевёртыши" and many is no:
            return f"«{pair[0]}» и «{pair[1]}» — не перевёртыши."
        if few:
            self._forget(pair)
            if len(few) == 1 and len(many) >= lesson2.ENOUGH and (pair, few[0]) not in self.checked:
                self.strange = (pair, few[0])
                said, question = self.told[pair, few[0]]
                return (f"Странно: один пример спорит с остальными (их {len(many)}): "
                        f"«{said} → {question}? {'да' if cases[few[0]] else 'нет'}». Он точно верный? (да / нет)")
            return f"Бывает по-разному, правила тут нет: {self._pair(pair)}."
        if idea in self.dropped:
            return f"Тут совпало, но я помню, почему это не правило: {self.dropped[idea]}."
        if self.ideas.get(pair) == idea:
            return f"Это я уже знаю: {self.say(idea)}."
        if len(many) < lesson2.ENOUGH:
            return f"Может быть, {self.say(idea)}. Подошло примеров: {len(many)}, этого мало. Дай ещё."
        if len(pair) == 2 and len({case.relation for case in many}) < 2:
            known = many[0].relation
            other = next(word for word in pair if word != known)
            return (f"Из «{known}» следует «{other}», а обратно я ещё не видел. "
                    f"Покажи пример, который начинается с «{other}».")
        return self._ask_about(idea, many[-1])

    @staticmethod
    def _pair(pair):
        return " и ".join(f"«{word}»" for word in pair)

    @staticmethod
    def say(idea):
        return SAYS[idea.kind].format(*idea.words)

    def _against(self, idea):
        """Возражение из того, что Сим уже слышал: пара сказанных фраз или None."""
        first, second = idea.words[0], idea.words[-1]
        yes = {(fact.relation, self.name(fact.who), self.name(fact.whom)): fact.said for fact in self.facts}
        no = {(fact.relation, self.name(fact.who), self.name(fact.whom)): fact.said for fact in self.denied}
        breaks = yes if idea.kind == "одна сторона" else no
        for (relation, who, whom), said in yes.items():
            if relation in idea.words:
                other = second if relation == first else first
                if (other, whom, who) in breaks:
                    return said, breaks[other, whom, who]
        return None

    def _ask_about(self, idea, case):
        found = self._against(idea)
        if found:
            self.dropped[idea] = f"«{found[0]}», но «{found[1]}»" if idea.kind != "одна сторона" else \
                f"«{found[0]}» и «{found[1]}»"
            return f"Нашёл сам, где это ломается: {self.dropped[idea]}. Значит, неверно, что {self.say(idea)}."
        said, question = self.told[idea.words, case]
        who, relation, whom = question.split()
        if idea.kind == "одна сторона":
            self.asked = f"{inside(said)} и при этом {inside(question)}"
        else:
            self.asked = f"{inside(said)}, а {inside(who)} не {relation} {whom}"
            if idea.kind == "перевёртыши":
                self.asked += ", или наоборот"
        self.idea = idea
        return (f"Кажется, {self.say(idea)}: подошло примеров {len(self.turns[idea.words])}, "
                f"у себя возражений не нашёл. Проверь меня. Бывает ли, что {self.asked}? (бывает / не бывает)")

    # ---------------------------------------------------------- верить и передумать

    def _believe(self, idea):
        self.ideas[idea.words] = idea
        first = next(iter(self.turns[idea.words])).relation     # главным будет слово, с которого начал владелец
        second = next((word for word in idea.words if word != first), first)
        if idea.kind == "одна сторона":
            self.one_way.add(self.opposite.get(first, first))
        elif idea.kind == "взаимно":
            self.mutual.add(self.opposite.get(first, first))
        else:                                   # оба слова сводим к одному, что знаем об одном, верно и для другого
            main, other = (second, first) if second in self.chains and first not in self.chains else (first, second)
            self.opposite[other] = main
            for known in (self.chains, self.confirmed, self.one_way):
                if other in known:
                    known.add(main)

    def _forget(self, pair):
        idea = self.ideas.pop(pair, None)
        if idea is None:
            return
        same = {pair[0], self.opposite.get(pair[0])}
        if idea.kind == "одна сторона":
            self.one_way -= same
        if idea.kind == "взаимно":
            self.mutual -= same
        if idea.kind == "перевёртыши":
            for word in pair:
                self.opposite.pop(word, None)

    def _decide(self, yes):
        """Ответ владельца: про странный пример («точно верный?») или про случай («бывает ли?»)."""
        if self.strange:
            (pair, case), self.strange = self.strange, None
            if yes:
                self.checked.add((pair, case))
                return f"Тогда бывает по-разному, правила тут нет: {self._pair(pair)}."
            del self.turns[pair][case]
            return f"Хорошо, тот пример забыл. {self._think_turn(pair)}"
        idea, self.idea = self.idea, None
        if yes:
            self.dropped[idea] = f"ты сказал, бывает, что {self.asked}"
            return f"Значит, примеры просто совпали. Неверно, что {self.say(idea)}. Запомнил."
        self._believe(idea)
        return f"Запомнил: {self.say(idea)}."

    # ---------------------------------------------------------- слушать

    def knows(self):
        lines = [line for line in super().knows().split("\n") if line.startswith("•")]
        lines += [f"• {self.say(idea)}, ты подтвердил" for idea in self.ideas.values()]
        lines += [f"• неверно, что {self.say(idea)}: {why}" for idea, why in self.dropped.items()]
        return "\n".join(lines) or "Пока ничего. Покажи примеры."

    def hear(self, text):
        low = " ".join(words(text))
        if self.idea or self.strange:
            if low in ("да", "да бывает", "бывает") and not (self.strange and "бывает" in low):
                return self._decide(True)
            if low in ("нет", "не бывает", "нет не бывает") and not (self.strange and "бывает" in low):
                return self._decide(False)
        return super().hear(text)


if __name__ == "__main__":
    pupil = TwoSides()
    print("Урок 4. Покажи с двух сторон: Аня старше Бори → Боря младше Ани? да")
    print("Примеры из прошлых уроков тоже понимаю. Спросить: «что ты понял?». Пустая строка — выход.")
    try:
        while text := input("> ").strip():
            print(pupil.hear(text))
    except (EOFError, KeyboardInterrupt):
        print()
