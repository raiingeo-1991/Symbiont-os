"""Школа Сима, урок 5: тетрадь.

Опыт. Ядро этот файл не использует. Память Сима урок не трогает: у школы своя тетрадь, data/school/notebook.txt
(папка data/ не попадает в git, на GitHub тетрадь не уйдёт).

В тетради не факты («Аня старше Бори»), а ПОНЯТОЕ, и к каждой мысли записано, откуда она взялась:

    складывается | старше | подтверждено | Аня старше Бори, Боря старше Вити → Аня старше Вити? да ;; … | 3f2a9c1b
    одна сторона | любит | отвергнуто: ты сказал, бывает, что … | … | 77d0e6a2

Её можно открыть и прочитать. Вычеркнуть мысль — удалить строку или поставить перед ней «#».
Последнее слово в строке — отпечаток. Если строку поправили, отпечаток не сойдётся, и Сим ей не поверит, а скажет.
Это защита от случайной правки, а не от взломщика: кто знает, как считается отпечаток, тот его пересчитает.

Попробовать:  python3 -m experiments.school.lesson_notebook
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from core.utils import atomic_write
from experiments.school.lesson_two_sides import Idea, TwoSides

BOOK = Path(__file__).resolve().parents[2] / "data" / "school" / "notebook.txt"
HEAD = "# Тетрадь Сима: что он понял и из чего. Вычеркнуть мысль: удали строку или поставь перед ней #."
CHAIN = "складывается"
SURE, WRONG, LEARNING, MIXED = "подтверждено", "отвергнуто", "учу", "бывает по-разному"


def print_of(fields):
    return hashlib.sha256(" | ".join(fields).encode("utf-8")).hexdigest()[:8]


class Keeper(TwoSides):
    def __init__(self, book=BOOK):
        super().__init__()
        self.book = Path(book)
        self.not_mine = []          # строки, отпечаток которых не сошёлся: не верим, но и не выбрасываем
        self.broken = None          # сюда отложили испорченную тетрадь, если такая была
        self.order = []             # в каком порядке приходило понимание
        self._open()

    # ---------------------------------------------------------- записать

    def _chain_line(self, word):
        examples = [f"{known} → {question}? {'да' if self.examples[word][key] else 'нет'}"
                    for key in self.examples.get(word, {}) for known, question in [self.shown[key]]]
        state = (f"{WRONG}: {self.refuted[word]}" if word in self.refuted else
                 SURE if word in self.confirmed else
                 MIXED if self.checked & set(self.examples.get(word, {})) else LEARNING)
        return [CHAIN, word, state, " ;; ".join(examples)]

    def _turn_line(self, pair):
        cases = self.turns[pair]
        examples = [f"{said} → {question}? {'да' if cases[case] else 'нет'}"
                    for case in cases for said, question in [self.told[pair, case]]]
        wrong = next(((idea, why) for idea, why in self.dropped.items() if idea.words == pair), None)
        idea = self.ideas.get(pair)
        kind = idea.kind if idea else wrong[0].kind if wrong else "перевёртыши" if len(pair) == 2 else "стороны"
        state = SURE if idea else f"{WRONG}: {wrong[1]}" if wrong else \
            MIXED if any((pair, case) in self.checked for case in cases) else LEARNING
        return [kind, " / ".join(pair), state, " ;; ".join(examples)]

    def _lines(self):
        now = [("цепочка", word) for word in self.examples] + [("стороны", pair) for pair in self.turns]
        self.order = [item for item in self.order if item in now] + [item for item in now if item not in self.order]
        rows = [self._chain_line(what) if kind == "цепочка" else self._turn_line(what) for kind, what in self.order]
        return [" | ".join([*row, print_of(row)]) for row in rows if row[3]]

    def save(self):
        self.book.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.book, "\n".join([HEAD, *self._lines(), *self.not_mine]) + "\n")

    # ---------------------------------------------------------- прочитать

    def _open(self):
        if not self.book.exists():
            return
        data = self.book.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:      # файл оборвался или испорчен: сберечь как есть, а прочитать что можно
            self.broken = self.book.with_name(self.book.stem + ".broken" + self.book.suffix)
            self.broken.write_bytes(data)
            text = data.decode("utf-8", errors="replace")
        for line in text.split("\n"):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            row = line.split(" | ")
            if len(row) != 5 or print_of(row[:4]) != row[4].strip() or not self._remember(*row[:4]):
                self.not_mine.append(line)

    def _remember(self, kind, name, state, examples):
        """Пройти примеры заново и вспомнить, что решил владелец. False — в строке что-то не так."""
        pair = tuple(name.split(" / "))
        for example in examples.split(" ;; "):
            super().example(example)
        self.idea = self.strange = self.waiting = self.doubt = None
        why = state.partition(": ")[2]
        if kind == CHAIN:
            word = self.opposite.get(name, name)
            if word not in self.examples:
                return False
            self.order.append(("цепочка", word))
            if state == MIXED:              # пример против уже проверен: не переспрашивать каждый день
                self.checked |= {key for key, yes in self.examples[word].items() if not yes}
            elif state == SURE:
                self.chains.add(word)
                self.confirmed.add(word)
            elif state.startswith(WRONG):
                self._refute(word, why)
            return True
        if pair not in self.turns:
            return False
        self.order.append(("стороны", pair))
        if state == MIXED:
            self.checked |= {(pair, case) for case in self.turns[pair]}
        elif state == SURE:
            self._believe(Idea(kind, pair))
        elif state.startswith(WRONG):
            self.dropped[Idea(kind, pair)] = why
        return True

    # ---------------------------------------------------------- начать день

    def unasked(self):
        """Вопрос, на который владелец не успел ответить, или пустая строка."""
        for kind, what in self.order:
            answer = ""
            if kind == "цепочка" and what not in self.confirmed and what not in self.refuted:
                answer = self._think(what)
            elif kind == "стороны" and what not in self.ideas and not any(i.words == what for i in self.dropped):
                answer = self._think_turn(what)
            if self.idea or self.waiting or self.strange or self.doubt:
                return answer
        return ""

    def morning(self):
        lines = []
        if self.order:
            lines.append(f"Помню из тетради:\n{self.knows()}")
        if self.not_mine:
            lines.append(f"Не поверил строкам, которые кто-то поправил: {len(self.not_mine)}. Они остались в тетради.")
        if self.broken:
            lines.append(f"Тетрадь была испорчена. Прочитал что смог, а прежний файл сберёг: {self.broken.name}.")
        question = self.unasked()
        if question:
            lines.append(f"С прошлого раза остался вопрос. {question}")
        return "\n".join(lines) or "Тетрадь пуста. Покажи примеры."

    def hear(self, text):
        before = self._lines()
        answer = super().hear(text)
        if self._lines() != before:
            self.save()
        return answer


def talk(pupil, title):
    print(title)
    print(pupil.morning())
    print("Пустая строка — выход.")
    try:
        while text := input("> ").strip():
            print(pupil.hear(text))
    except (EOFError, KeyboardInterrupt):
        print()


if __name__ == "__main__":
    talk(Keeper(), f"Урок 5. Тетрадь лежит здесь: {BOOK}")
