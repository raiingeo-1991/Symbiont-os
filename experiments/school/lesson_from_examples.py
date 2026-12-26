"""Школа Сима, урок 2: понять правило из примеров.

Опыт. Ядро этот файл не использует, в память Сима он ничего не пишет.

В уроке 1 мы сами сказали Симу, что «старше» складывается в цепочку. Здесь он этого не знает
ни про одно слово. Ему показывают примеры с ответами, а он проверяет догадку:

    Хлеб дороже соли, соль дороже воды → хлеб дороже воды? да

    1. ДОГАДКА       может, «дороже» складывается?
    2. ПРОВЕРКА      подошли ли к ней разные примеры (ENOUGH штук);
    3. ВОПРОС        «Я правильно понял?» Знанием догадку делает только «да» владельца;
    4. ОСТОРОЖНОСТЬ  один пример против, и правило снимается, даже подтверждённое;
    5. ПЕРЕСПРОС     если против один пример, а за много, Сим спрашивает, нет ли в нём ошибки.

Примеры — это упражнения, а не факты: про настоящий хлеб Сим из них ничего не запоминает.

Попробовать:  python3 -m experiments.school.lesson_from_examples
"""
from __future__ import annotations

import re

from experiments.school.lesson_who_is_older import Lesson, words

ENOUGH = 3          # сколько разных примеров нужно, чтобы появилась догадка (см. life_33_days.py)
ASK_BACK = True     # переспрашивать, если один пример спорит со многими
ARROW = re.compile(r"→|->|=>")


class Pupil(Lesson):
    def __init__(self):
        super().__init__()
        self.chains = set()         # урок 1 всё это знал заранее, а здесь надо понять самому
        self.one_way = set()
        self.examples = {}          # слово -> {пример: да или нет}
        self.shown = {}             # пример -> (что известно, вопрос) теми словами, какими их сказали
        self.confirmed = set()      # владелец сказал «да»
        self.waiting = None         # о каком слове Сим сейчас спросил
        self.doubt = None           # (слово, пример): в этом примере нет ли ошибки?
        self.checked = set()        # про эти примеры владелец уже сказал: верные

    # ---------------------------------------------------------- учиться

    def example(self, text):
        """Разобрать пример с ответом и сказать, что он изменил."""
        parts = ARROW.split(str(text))
        asked = re.fullmatch(r"\s*(.+?)\?\s*(да|нет)[\s.!]*", parts[-1], re.IGNORECASE)
        if len(parts) != 2 or not asked:
            return "Пример пишется так: Хлеб дороже соли, соль дороже воды → хлеб дороже воды? да"
        task = Lesson()
        task.opposite = self.opposite
        # отдельный листок: слова из упражнения не становятся фактами
        said = [piece for piece in re.split(r"[,;.]", parts[0]) if piece.strip()]
        question = words(asked[1])
        if len(question) != 3 or not said or not all(task.learn(piece) for piece in said):
            return "Этот пример я не смог прочитать."
        who, whom = task.sides(question[0], question[1], question[2])
        who, relation, whom = task.turned(who, question[1], whom)
        task.chains = {relation}    # а если бы это слово складывалось?
        steps = task.path(who, relation, whom)
        if not steps or len(steps) < 2:
            return "Этот пример не про цепочку: складывать в нём нечего."
        yes = asked[2].lower() == "да"
        self.waiting = self.doubt = None        # новый пример: прежний вопрос остался без ответа
        key = tuple(sorted(task.turned(*fact[:3]) for fact in steps))
        self.examples.setdefault(relation, {})[key] = yes
        self.shown[key] = (", ".join(fact.said for fact in steps), asked[1].strip())
        return self._think(relation)

    def _think(self, relation):
        answers = list(self.examples[relation].values())
        if not all(answers):
            knew = relation in self.chains
            self.chains.discard(relation)
            self.confirmed.discard(relation)
            against = [key for key, yes in self.examples[relation].items() if not yes]
            if ASK_BACK and len(against) == 1 and answers.count(True) >= ENOUGH and against[0] not in self.checked:
                self.doubt = (relation, against[0])
                said = "«{} → {}? нет»".format(*self.shown[against[0]])
                return (f"Странно: за «{relation}» примеров {answers.count(True)}, а против один: {said}. "
                        "Пока правилом не пользуюсь. Тот пример точно верный? (да / нет)")
            return (f"«{relation}» в цепочку не складывается: есть пример против."
                    + (" Я думал иначе, исправляюсь." if knew else ""))
        if relation in self.confirmed:
            return f"Да, «{relation}» складывается, это я уже знаю."
        if len(answers) < ENOUGH:
            return f"Может быть, «{relation}» складывается в цепочку. Подошло примеров: {len(answers)}, этого мало. Дай ещё."
        self.chains.add(relation)
        self.waiting = relation
        return self._guess(relation, len(answers))

    def _guess(self, relation, count):
        return (f"Догадка: «{relation}» складывается в цепочку. Подошло примеров: {count}, "
                "против нет. Я правильно понял? (да / нет)")

    def reply(self, yes):
        """Ответ владельца на «Я правильно понял?»."""
        if self.doubt:
            (relation, key), self.doubt = self.doubt, None
            if yes:
                self.checked.add(key)
                return f"Тогда «{relation}» в цепочку не складывается. Исправляюсь."
            del self.examples[relation][key]
            return f"Хорошо, тот пример забыл. {self._think(relation)}"
        relation, self.waiting = self.waiting, None
        if relation is None:
            return "Я сейчас ни о чём не спрашивал."
        if yes:
            self.confirmed.add(relation)
            return f"Запомнил: «{relation}» складывается."
        self.chains.discard(relation)
        self.examples.pop(relation, None)
        return f"Понял, значит, про «{relation}» я ошибся. Начну сначала."

    # ---------------------------------------------------------- отвечать

    def ask(self, question):
        answer = super().ask(question)
        guessed = {rel for rel in self.chains - self.confirmed}
        used = {self.turned("а", word, "б")[1] for word in words(question)}
        if "Вывод из" in answer and guessed & used:
            return f"Предположение, ты его ещё не подтвердил. {answer}"
        return answer

    def knows(self):
        lines = []
        for relation, examples in self.examples.items():
            state = ("складывается, ты подтвердил" if relation in self.confirmed else
                     "наверное, складывается" if relation in self.chains else
                     "не складывается" if not all(examples.values()) else "пока не понял")
            lines.append(f"• «{relation}»: {state} (примеров: {len(examples)})")
        return "\n".join(lines) or "Пока ничего. Покажи примеры."

    def hear(self, text):
        low = " ".join(words(text))
        if ARROW.search(text):
            return self.example(text)
        if low in ("да", "нет"):
            return self.reply(low == "да")
        if low == "что ты понял":
            return self.knows()
        if "?" in text:
            return self.ask(text)
        return "Понял." if self.learn(text) else "Таких фраз я ещё не проходил."


if __name__ == "__main__":
    pupil = Pupil()
    print("Урок 2. Покажи пример: Хлеб дороже соли, соль дороже воды → хлеб дороже воды? да")
    print("Ещё можно сказать факт, задать вопрос или спросить «что ты понял?». Пустая строка — выход.")
    try:
        while text := input("> ").strip():
            print(pupil.hear(text))
    except (EOFError, KeyboardInterrupt):
        print()
