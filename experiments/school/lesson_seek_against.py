"""Школа Сима, урок 3: сам ищи, где ты неправ.

Опыт. Ядро этот файл не использует, в память Сима он ничего не пишет.

«Знает» три раза совпало, и урок 2 предложил ложное правило. Примеры «за» не доказывают ничего,
если не искать пример «против». Поэтому теперь, прежде чем верить догадке, Сим:

    1. ИЩЕТ В СЕБЕ     Аня знает Борю, Боря знает Витю, а «Аня не знает Витю» он уже слышал;
    2. СПРАШИВАЕТ      не «я прав?», а «бывает ли, что Аня знает Борю, Боря знает Витю,
                       а Аня не знает Витю?». Тут трудно кивнуть не подумав;
    3. НЕ ЗАБЫВАЕТ     новое «не знает» сверяется со всеми правилами, даже с подтверждёнными.

Попробовать:  python3 -m experiments.school.lesson_seek_against
"""
from __future__ import annotations

from collections import namedtuple

from core import word_forms
from experiments.school.lesson_from_examples import ARROW, Pupil
from experiments.school.lesson_who_is_older import words

Broken = namedtuple("Broken", "steps against")      # цепочка есть, а вывод из неё неверен


def inside(text):
    """Фраза в середине предложения: «Хлеб дороже» -> «хлеб дороже», а «Аня знает» остаётся."""
    first = str(text).split()[0]
    return text if word_forms.is_name(first) else text[0].lower() + text[1:]


class Doubter(Pupil):
    def __init__(self):
        super().__init__()
        self.denied = []            # «Аня не знает Витю»: (кто, что, кого, сказанное)
        self.refuted = {}           # слово -> почему оно не складывается

    # ---------------------------------------------------------- слышать «не»

    def learn(self, text):
        w = words(text)
        if "?" not in str(text) and len(w) == 4 and w[1] == "не":
            if not super().learn(str(text).replace(" не ", " ", 1)):
                return False
            fact = self.facts.pop()                         # прочитали как обычную фразу, но это «нет»
            self.denied.append(fact._replace(said=str(text).strip().rstrip(".")))
            return True
        return super().learn(text)

    # ---------------------------------------------------------- искать против

    def seek(self, relation):
        """Своя цепочка, вывод из которой сам владелец назвал неверным. None — такой не нашлось."""
        had = set(self.chains)
        self.chains.add(relation)
        try:
            for no in self.denied:
                who, rel, whom = self.turned(*no[:3])
                steps = self.path(who, relation, whom) if rel == relation else None
                if steps and len(steps) > 1:
                    return Broken(steps, no)
        finally:
            self.chains = had
        return None

    def _refute(self, relation, why):
        self.refuted[relation] = why
        self.chains.discard(relation)
        self.confirmed.discard(relation)

    def _found(self, relation, broken):
        said = "; ".join(f"«{fact.said}»" for fact in broken.steps)
        self._refute(relation, f"{said}, но «{broken.against.said}»")
        return f"Нашёл сам, где это ломается: {self.refuted[relation]}. Значит, «{relation}» не складывается."

    def _think(self, relation):
        if relation in self.refuted and all(self.examples[relation].values()):
            return f"Тут совпало, но «{relation}» не складывается. Помню почему: {self.refuted[relation]}."
        return super()._think(relation)

    def _guess(self, relation, count):
        broken = self.seek(relation)
        if broken:
            self.waiting = None
            return self._found(relation, broken)
        key = next(reversed(self.examples[relation]))
        known, question = self.shown[key]
        who, rel, whom = question.split()
        self.asked = (f"{', '.join(inside(piece.strip()) for piece in known.split(','))}, "
                      f"а {inside(who)} не {rel} {whom}")
        return (f"Кажется, «{relation}» складывается: подошло примеров {count}, у себя возражений не нашёл. "
                f"Проверь меня. Бывает ли, что {self.asked}? (бывает / не бывает)")

    def reply(self, yes):
        """yes здесь — «да, бывает»: значит, правило неверно. На вопрос о сомнительном примере — как в уроке 2."""
        if self.doubt or self.waiting is None:
            return super().reply(yes)
        relation, self.waiting = self.waiting, None
        if yes:
            self._refute(relation, f"ты сказал, бывает, что {self.asked}")
            return f"Значит, примеры просто совпали. «{relation}» не складывается, запомнил."
        self.confirmed.add(relation)
        return f"Запомнил: «{relation}» складывается."

    # ---------------------------------------------------------- отвечать

    def _is_it_so(self, who, relation, whom):
        first, second = self.sides(who, relation, whom)
        asked = self.turned(first, relation, second)
        said = next((no for no in self.denied if self.turned(*no[:3]) == asked), None)
        if said is None:
            return super()._is_it_so(who, relation, whom)
        steps = self.path(*asked)
        if steps:
            return f"Не знаю: факты спорят друг с другом. {self._because(steps)} Но ещё ты говорил: «{said.said}»."
        return f"Нет. Ты говорил: «{said.said}»."

    # ---------------------------------------------------------- слушать

    def knows(self):
        lines = super().knows().split("\n")
        for relation, why in self.refuted.items():
            lines = [line for line in lines if not line.startswith(f"• «{relation}»")]
            lines.append(f"• «{relation}»: не складывается, потому что {why}")
        return "\n".join(line for line in lines if line.startswith("•")) or "Пока ничего. Покажи примеры."

    def hear(self, text):
        low = " ".join(words(text))
        if low in ("бывает", "да бывает", "не бывает", "нет не бывает") and not ARROW.search(text):
            if self.doubt or self.waiting is None:
                return "Я сейчас об этом не спрашивал."
            return self.reply("не" not in low.split())
        answer = super().hear(text)
        if answer == "Понял.":                              # новый факт мог сломать то, во что Сим верил
            for relation in sorted(self.chains):
                broken = self.seek(relation)
                if broken:
                    self.waiting = None if self.waiting == relation else self.waiting
                    return f"Понял. {self._found(relation, broken)}"
        return answer


if __name__ == "__main__":
    pupil = Doubter()
    print("Урок 3. Примеры как в уроке 2, а ещё можно говорить «Аня не знает Витю».")
    print("Спросить: «что ты понял?». Пустая строка — выход.")
    try:
        while text := input("> ").strip():
            print(pupil.hear(text))
    except (EOFError, KeyboardInterrupt):
        print()
