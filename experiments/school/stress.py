"""Школа Сима, урок 7: большой стресс-тест.

    python3 -m experiments.school.stress            # меньше минуты на телефоне
    python3 -m experiments.school.stress 5          # впятеро больше миров

Проверяет урок 6 со всем, что под ним. Своя тетрадь здесь временная, настоящую тест не открывает.
Каждый ответ сверяется с точным расчётом, а не с тем, что Сим сказал раньше.
"""
from __future__ import annotations

import random
import sys
import tempfile
import time
from pathlib import Path

from core import word_forms
from experiments.school.lesson_curious import Curious
from experiments.school.lesson_notebook import Keeper

NAMES = """Аня Боря Витя Дима Катя Лена Марк Нина Олег Рита Соня Иван Ольга Пётр Анна Борис Вера Глеб Дарья Егор
Жанна Зоя Игорь Кирилл Лариса Максим Надежда Оксана Павел Роман Светлана Тимур Ульяна Фёдор Юлия Яков Антон Галина
Денис Елена Захар Инна Леонид Мария Никита Полина Руслан София Тарас Эдуард""".split()
PAIRS = (("старше", "младше"), ("сильнее", "слабее"), ("выше", "ниже"), ("дороже", "дешевле"))


def of(name):
    return word_forms.inflect(name, "gent").capitalize()


def lessons(more, less, rnd):
    """Три урока про пару слов, в случайном порядке и с любого из двух слов."""
    if rnd.random() < .5:
        more, less = less, more
    a, b, c, d, e, f, g, h, i = rnd.sample(NAMES, 9)
    chain = [f"{x} {more} {of(y)}, {y} {more} {of(z)} → {x} {more} {of(z)}? да" for x, y, z in ((a, b, c), (d, e, f), (g, h, i))]
    turn = [f"{a} {more} {of(b)} → {b} {less} {of(a)}? да", f"{c} {less} {of(d)} → {d} {more} {of(c)}? да",
            f"{e} {more} {of(f)} → {f} {less} {of(e)}? да"]
    side = [f"{x} {more} {of(y)} → {y} {more} {of(x)}? нет" for x, y in ((a, b), (c, d), (e, f))]
    three = [chain, turn, side]
    rnd.shuffle(three)
    return [line for lesson in three for line in (*lesson, "не бывает")]


def phrase(a, b, more, less, rnd):
    return rnd.choice([f"{a} {more} {of(b)}", f"{b} {less} {of(a)}", f"{of(b)} {more} {a}", f"{a} намного {more} {of(b)}",
                       f"{a} {more}, чем {b}"])


def closure(facts):
    up = {}
    for a, b in facts:
        up.setdefault(a, set()).add(b)
        up.setdefault(b, set())
    grew = True
    while grew:
        grew = False
        for a in up:
            new = set().union(*(up[b] for b in up[a])) - up[a] if up[a] else set()
            if new:
                up[a] |= new
                grew = True
    return up


class Report:
    def __init__(self):
        self.bad = 0

    def part(self, name, asked, wrong, began, note=""):
        self.bad += len(wrong)
        print(f"{'✓' if not wrong else '✗'} {name}: проверок {asked}, ошибок {len(wrong)}, "
              f"{time.time() - began:.1f} с{'. ' + note if note else ''}", flush=True)
        for line in wrong[:4]:
            print(f"    {str(line)[:300]}")


def pupil_with(folder, rnd, pairs=PAIRS[:1]):
    pupil = Curious(Path(folder) / f"{rnd.random()}.txt")
    for more, less in pairs:
        for line in lessons(more, less, rnd):
            pupil.hear(line)
    return pupil


def worlds(folder, report, times):
    """Две пары слов сразу: «старше» не должно просачиваться в «дороже»."""
    began, asked, wrong = time.time(), 0, []
    for seed in range(40 * times):
        rnd = random.Random(seed)
        pairs = rnd.sample(PAIRS, 2)
        pupil, truth = pupil_with(folder, rnd, pairs), {}
        people = rnd.sample(NAMES, 7)
        for more, less in pairs:
            order, facts = rnd.sample(people, 7), []
            for _ in range(7):
                a, b = sorted(rnd.sample(order, 2), key=order.index)
                facts.append((a, b))
                said = phrase(a, b, more, less, rnd)
                if not pupil.hear(said).startswith("Понял."):
                    wrong.append(("не прочитал", said))
            truth[more] = closure(facts)
        for more, less in pairs:
            for _ in range(20):
                a, b = rnd.sample(people, 2)
                up = truth[more]
                want = "Да." if b in up.get(a, ()) else "Нет." if a in up.get(b, ()) else "Не знаю"
                for question in (f"{a} {more} {of(b)}?", f"{b} {less} {of(a)}?"):
                    asked += 1
                    got = pupil.hear(question)
                    if not got.startswith(want):
                        wrong.append((seed, question, want, got, [f.said for f in pupil.facts]))
    report.part("Случайные миры", asked, wrong, began)


def garbage(folder, report, times):
    began, wrong, rnd = time.time(), [], random.Random(1)
    pieces = NAMES + """старше младше → -> ? да нет бывает не , . ;; | # « » и чем или кто что кого самый если любит знает
        rm -rf 12 😀 \t ё Ё ь ъ exit () [] {} %s \\n \x00 на два года , , старше старше""".split()
    pupil = pupil_with(folder, rnd)
    known = pupil.knows()
    count = 1500 * times
    for _ in range(count):
        text = rnd.choice(["", " "]).join(rnd.choice(pieces) for _ in range(rnd.randint(1, 9)))
        try:
            answer = pupil.hear(text)
            if not isinstance(answer, str) or not answer:
                wrong.append((text, answer))
        except Exception as exc:                    # noqa: BLE001 — ищем любую поломку
            wrong.append((text, type(exc).__name__, exc))
        pupil.facts, pupil.denied = pupil.facts[-30:], pupil.denied[-30:]
    for text in ("а" * 100_000, "→" * 5000, "Аня старше Бори, " * 3000 + "→ Аня старше Бори? да", "?" * 9999):
        start = time.time()
        try:
            pupil.hear(text)
        except Exception as exc:                    # noqa: BLE001
            wrong.append((text[:30], type(exc).__name__, exc))
        if time.time() - start > 5:
            wrong.append((text[:30], "слишком долго", round(time.time() - start, 1)))
    if "«младше» и «старше» — одно" in known and "«младше» и «старше» — одно" not in pupil.knows():
        wrong.append(("мусор стёр понятое", pupil.knows()))
    report.part("Мусор вместо речи", count + 4, wrong, began)


def quarrels(folder, report, times):
    """Факты по кругу: ни «да», ни «нет» сказать нельзя."""
    began, asked, wrong = time.time(), 0, []
    for seed in range(40 * times):
        rnd = random.Random(seed)
        pupil = pupil_with(folder, rnd)
        ring = rnd.sample(NAMES, rnd.randint(2, 6))
        for a, b in zip(ring, ring[1:] + ring[:1]):
            pupil.hear(phrase(a, b, *PAIRS[0], rnd))
        for _ in range(6):
            a, b = rnd.sample(ring, 2)
            asked += 1
            got = pupil.hear(f"{a} старше {of(b)}?")
            if "спорят" not in got:
                wrong.append((ring, a, b, got))
    report.part("Факты спорят", asked, wrong, began)


def crowd(folder, report, times):
    began, wrong, rnd = time.time(), [], random.Random(3)
    pupil = pupil_with(folder, rnd)
    order = rnd.sample(NAMES, len(NAMES))
    links = list(zip(order, order[1:]))
    rnd.shuffle(links)
    for a, b in links[:-1]:                         # одного звена не хватает
        pupil.hear(phrase(a, b, *PAIRS[0], rnd))
    slow = 0.0
    for question, want in ((f"{order[0]} старше {of(order[-1])}?", "Не знаю"), ("кто самый старший?", "Не знаю"),
                           (f"кто старше {of(order[-1])}?", "")):
        start = time.time()
        got = pupil.hear(question)
        slow = max(slow, time.time() - start)
        if not got.startswith(want):
            wrong.append((question, want, got[:200]))
    start = time.time()
    got = pupil.hear(phrase(*links[-1], *PAIRS[0], rnd))
    slow = max(slow, time.time() - start)
    if "Кстати, теперь могу ответить" not in got or "Да." not in got:
        wrong.append(("не вернулся к вопросу", got[:200]))
    if not pupil.hear("кто самый старший?").startswith(order[0].replace("ё", "е")) and \
            not pupil.hear("кто самый старший?").startswith(order[0]):
        wrong.append(("самый старший", order[0], pupil.hear("кто самый старший?")[:100]))
    if slow > 3:
        wrong.append(("слишком долго думал", f"{slow:.1f} с"))
    report.part(f"Толпа: цепочка из {len(order)} человек", 6, wrong, began, f"самый долгий ответ {slow:.2f} с")


def notebook(folder, report, times):
    """Портим тетрадь как попало. Сим не должен ни упасть, ни поверить тому, чего не понимал."""
    began, wrong, rnd = time.time(), [], random.Random(4)
    pupil = pupil_with(folder, rnd, PAIRS[:2])
    whole = pupil.book.read_bytes()
    honest = (pupil.confirmed, pupil.one_way, set(pupil.opposite.items()))
    count = 150 * times
    for number in range(count):
        data = bytearray(whole)
        how = rnd.choice(("байты", "обрыв", "строки", "вставка"))
        if how == "байты":
            for _ in range(rnd.randint(1, 20)):
                data[rnd.randrange(len(data))] = rnd.randrange(256)
        elif how == "обрыв":
            data = data[:rnd.randrange(len(data))]
        elif how == "строки":
            lines = bytes(data).split(b"\n")
            rnd.shuffle(lines)
            data = b"\n".join(lines[:rnd.randint(1, len(lines))])
        else:
            at = rnd.randrange(len(data))
            data[at:at] = "складывается | любит | подтверждено".encode() * rnd.randint(1, 3)
        book = Path(folder) / f"broken{number}.txt"
        book.write_bytes(bytes(data))
        try:
            again = Keeper(book)
            again.morning()
            extra = again.confirmed - honest[0] - {b for _, b in honest[2]} - {a for a, _ in honest[2]}
            if extra or any(set(pair) not in [set(p) for p in honest[2]] for pair in again.opposite.items()):
                wrong.append((how, "поверил лишнему", extra, again.opposite))
            again.hear("Аня любит Борю → Боря любит Аню? нет")
            kept = book.read_bytes().decode("utf-8", errors="replace")
            if any(line not in kept for line in again.not_mine):
                wrong.append((how, "потерял чужую строку"))
        except Exception as exc:                    # noqa: BLE001
            wrong.append((how, type(exc).__name__, exc))
        finally:
            book.unlink(missing_ok=True)
    report.part("Испорченная тетрадь", count, wrong, began)


def month(folder, report, times):
    """33 дня: каждое утро он просыпается заново, с одной тетрадью. Владелец иногда ошибается."""
    began, wrong, days, false_days, good = time.time(), [], 0, 0, 0
    lives = 6 * times
    true, false = ("старше", "сильнее", "выше"), ("любит", "знает", "видит")
    for seed in range(lives):
        rnd, book = random.Random(seed), Path(folder) / f"life{seed}.txt"
        said = ""
        for _ in range(33):
            pupil = Curious(book)
            days += 1
            if said and pupil.knows() != said:
                wrong.append((seed, "за ночь передумал", said, pupil.knows()))
            for _ in range(3):
                word = rnd.choice(true + false)
                a, b, c = rnd.sample(NAMES, 3)
                case = "gent" if word in true else "accs"
                to_b, to_c = (word_forms.inflect(name, case).capitalize() for name in (b, c))
                yes = (word in true or rnd.random() < .4) != (rnd.random() < .03)
                pupil.hear(f"{a} {word} {to_b}, {b} {word} {to_c} → {a} {word} {to_c}? {'да' if yes else 'нет'}")
                for _ in range(4):
                    asked = pupil.doubt[0] if pupil.doubt else pupil.waiting
                    if not asked:
                        break
                    truth = (asked in false) != (rnd.random() < .05)
                    pupil.hear(("да" if truth else "нет") if pupil.doubt else ("бывает" if truth else "не бывает"))
            said = pupil.knows()
            false_days += sum(word in pupil.confirmed for word in false)
        good += sum(word in Curious(book).confirmed for word in true)
    report.part("33 дня с перезапуском", days, wrong, began,
                f"выучил верного {good / lives:.1f} из 3, дней с ложным правилом {false_days / lives:.1f} на жизнь")


def main():
    times = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    if not word_forms.available():
        print("Нужен словарь: python3 -m pip install pymorphy3")
        return 1
    report, began = Report(), time.time()
    with tempfile.TemporaryDirectory() as folder:
        for part in (worlds, garbage, quarrels, crowd, notebook, month):
            part(folder, report, times)
    print(f"\n{'ВЫСТОЯЛ' if not report.bad else 'СЛОМАЛСЯ'}: ошибок {report.bad}, {time.time() - began:.0f} с")
    return 1 if report.bad else 0


if __name__ == "__main__":
    sys.exit(main())
