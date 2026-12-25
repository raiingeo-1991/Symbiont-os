"""Школа Сима, урок 8: выпускной. Все навыки в одном сюжете.

    python3 -m experiments.school.graduation          # посмотреть экзамен
    python3 -m experiments.school.graduation talk     # поговорить с выпускником самому

Кто съел пирог? Пирог стоял на высокой полке под тяжёлой крышкой. Достать его мог только тот, кто выше
Ольги и сильнее Димы. Сим начинает с пустой головой: сначала учится словам, потом спит, утром слушает
свидетелей. Кто-то говорит наоборот, кто-то ошибся, кому-то нельзя верить.

Для сюжета понадобились два новых умения:
    ДВА УСЛОВИЯ     «кто выше Ольги и сильнее Димы?»: кто точно, а кого пока нельзя исключить;
    ПОПРАВКА        «неправда, Нина выше Кати»: вычеркнуть сказанное и передумать всё, что из него следовало.

После показа тот же сюжет проходит ещё 60 раз с другими именами: выучить ответы наизусть нельзя.
"""
from __future__ import annotations

import random
import re
import sys
import tempfile
from pathlib import Path

from core import word_forms
from experiments.school.lesson_curious import Curious
from experiments.school.lesson_notebook import BOOK, talk
from experiments.school.lesson_who_is_older import Lesson, words


class Graduate(Curious):

    # ---------------------------------------------------------- два условия

    def _conditions(self, question):
        """«кто выше Ольги и сильнее Димы?» -> [(выше, ольги), (сильнее, димы)], иначе None."""
        w = words(question)
        if len(w) >= 6 and len(w) % 3 == 0 and w[0] == "кто" and all(word == "и" for word in w[3::3]):
            pairs = [(w[i + 1], w[i + 2]) for i in range(0, len(w), 3)]
            if all(self._is_relation(relation) for relation, _ in pairs):
                return pairs
        return None

    def _sift(self, pairs):
        """Разложить всех, кого знает: (точно подходят, нельзя исключить)."""
        people, sure, maybe = [], [], []
        for relation, whom in pairs:
            people += [name for name in self.everyone(self.opposite.get(relation, relation)) if name not in people]
        for name in people:
            answers = ["Нет" if name == self.name(whom) else super(Curious, self).ask(f"{name} {relation} {whom}?")
                       for relation, whom in pairs]
            if all(answer.startswith("Да") for answer in answers):
                sure.append((name, answers))
            elif not any(answer.startswith("Нет") for answer in answers):
                maybe.append(name)
        return sure, maybe

    def plain(self, question):
        pairs = self._conditions(question)
        if pairs is None:
            return super().plain(question)
        sure, maybe = self._sift(pairs)
        doubt = f" Не могу исключить: {', '.join(self.show(name) for name in maybe)}." if maybe else ""
        if not sure:
            return f"Не знаю: точно не подходит никто.{doubt}" if maybe else "Никто из тех, о ком ты говорил."
        because = " ".join(answer.split(". ", 1)[1] for _, answers in sure for answer in answers)
        return f"{', '.join(self.show(name) for name, _ in sure)}. {because}{doubt}"

    def why_not(self, question):
        pairs = self._conditions(question)
        if pairs is None:
            return super().why_not(question)
        _, maybe = self._sift(pairs)
        needs = []
        for name in maybe:
            for relation, whom in pairs:
                if super(Curious, self).ask(f"{name} {relation} {whom}?").startswith("Не знаю"):
                    needs.append(f"{self.show(name)} {relation} {whom.capitalize()}?")
        return f"Не могу исключить: {', '.join(self.show(name) for name in maybe)}. Узнать бы: {' '.join(needs)}"

    def _pair_of(self, question):
        if self._conditions(question):
            return self._conditions(question)       # такой вопрос тоже стоит запомнить
        return super()._pair_of(question)

    # ---------------------------------------------------------- поправка

    def _take_back(self, text):
        said = Lesson()
        said.opposite = self.opposite
        if not said.learn(text):
            return "Не понял, что вычеркнуть."
        wrong = {said.turned(*fact[:3]) for fact in said.facts}
        left = [fact for fact in self.facts if self.turned(*fact[:3]) not in wrong]
        if len(left) == len(self.facts):
            return "Такого ты мне не говорил."
        self.facts = left
        return "Вычеркнул и передумал всё, что из этого следовало."

    def hear(self, text):
        back = re.match(r"\s*неправда\s*[,:]\s*(.+)", str(text), re.IGNORECASE)
        if back:
            return "\n".join([self._take_back(back[1]), *self._came_back()])
        return super().hear(text)


# ==================================================================== экзамен

CAST = {"high": "Марк", "tall": "Катя", "mark": "Ольга", "low": "Нина", "strong": "Борис", "weak": "Дима"}
OTHERS = "Аня Витя Лена Олег Рита Соня Иван Вера Глеб Дарья Егор Игорь Павел Роман Тимур Антон Галина Елена".split()


def story(cast):
    """[(что проверяем, что говорим, что должно быть в ответе, чего быть не должно)]; «ночь» — перезапуск."""
    high, tall, mark, low, strong, weak = (cast[key] for key in ("high", "tall", "mark", "low", "strong", "weak"))
    a, b, c, d, e, f, g, h, i = cast["class"]
    gen = {name: word_forms.inflect(name, "gent").capitalize() for name in (*cast["class"], *list(cast.values())[:6])}
    acc = {name: word_forms.inflect(name, "accs").capitalize() for name in cast["class"]}
    case = f"кто выше {gen[mark]} и сильнее {gen[weak]}?"
    steps = [("Начинает с пустой головой", "что ты понял?", ["Пока ничего"], [])]
    for more, less in (("выше", "ниже"), ("сильнее", "слабее")):
        steps += [
            (None, f"{a} {more} {gen[b]}, {b} {more} {gen[c]} → {a} {more} {gen[c]}? да", [], []),
            (None, f"{d} {more} {gen[e]}, {e} {more} {gen[f]} → {d} {more} {gen[f]}? да", [], []),
            (f"Сам предлагает правило про «{more}»", f"{g} {more} {gen[h]}, {h} {more} {gen[i]} → {g} {more} {gen[i]}? да",
             ["Бывает ли"], []),
            (None, "не бывает", ["Запомнил"], []),
            (None, f"{a} {more} {gen[b]} → {b} {less} {gen[a]}? да", [], []),
            (None, f"{c} {less} {gen[d]} → {d} {more} {gen[c]}? да", [], []),
            (f"Видит, что «{less}» — это «{more}» наоборот", f"{e} {more} {gen[f]} → {f} {less} {gen[e]}? да",
             ["с двух сторон", "Бывает ли"], []),
            (None, "не бывает", ["Запомнил"], []),
            (None, f"{a} {more} {gen[b]} → {b} {more} {gen[a]}? нет", [], []),
            (None, f"{c} {more} {gen[d]} → {d} {more} {gen[c]}? нет", [], []),
            (f"Понимает, что «{more}» не бывает взаимно", f"{e} {more} {gen[f]} → {f} {more} {gen[e]}? нет",
             ["в одну сторону"], []),
            (None, "не бывает", ["Запомнил"], []),
        ]
    steps += [
        ("Сомневается, когда ему врут", f"{b} выше {gen[d]}, {d} выше {gen[g]} → {b} выше {gen[g]}? нет",
         ["Странно", "точно верный"], []),
        ("Признаёт чужую описку и возвращается к правилу", "нет", ["тот пример забыл", "складывается"], []),
        (None, "не бывает", ["Запомнил"], []),
        (None, f"{a} видит {acc[b]}", ["Понял"], []),
        (None, f"{b} видит {acc[c]}", ["Понял"], []),
        (None, f"{a} не видит {acc[c]}", ["Понял"], []),
        (None, f"{d} видит {acc[e]}, {e} видит {acc[f]} → {d} видит {acc[f]}? да", [], []),
        (None, f"{e} видит {acc[f]}, {f} видит {acc[g]} → {e} видит {acc[g]}? да", [], []),
        ("Сам находит, почему совпадение не правило", f"{g} видит {acc[h]}, {h} видит {acc[i]} → {g} видит {acc[i]}? да",
         ["Нашёл сам"], ["складывается, "]),
        ("ночь", "", [], []),
        ("Утром помнит, чему научился", "что ты понял?", ["«выше»", "«сильнее»", "«видит»"], []),
        (None, f"{high} выше {gen[tall]}", ["Понял"], []),
        ("Слышит фразу, сказанную наоборот", f"{gen[mark]} выше {tall}", ["Понял"], []),
        (None, f"{low} намного ниже {gen[mark]}", ["Понял"], []),
        (None, f"{weak} ниже {gen[low]}", ["Понял"], []),
        (None, f"{strong} ниже {gen[high]}", ["Понял"], []),
        (None, f"{strong} сильнее {gen[weak]}", ["Понял"], []),
        (None, f"{tall} слабее {gen[weak]}", ["Понял"], []),
        (None, f"{high} слабее {gen[strong]}", ["Понял"], []),
        ("Соединяет два правила сразу", f"{weak} ниже {gen[high]}?", ["Да. Вывод из"], []),
        ("Не обвиняет раньше времени и говорит, чего не хватает", case,
         ["Не знаю", "Не могу исключить", high, strong, "Узнать бы"], [tall + " ", low + " выше"]),
        (None, f"{low} выше {gen[tall]}", ["Понял"], []),
        ("Замечает, что свидетели спорят", f"{low} выше {gen[tall]}?", ["спорят"], []),
        ("Умеет вычеркнуть неправду", f"неправда, {low} выше {gen[tall]}", ["Вычеркнул"], []),
        ("И возвращается к верному ответу", f"{low} выше {gen[tall]}?", ["Нет. Вывод из"], ["спорят"]),
        ("Исключает подозреваемого", f"{strong} ниже {gen[low]}", ["Не могу исключить: " + high], ["исключить: " + strong]),
        ("Сам возвращается к главному вопросу", f"{weak} слабее {gen[high]}",
         ["Кстати, теперь могу ответить", f"» {high}."], ["Не могу исключить"]),
        ("Мог достать — ещё не значит съел", f"{high} съел пирог?", ["Не знаю"], ["Да.", "Нет."]),
    ]
    return steps


def exam(cast, folder, show=False):
    """Пройти сюжет. Возвращает [(навык, сдал ли, что сказал)]."""
    book = Path(folder) / f"{'-'.join(cast['class'])}.txt"
    pupil, marks = Graduate(book), []
    write = pupil.save
    pupil.save = lambda: None           # на телефоне запись медленная: на экзамене пишем один раз, перед сном
    for skill, line, need, never in story(cast):
        if skill == "ночь":
            write()
            pupil = Graduate(book)
            if show:
                print("\n    🌙 Ночь. Сим выключился и утром проснулся с одной тетрадью.")
                print(f"\n    Пропал пирог! Он стоял на высокой полке под тяжёлой крышкой.\n"
                      f"    Подозреваемые: {', '.join(list(cast.values())[:6])}.\n")
            continue
        answer = pupil.hear(line)
        good = all(part in answer for part in need) and not any(part in answer for part in never)
        if skill or not good:
            marks.append((skill or line, good, answer))
        if show and skill:
            print(f"{'✓' if good else '✗'} {skill}\n    > {line}\n    {answer.replace(chr(10), chr(10) + '    ')}")
    return marks


def another_cast(seed):
    rnd = random.Random(seed)
    names = rnd.sample([*CAST.values(), *OTHERS], 15)
    return dict(zip(CAST, names)) | {"class": names[6:]}


def main():
    if not word_forms.available():
        print("Нужен словарь: python3 -m pip install pymorphy3")
        return 1
    with tempfile.TemporaryDirectory() as folder:
        print("ВЫПУСКНОЙ ЭКЗАМЕН СИМА: «Кто съел пирог?»\n")
        marks = exam(CAST | {"class": OTHERS[:9]}, folder, show=True)
        passed = sum(good for _, good, _ in marks)
        print(f"\nНавыков: {passed} из {len(marks)}")
        print("Теперь 60 раз с другими именами, подожди немного…", flush=True)
        failed = [(seed, mark) for seed in range(60) for mark in exam(another_cast(seed), folder) if not mark[1]]
    print(f"Тот же сюжет с другими именами: 60 раз, ошибок {len(failed)}")
    for seed, (skill, _, answer) in failed[:5]:
        print(f"    ✗ №{seed} {skill}: {answer[:200]}")
    if passed == len(marks) and not failed:
        print("\n🎓 ЭКЗАМЕН СДАН. Сим окончил первую школу.")
        return 0
    print("\nНе сдал. Есть над чем поработать.")
    return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["talk"]:
        talk(Graduate(), "Выпускник слушает. Можно всё, что было в уроках, а ещё «кто выше Ольги и сильнее Димы?» "
                         f"и «неправда, …».\nТетрадь: {BOOK}")
    else:
        sys.exit(main())
