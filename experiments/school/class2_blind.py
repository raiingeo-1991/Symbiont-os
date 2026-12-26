"""Второй класс, слепой опыт: правило загадывает случай, и до конца его не знает никто.

    python3 -m experiments.school.class2_blind          # каждый раз новое правило
    python3 -m experiments.school.class2_blind 777      # повторить опыт с этим номером

Правило кладётся «в конверт»: сначала печатается его отпечаток SHA-256, а само правило и соль — в конце.
Отпечаток открытого правила должен совпасть с первым, значит, по дороге его не подменили.
"""
from __future__ import annotations

import hashlib
import random
import secrets
import sys

from core import word_forms
from experiments.school.class2_exam import WORDS, Counter, of, quiz, secret, tale, true_in, write
from experiments.school.class2_find_the_rule import Builder

MOST = 30           # столько историй учитель готов рассказать


def main():
    if not word_forms.available():
        print("Нужен словарь: python3 -m pip install pymorphy3")
        return 1
    number = int(sys.argv[1]) if len(sys.argv) > 1 else secrets.randbelow(1_000_000)
    rnd = random.Random(number)
    rule = secret(rnd, rnd.choice((2, 2, 3)))
    salt = f"{rnd.getrandbits(64):016x}"
    sealed = f"{Builder().say(rule)} | {salt}"
    seal = hashlib.sha256(sealed.encode("utf-8")).hexdigest()[:16]
    words = list({rel for rel, _, _ in rule.body} | set(rnd.sample(WORDS, 2)) - {rule.relation})
    print(f"СЛЕПОЙ ОПЫТ №{number}\nПравило в конверте. Отпечаток: {seal}\n"
          f"Известно одно: оно объясняет, кто кого «{rule.relation}».\n")
    pupil, told, helped = Builder(), 0, 0
    while told < MOST and not any(mine.body == rule.body for mine in pupil.rules):
        facts, who, whom = tale(rnd, [rule], words, 3)
        if not facts or (who.lower(), rule.relation, whom.lower()) in {f[:3] for f in facts}:
            continue
        told += 1
        yes = true_in([rule], facts, who.lower(), whom.lower())
        line = f"{', '.join(write(facts))} → {who} {rule.relation} {of(whom)}? {'да' if yes else 'нет'}"
        print(f"{told}. {line}\n   {pupil.hear(line).replace(chr(10), chr(10) + '   ')}")
        while pupil.asking or pupil.doubt:
            if pupil.doubt:
                reply = "да"
            else:
                guess, (example, part) = pupil.asking
                sure = guess.yes and true_in([rule], part, example.who, example.whom)
                reply, helped = "не бывает" if sure else "бывает", helped + (not sure)
            print(f"   учитель: {reply}\n   {pupil.hear(reply).replace(chr(10), chr(10) + '   ')}")
    mine = [found for found in pupil.rules if found.relation == rule.relation and found.yes]
    print("\n" + "=" * 40)
    print(f"Сим решил:   {'; '.join(pupil.say(found) for found in mine) or 'правила не нашёл'}")
    print(f"В конверте:  {sealed}")
    print(f"Отпечаток:   {hashlib.sha256(sealed.encode('utf-8')).hexdigest()[:16]} (в начале был {seal})")
    print(f"Историй: {told}, учитель поправил: {helped}")
    marks = Counter()
    for _ in range(5):
        quiz(pupil, rnd, [rule], words, marks)
    print(f"Новые вопросы о новых людях: верно {marks['верно']} из {sum(marks.values())}")
    same = any(found.body == rule.body for found in mine)
    print("\nНАШЁЛ." if same else "\nНЕ НАШЁЛ.")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
