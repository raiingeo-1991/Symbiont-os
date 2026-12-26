"""Школа Сима, урок 6: любопытство. Знать, чего именно не знаешь.

Опыт. Ядро этот файл не использует, память Сима не трогает; понятое пишет в тетрадь урока 5.

«Не знаю» бывает разным, и теперь Сим их различает:

    НЕТ ПОНИМАНИЯ   факты есть, но он не учил, складывается ли «старше». Просит пример.
    НЕТ ФАКТА       понимание есть, а сведений мало. Говорит, какое сравнение помогло бы.
    НЕ СЛЫШАЛ       о ком-то из двоих ему вообще ничего не говорили.

А ещё он не забывает вопрос. Как только узнает недостающее, возвращается к нему сам.

Попробовать:  python3 -m experiments.school.lesson_curious
"""
from __future__ import annotations

from contextlib import contextmanager

from core import word_forms
from experiments.school.lesson_notebook import BOOK, Keeper, talk
from experiments.school.lesson_who_is_older import words

MANY = 5            # сколько вопросов без ответа держать в голове


class Curious(Keeper):
    def __init__(self, book=BOOK):
        self._thought = None        # что знал, когда в последний раз думал над этими вопросами
        self.open = {}              # вопрос без ответа -> чего для него не хватает
        super().__init__(book)

    @contextmanager
    def suppose(self, chain=None, opposite=None):
        """«А если бы?»: на минуту поверить и посмотреть, что из этого вышло бы. Потом всё как было."""
        was = set(self.chains), dict(self.opposite)
        if opposite:
            self.opposite[opposite[0]] = opposite[1]
        if chain:
            self.chains.add(chain)
        try:
            yield
        finally:
            self.chains, self.opposite = was

    # ---------------------------------------------------------- чего не хватает

    def _pair_of(self, question):
        """(кто, слово, кого) из вопроса о двоих: «Аня старше Вити?», «кто старше, Аня или Витя?»."""
        w = [word for word in words(question) if word != "чем"]
        if len(w) == 5 and w[0] in ("кто", "что") and w[3] == "или":
            return w[2], w[1], w[4]
        if len(w) == 3 and w[0] not in ("кто", "что", "кого", "чего"):
            who, whom = self.sides(*w)
            return who, w[1], whom
        return None

    def _linked(self, one, relation, other):
        return self.path(one, relation, other) or self.path(other, relation, one)

    def why_not(self, question):
        """Чего не хватает для ответа. Пустая строка — сам не понимаю чего."""
        asked = self._pair_of(question)
        if asked is None:
            return ""
        one, relation, other = self.turned(*asked)
        if (self.path(one, relation, other) or self.path(other, relation, one)):
            if relation not in self.one_way and relation not in self.mutual:
                return self._no_side(relation, one, other)
            return ""
        return self._no_understanding(one, relation, other) or self._no_fact(one, relation, other)

    def _no_side(self, relation, one, other):
        if any(idea.words == (relation,) for idea in self.dropped):
            return ""               # уже выяснили: бывает по-разному
        return (f"Знаю только с другой стороны, а бывает ли «{relation}» в обе стороны сразу, ещё не учил. "
                f"Покажи пример: «… {relation} … → … {relation} …? нет» или «да».")

    def _no_understanding(self, one, relation, other):
        others = {fact.relation for fact in self.facts} - {relation} - set(self.opposite)
        tries = [(None, None)] + [(word, relation) for word in sorted(others)
                                  if not any(set(idea.words) == {word, relation} for idea in self.dropped)]
        for turn in tries:
            for chain in (None, relation):
                if chain and (chain in self.chains or chain in self.refuted):
                    continue
                turn_now = turn if turn[0] else None
                if not turn_now and not chain:
                    continue
                with self.suppose(chain=chain, opposite=turn_now):
                    steps = self._linked(one, relation, other)
                if not steps:
                    continue
                need = []
                if turn_now:
                    need.append(f"не перевёртыши ли «{turn[0]}» и «{relation}»")
                if chain and len(steps) > 1:
                    need.append(f"складывается ли «{relation}» в цепочку")
                said = "; ".join(f"«{fact.said}»" for fact in steps)
                return f"Факты у меня есть: {said}. Но я не учил, {' и '.join(need)}. Покажи примеры."
        return ""

    def _no_fact(self, one, relation, other):
        people = self.everyone(relation)
        strangers = [name for name in (one, other) if name not in people]
        if strangers:
            who = " и ".join(self._about(name) for name in strangers)
            return f"Про {who} со словом «{relation}» я ещё ничего не слышал."
        if relation not in self.chains:
            return "Скажи прямо."
        below = {name: self._below(name, relation) for name in people}      # сам и все, до кого от него можно дойти
        for first in people:
            for second in people:
                if {first, second} == {one, other} or second in below[first] or first in below[second]:
                    continue
                # а если бы first → second? Хватило бы, чтобы соединить этих двоих?
                if first in below[one] and other in below[second] or first in below[other] and one in below[second]:
                    ask = "кто" if self._alive(first) else "что"
                    return (f"Не хватает факта. Помогло бы узнать, {ask} {relation}: "
                            f"{self.show(first)} или {self.show(second)}.")
        return "Не хватает факта, скажи прямо."

    def _below(self, name, relation):
        links, found, queue = self.links(relation), {name}, [name]
        while queue:
            for whom, _ in links.get(queue.pop(), ()):
                if whom not in found:
                    found.add(whom)
                    queue.append(whom)
        return found

    @staticmethod
    def _about(name):
        """«Про кого?»: Риту, пирог."""
        form = word_forms.inflect(name, "accs")
        return form.capitalize() if word_forms.is_name(name) else form

    @staticmethod
    def _alive(name):
        return word_forms.is_person(name) or word_forms.is_name(name)

    # ---------------------------------------------------------- помнить вопрос

    def plain(self, question):
        """Ответ без объяснения, чего не хватает."""
        return super().ask(question)

    def ask(self, question):
        answer = self.plain(question)
        if not answer.startswith("Не знаю:") or "спорят" in answer:
            return answer
        why = self.why_not(question)
        if self._pair_of(question):
            self.open[question] = why
            if len(self.open) > MANY:
                del self.open[next(iter(self.open))]
        return f"Не знаю. {why}" if why else answer

    def _came_back(self):
        """Вопросы, на которые теперь есть ответ или до ответа стало ближе."""
        known = (self.facts, self.denied, self.chains, self.confirmed, self.opposite, self.one_way, self.mutual,
                 self.refuted, self.dropped)
        if self._thought == known:
            return []               # ничего нового не узнал, значит, и ответ прежний
        self._thought = tuple(part.copy() for part in known)
        found = []
        for question, why in list(self.open.items()):
            answer = self.plain(question)
            if answer.startswith("Предположение"):
                continue                                    # подождём, что скажет владелец
            if not answer.startswith("Не знаю"):
                del self.open[question]
                found.append(f"Кстати, теперь могу ответить на «{question}» {answer}")
                continue
            now = self.why_not(question)
            if now and now != why:
                self.open[question] = now
                found.append(f"Про «{question}» уже ближе. {now}")
        return found

    def hear(self, text):
        answer = super().hear(text)
        if "?" in text and "→" not in text and "->" not in text:
            return answer
        return "\n".join([answer, *self._came_back()])


if __name__ == "__main__":
    talk(Curious(), "Урок 6. Спрашивай, а если не знаю, скажу, чего мне не хватает.")
