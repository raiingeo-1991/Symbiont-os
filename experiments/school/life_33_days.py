"""Школа Сима: 33 дня жизни. Сколько примеров нужно, чтобы поверить догадке?

    python3 -m experiments.school.life_33_days

Каждый день Сим слышит два примера о случайных словах. Половина слов правда складывается в цепочку
(«дороже»), половина нет («любит»). Но жизнь неровная:
    СОВПАЛО   не складывается, а в этот раз всё равно «да»: Аня любит и Витю тоже;
    ОПИСКА    владелец ошибся в ответе на пример;
    ОШИБСЯ    владелец ошибся, отвечая на «Я правильно понял?».
Числа ниже — наши допущения, а не измеренная жизнь. Меняй их и смотри, что будет.
"""
from __future__ import annotations

import random

from core import word_forms
from experiments.school import lesson_from_examples as lesson

DAYS, LIVES, EXAMPLES_A_DAY = 33, 300, 2
CHANCE, SLIP, OWNER_WRONG = 0.40, 0.03, 0.05
TRUE = ("дороже", "сильнее", "старше", "выше")
FALSE = ("любит", "знает", "видит", "помнит")
NAMES = "Аня Боря Витя Дима Катя Лена Марк Нина Олег Рита Соня Тома".split()


def live(enough, ask_back, seed):
    rnd, pupil = random.Random(seed), lesson.Pupil()
    lesson.ENOUGH, lesson.ASK_BACK = enough, ask_back
    asked = wrong_days = 0
    for _ in range(DAYS):
        for _ in range(EXAMPLES_A_DAY):
            word = rnd.choice(TRUE + FALSE)
            a, b, c = rnd.sample(NAMES, 3)
            yes = word in TRUE or rnd.random() < CHANCE
            if rnd.random() < SLIP:
                yes = not yes
            case = "gent" if word in TRUE else "accs"
            to_b, to_c = (word_forms.inflect(name, case).capitalize() for name in (b, c))
            pupil.example(f"{a} {word} {to_b}, {b} {word} {to_c} → {a} {word} {to_c}? {'да' if yes else 'нет'}")
            while pupil.waiting or pupil.doubt:
                asked += 1
                if pupil.doubt:                     # «тот пример точно верный?»
                    right = pupil.doubt[0] in FALSE
                else:                               # «я правильно понял?»
                    right = pupil.waiting in TRUE
                pupil.reply(right if rnd.random() >= OWNER_WRONG else not right)
        wrong_days += sum(word in pupil.chains for word in FALSE)
    return (sum(word in pupil.chains for word in TRUE), sum(word in pupil.chains for word in FALSE), wrong_days, asked)


def main():
    print(f"{DAYS} дня, {LIVES} жизней на каждый вариант\n")
    print("примеров | выучил верно (из 4) | верит ложному в конце | дней с ложным правилом | вопросов владельцу")
    for ask_back in (False, True):
        print("с переспросом:" if ask_back else "одна ошибка снимает правило навсегда:")
        for enough in (1, 2, 3, 4, 5):
            lives = [live(enough, ask_back, seed) for seed in range(LIVES)]
            good, bad, days, asked = (sum(column) / LIVES for column in zip(*lives))
            print(f"{enough:8} | {good:19.2f} | {bad:21.2f} | {days:22.2f} | {asked:18.1f}")


if __name__ == "__main__":
    main()
