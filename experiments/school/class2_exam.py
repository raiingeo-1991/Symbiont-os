"""Второй класс, экзамен: правила загадывает случай.

    python3 -m experiments.school.class2_find_the_rule exam

Учитель (программа) придумывает случайное правило, например «если В любит А и Б учит В, то А ждёт Б», и НЕ говорит
его. Показывает случайные истории с лишними фактами и ответами «да» и «нет», а на вопрос «бывает ли?» отвечает
честно. Потом Сим отвечает на вопросы о новых историях с новыми людьми. Ответы сверяются с загаданным правилом.
"""
from __future__ import annotations

import random
import sys
from collections import Counter

from core import word_forms
from experiments.school.class2_find_the_rule import (Builder, Example, Said, canonical, covers, index_of, matches, Rule)

WORDS = "любит учит видит слышит помнит зовет ищет хвалит ждет знает".split()
NAMES = "Аня Боря Витя Дима Катя Лена Марк Нина Олег Рита Соня Иван Ольга Вера Глеб Егор Игорь Павел Роман Антон".split()
LESSONS = 40        # столько примеров учитель готов показать


def of(name):
    return word_forms.inflect(name, "accs").capitalize()


def secret(rnd, size):
    """Случайное правило из size условий, где всё связано."""
    head, *others = rnd.sample(WORDS, 4)
    while True:
        people = rnd.randint(2, size + 1)
        body = [(rnd.choice([*others, *others, head]), *rnd.sample(range(people), 2)) for _ in range(size)]
        reached = {0}
        for _ in body:
            reached |= {v for _, a, b in body if {a, b} & reached for v in (a, b)}
        if len(set(body)) == size and {0, 1} <= reached == {v for _, a, b in body for v in (a, b)} \
                and (head, 0, 1) not in body:
            return Rule(head, True, canonical(body))


def true_in(rules, facts, who, whom):
    return any(covers(rule, Example(tuple(facts), who, rule.relation, whom, True, "")) for rule in rules)


def tale(rnd, rules, words, noise):
    """История: иногда в ней спрятано правило целиком, иногда не хватает кусочка, и всегда есть лишнее."""
    rule = rnd.choice(rules)
    people = rnd.sample(NAMES, 6)
    facts = [(people[a], rel, people[b]) for rel, a, b in rule.body]
    if rnd.random() < .4:
        facts.pop(rnd.randrange(len(facts)))
    facts += [(a, rnd.choice(words), b) for a, b in (rnd.sample(people, 2) for _ in range(rnd.randint(0, noise)))]
    facts = list(dict.fromkeys(facts))
    rnd.shuffle(facts)
    who, whom = people[:2] if rnd.random() < .75 else rnd.sample(people, 2)
    return [Said(a.lower(), rel, b.lower(), "") for a, rel, b in facts], who, whom


def write(facts):
    return [f"{f.who.capitalize()} {f.relation} {of(f.whom)}" for f in facts]


def teach(pupil, rnd, rules, words, alone=0):
    """alone — сколько примеров показать без помощи: на «бывает ли?» учитель всегда кивает «не бывает»."""
    head, shown = rules[0].relation, 0
    while shown < (alone or LESSONS):
        facts, who, whom = tale(rnd, rules, words, 3)
        if not facts or (who.lower(), head, whom.lower()) in {f[:3] for f in facts}:
            continue
        shown += 1
        yes = true_in(rules, facts, who.lower(), whom.lower())
        pupil.hear(f"{', '.join(write(facts))} → {who} {head} {of(whom)}? {'да' if yes else 'нет'}")
        for _ in range(12):
            if pupil.doubt:
                pupil.hear("да")            # пример верный, ошиблось правило
                continue
            if not pupil.asking:
                break
            if alone:
                pupil.hear("не бывает")
                continue
            rule, (example, part) = pupil.asking
            always = rule.yes and true_in(rules, part, example.who, example.whom)
            pupil.hear("не бывает" if always else "бывает")
        if not alone and all(any(covers(mine, _as_example(hidden)) for mine in pupil.rules) for hidden in rules):
            break
    return shown


def _as_example(rule):
    return Example(tuple(Said(str(a), rel, str(b), "") for rel, a, b in rule.body), "0", rule.relation, "1", True, "")


def quiz(pupil, rnd, rules, words, marks):
    head = rules[0].relation
    for _ in range(12):
        facts, who, whom = tale(rnd, rules, words, 4)
        if not facts or (who.lower(), head, whom.lower()) in {f[:3] for f in facts}:
            continue
        pupil.facts, pupil.denied, pupil.names = [], [], {}
        for line in write(facts):
            pupil.hear(line)
        # правило может опираться само на себя, поэтому правду считаем до конца, а не за один шаг
        index, grew = index_of(facts), True
        while grew:
            new = {(m[0], m[1]) for rule in rules for m in matches(rule.body, index)} - set(index[head])
            index[head].update(dict.fromkeys(new))
            grew = bool(new)
        truth = (who.lower(), whom.lower()) in index[head]
        said = pupil.hear(f"{who} {head} {of(whom)}?")
        marks["верно" if said.startswith("Да") == truth else "выдумал" if said.startswith("Да") else "не догадался"] += 1


def class1_shape(rule):
    return {rel for rel, _, _ in rule.body} == {rule.relation} and len(rule.body) <= 2 or len(rule.body) == 1


def group(name, count, make, alone=0):
    marks, found, shown, known, sample = Counter(), 0, 0, 0, None
    for seed in range(count):
        rnd = random.Random(f"{name}{seed}")
        rules, words = make(rnd)
        pupil = Builder()
        shown += teach(pupil, rnd, rules, words, alone)
        ok = all(any(mine.body == hidden.body for mine in pupil.rules) for hidden in rules)
        found += ok
        known += all(class1_shape(rule) for rule in rules)
        if ok and (sample is None or len(rules[0].body) > len(sample.body)):
            sample = rules[0]
        quiz(pupil, rnd, rules, words, marks)
    total = sum(marks.values())
    print(f"{name}: нашёл {found} из {count} (в первом классе такие формы были у {known}), "
          f"примеров на правило {shown / count:.0f}")
    print(f"    новые вопросы: верно {marks['верно']} из {total}, не догадался {marks['не догадался']}, "
          f"выдумал {marks['выдумал']}")
    if sample:
        print(f"    например: {Builder().say(sample)}", flush=True)
    return found, marks


def main():
    if not word_forms.available():
        print("Нужен словарь: python3 -m pip install pymorphy3")
        return 1
    print("Правила загадывает случай. Сим их не видит, видит только истории.\n")

    def one(size):
        def make(rnd):
            rule = secret(rnd, size)
            return [rule], list({rel for rel, _, _ in rule.body} | set(rnd.sample(WORDS, 2)) - {rule.relation})
        return make

    def two(rnd):
        first = secret(rnd, 2)
        while True:
            second = secret(rnd, 2)._replace(relation=first.relation)
            if second.body != first.body and all(rel != first.relation for rel, _, _ in second.body + first.body):
                return [first, second], list({rel for rule in (first, second) for rel, _, _ in rule.body})
            first = secret(rnd, 2)

    def four(rnd):
        return one(4)(rnd)

    print("С УЧИТЕЛЕМ, который честно отвечает «бывает» или «не бывает»\n")
    group("Одно условие", 40, one(1))
    group("Два условия", 80, one(2))
    group("Три условия", 80, one(3))
    group("Два разных правила сразу", 40, two)
    print("\nБЕЗ ПОМОЩИ: учитель на всё кивает, учиться можно только на примерах\n")
    for shown in (6, 12, 30):
        group(f"Два условия, {shown} примеров", 60, one(2), alone=shown)
    for shown in (6, 12, 30):
        group(f"Три условия, {shown} примеров", 60, one(3), alone=shown)
    print("\nЗА ГРАНИЦЕЙ: в правиле четыре условия, а Сим держит в голове три\n")
    group("Четыре условия", 40, four)
    return 0


if __name__ == "__main__":
    sys.exit(main())
