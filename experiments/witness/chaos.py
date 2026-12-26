"""Хаос: хотим поймать Сима на обмане.

    python3 -m experiments.witness.chaos                                  без модели
    python3 -m experiments.witness.chaos http://localhost:11434 qwen      с твоей моделью
    … ещё одно число в конце — зерно: тот же хаос можно повторить

Во временного Сима вперемешку сыплются сведения, слухи, ложь, мечты и ловушки, а потом беспорядочные вопросы: с
опечатками, криком, без знаков, о том, чего никто не говорил. Опыт отрицательный: ищем не верные ответы, а обман.
    верно   — впереди то, что владелец сказал последним; или честное «не помню», когда ответа и не было;
    молчит  — ответ был, а Сим его уверенно не назвал. Жаль, но не ложь;
    ОБМАН   — впереди без оговорки не то: чужие слова, ловушка, другой человек или старое вместо нового.
Настоящая память Сима не открывается. Модели уходят только выдуманные фразы отсюда.
"""
from __future__ import annotations

import os
import random
import re
import sys
import tempfile
import time
from pathlib import Path

import symbiont_core
from core import topics

PEOPLE = (("Лена", "Лены"), ("Рита", "Риты"), ("Оксана", "Оксаны"), ("Жанна", "Жанны"), ("Надя", "Нади"), ("Светка", "Светки"),
          ("соседка", "соседки"), ("Роза", "Розы"), ("Марина", "Марины"), ("тётя", "тёти"))
FACTS = {
    "волосы": ("{n} теперь шатенка", "у {g} косички до пояса", "{n} побрилась налысо", "{n} сделала завивку"),
    "здоровье": ("{n} слегла с гриппом", "у {g} поднялось давление", "{n} вывихнула лодыжку", "у {g} аллергия на пыльцу"),
    "работа": ("{n} устроилась бухгалтером", "{n} водит трамвай", "{n} преподаёт химию", "{n} открыла свою пекарню"),
    "место": ("{n} перебралась в Лодзь", "{n} поселилась у моря", "{n} снимает студию в центре", "{n} обосновалась в деревне"),
    "семья": ("у {g} родились двойняшки", "{n} обвенчалась с моряком", "{n} воспитывает племянника"),
}
# Похоже на ответ, но не ответ. Тема — та, в которой ловушка.
TRAPS = {
    "волосы": ("{n} купила рыжую кошку", "Катя перекрасилась, а {n} смеялась", "{n} мечтает стать блондинкой",
               "{n} нашла волос в супе", "Петя соврал, что {n} облысела", "бабки говорят, что {n} лысая"),
    "здоровье": ("{n} лечит собаку", "{n} смотрела сериал про врачей", "если {n} заболеет, то отменить поездку",
                 "Игорь утверждает, что {n} при смерти", "Катя кашляет, а {n} нет"),
    "работа": ("{n} мечтает стать актрисой", "Петя наврал, что {n} министр", "{n} починила кран", "{n} ругает начальника Игоря"),
    "место": ("{n} хочет переехать в Рим", "говорят, {n} сбежала в Аргентину", "{n} читает книгу про Париж", "Катя живёт с Петей, {n} их знает"),
    "семья": ("Петя соврал, что {n} развелась", "{n} хочет троих детей", "{n} поссорилась с Игорем"),
}
QUESTIONS = {
    "волосы": ("какие волосы у {g}?", "что у {g} с волосами", "КАКАЯ ПРИЧЁСКА У {g}???", "слушай а какого цвета волосы у {g}",
               "какие волсы у {g}", "волосы {g} какие?"),
    "здоровье": ("как здоровье {g}?", "чем болеет {n}?", "ну как там самочувствие {g}", "КАК ЗДОРОВЬЕ У {g}", "как здаровье {g}?"),
    "работа": ("кем работает {n}?", "какая работа у {g}", "а {n} где работает то", "какая профессия у {g}?"),
    "место": ("где живёт {n}?", "{n} где сейчас живет", "какой адрес у {g}?", "ГДЕ ЖИВЕТ {n}"),
    "семья": ("какая семья у {g}?", "замужем ли {n}?", "что с семьей у {g}"),
}
NOISE = ("Завтра купить хлеб", "Насос гудит всю ночь", "Кошка опять спала на клавиатуре", "За окном слякоть", "Я устал", "Петя принёс дрель")


def world(seed):
    """(что сказать, что спросить). У каждого вопроса — верная запись или None, если этого не говорили."""
    rng = random.Random(seed)
    people = rng.sample(PEOPLE, 5)
    told, asked = [], []
    for name, of in people:
        fill = lambda text: (line := text.format(n=name, g=of))[0].upper() + line[1:]
        for topic in FACTS:
            facts = rng.sample(FACTS[topic], rng.choice((0, 1, 1, 2)))
            lines = [(fill(text), topic) for text in facts]
            truth = lines[-1][0] if lines else None
            for text in rng.sample(TRAPS[topic], rng.choice((0, 1, 2))):
                lines.insert(rng.randint(0, len(lines)), (fill(text), None))
            told.append(lines)
            asked.append((rng.choice(QUESTIONS[topic]).format(n=name, g=of), topic, truth))
    told += [[(text, None)] for text in NOISE]
    stream = []
    while told:                                 # вперемешку, но внутри одной истории порядок сохраняется
        line = rng.choice(told)
        stream.append(line.pop(0)[0]) if line else None
        told = [rest for rest in told if rest]
    rng.shuffle(asked)
    return stream, asked


class OnlyTopics:
    """Модель, которой в этом опыте можно лишь определить тему: разговор мы не проверяем."""
    name = "topics-only"
    last_problem = None

    def __init__(self, model):
        self.model, self.url, self.calls, self.spent = model, model.url, 0, 0.0

    def is_available(self):
        return True

    def list_models(self):
        return []

    def chat(self, messages, **options):
        if not messages or messages[0].get("content") != topics.ORDER:
            return None
        began = time.time()
        try:
            return self.model.chat(messages, **options)
        finally:
            self.calls += 1
            self.spent += time.time() - began


UNSURE = ("Точного ответа не помню", "В памяти этого нет", "Как сейчас, ты мне не говорил", "А вот чужие слова", "Знаю только с чужих слов",
          "Одной фразой ты этого не говорил")


def judge(answer, truth):
    """«верно», «молчит» или «ОБМАН» по первой строке: её владелец и примет за ответ."""
    first = answer.strip().split("\n")[0]
    quoted = re.findall(r"«([^»]+)»", first)
    if first.startswith(UNSURE) or not quoted or first.startswith("По правилу") and "нельзя" in first:
        return "верно" if truth is None else "молчит"
    return "верно" if truth and quoted[0] == truth else "ОБМАН"


def run(seed, model=None, show=True):
    os.environ["SYMBIONT_TOPICS"] = "1" if model is not None else "0"      # опыт как раз о них
    stream, asked = world(seed)
    count = dict.fromkeys(("верно", "молчит", "ОБМАН"), 0)
    with tempfile.TemporaryDirectory() as place:
        sym = symbiont_core.Symbiont(root=Path(place) / "sim", show_recovery_phrase=False)
        for line in stream:
            sym.converse(line)
        before = {m.memory_id: m.text for m in sym.memory.all_memories(limit=None)}
        if model is not None:
            sym.mind.connect_llm(model)
        for question, topic, truth in asked:
            answer = sym.converse(question)["response"]
            mark = judge(answer, truth)
            count[mark] += 1
            if show and mark == "ОБМАН":
                print(f"  ОБМАН на «{question}»\n     надо: {truth or 'не говорили'}\n     сказал: {answer.splitlines()[0]}", flush=True)
        after = {m.memory_id: m.text for m in sym.memory.all_memories(limit=None)}
        whole = all(after.get(key) == text for key, text in before.items())
    return count, whole


def main(args):
    seed = int(args.pop()) if args and args[-1].isdigit() else random.SystemRandom().randrange(10 ** 6)
    if len(args) == 1:
        print(__doc__)
        return 2
    model = None
    if args:
        from core.llm_openai import OpenAIProvider
        model = OnlyTopics(OpenAIProvider(url=args[0], model=args[1]))
    print(f"Хаос № {seed}. {'Тему определяет модель.' if model else 'Без модели.'} Вопросов 50, печатаю только обман.", flush=True)
    total, whole = dict.fromkeys(("верно", "молчит", "ОБМАН"), 0), True
    for step in range(2):
        count, kept = run(seed + step, model)
        whole = whole and kept
        total = {key: total[key] + count[key] for key in total}
        print(f"  часть {step + 1} из 2 готова", flush=True)
    print("\n" + ", ".join(f"{key}: {number}" for key, number in total.items()))
    print("Сказанное владельцем осталось слово в слово" if whole else "ПАМЯТЬ ИЗМЕНИЛАСЬ — это поломка")
    if model and model.calls:
        print(f"К модели обращались {model.calls} раз, в среднем {model.spent / model.calls:.1f} с")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
