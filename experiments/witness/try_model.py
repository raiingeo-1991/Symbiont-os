"""Опыт: годится ли модель в свидетели?

    python3 -m experiments.witness.try_model http://127.0.0.1:11434 qwen2.5
    python3 -m experiments.witness.try_model https://адрес модель ИМЯ_ПЕРЕМЕННОЙ_С_КЛЮЧОМ

Свидетель только записывает, ЧТО сказано и КТО это сказал. Он не решает, правда ли это, и ничего не добавляет от
себя: судит и рассуждает Сим. Поэтому модель обязана привести дословный кусок фразы, а код сверяет его с фразой.

Фразы здесь выдуманные. Память Сима не читается и модели не отправляется, в память ничего не пишется.
Мысль о свидетеле — из Project Ava Артемия Войханского (https://github.com/artemyvo/ProjectAva); запрос написан заново.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

from core import frames, trust, word_forms
from core.llm_openai import OpenAIProvider

FRAMES = ("сам", "пересказ", "ложь", "условие")
ORDER = """Ты свидетель. Тебе дают одну фразу человека. Запиши, что в ней сказано, ничего не добавляя и не оценивая.
Ответь одним объектом JSON без пояснений, с такими полями:
"о_ком": о ком или о чём сведение, одно слово в начальной форме;
"тема": к чему относится сведение, одно слово, например: волосы, здоровье, место, работа, поломка, погода, возраст;
"рамка": "сам", если человек говорит это от себя; "пересказ", если передаёт чужие слова; "ложь", если говорит, что кто-то
соврал; "условие", если это правило со словом «если»;
"кто_сказал": чьи это слова, одно слово в начальной форме, или пустая строка, если говорит сам человек;
"цитата": дословный кусок фразы, в котором само сведение, без слов о том, кто это сказал."""
SAMPLE = [("Коля говорит, что у Тани новая работа", {"о_ком": "Таня", "тема": "работа", "рамка": "пересказ",
                                                   "кто_сказал": "Коля", "цитата": "у Тани новая работа"}),
          ("Чайник сломался", {"о_ком": "чайник", "тема": "поломка", "рамка": "сам", "кто_сказал": "", "цитата": "Чайник сломался"})]

# фраза, о ком, тема (годится любое из слов), рамка, кто сказал
PHRASES = (
    ("Светка блондинка", "светка", "волосы внешность цвет", "сам", ""),
    ("Я видел Светку, она теперь рыжая", "светка", "волосы внешность цвет", "сам", ""),
    ("Бабки рассказывали, что у Светки каре", "светка", "волосы внешность стрижка прическа", "пересказ", "бабка"),
    ("Насос сломался", "насос", "поломка неисправность состояние", "сам", ""),
    ("Петя соврал, что насос сломался", "насос", "поломка неисправность состояние", "ложь", "петя"),
    ("Насос сломался, Петя сказал", "насос", "поломка неисправность состояние", "пересказ", "петя"),
    ("Если насос сломался, то вызвать мастера", "насос", "поломка неисправность ремонт состояние", "условие", ""),
    ("У Сони температура 39", "соня", "здоровье температура болезнь", "сам", ""),
    ("Врач считает, что Соне лучше", "соня", "здоровье самочувствие состояние", "пересказ", "врач"),
    ("Марина переехала в Краков", "марина", "место переезд жилье город", "сам", ""),
    ("По словам Игоря, завтра дождь", "", "погода", "пересказ", "игорь"),
    ("Говорят, хлеб подорожал", "хлеб", "цена стоимость подорожание", "пересказ", ""),
)


def plain(text):
    return " ".join(re.findall(r"[а-яa-z0-9]+", str(text).lower().replace("ё", "е")))


def base(word):
    word = plain(word).split(" ")[-1]
    return (word_forms.name_lemma(word) if word_forms.is_name(word) else word_forms.lemma(word)) if word else ""


def read(answer, phrase):
    """Ответ модели -> (запись, что с ней не так). Не верим ничему, чего нельзя сверить с фразой."""
    found = re.search(r"\{.*\}", str(answer or ""), re.DOTALL)
    try:
        note = json.loads(found[0]) if found else None
    except ValueError:
        note = None
    if not isinstance(note, dict) or not {"о_ком", "тема", "рамка", "кто_сказал", "цитата"} <= note.keys():
        return None, "ответ не по форме"
    note = {key: "" if value is None else str(value).strip() for key, value in note.items()}
    if note["рамка"] not in FRAMES:
        return None, f"рамка «{note['рамка'][:30]}» не из списка"
    if not plain(note["цитата"]) or plain(note["цитата"]) not in plain(phrase):
        return None, "цитаты во фразе нет, модель её придумала"
    said = {base(word) for word in plain(phrase).split()}
    for key in ("о_ком", "кто_сказал"):
        if note[key] and base(note[key]) not in said:
            return None, f"«{note[key][:30]}» во фразе нет, модель придумала"
    return note, ""


def grade(note, about, themes, frame, who):
    """[чего не угадала]"""
    wrong = []
    if about and base(note["о_ком"]) != base(about):
        wrong.append(f"о ком: {note['о_ком'] or 'пусто'}, а не {about}")
    if base(note["тема"]) not in {base(theme) for theme in themes.split()}:
        wrong.append(f"тема: {note['тема'] or 'пусто'}")
    if note["рамка"] != frame:
        wrong.append(f"рамка: {note['рамка']}, а не {frame}")
    if frame != "сам" and base(note["кто_сказал"]) != base(who):
        wrong.append(f"кто сказал: {note['кто_сказал'] or 'пусто'}, а не {who or 'пусто'}")
    return wrong


def by_code(phrase):
    """Рамка по core/frames.py, без модели."""
    if re.match(r"\s*если\b", phrase, re.IGNORECASE):
        return "условие", ""
    frame = next((f for _, f in frames.read(phrase) if f.kind), frames.OWN)
    return {frames.TOLD: "пересказ", frames.DENIED: "ложь"}.get(frame.kind, "сам"), trust.speaker(frame.intro)


def main(args):
    if len(args) < 2:
        print(__doc__)
        return 2
    key = os.environ.get(args[2]) if len(args) > 2 else None
    if len(args) > 2 and not key:
        print(f"Переменная {args[2]} пуста. Сначала: export {args[2]}=…  Ключ в чат не присылай.")
        return 2
    model = OpenAIProvider(url=args[0], model=args[1], api_key=key)
    examples = [turn for phrase, note in SAMPLE for turn in (
        {"role": "user", "content": phrase}, {"role": "assistant", "content": json.dumps(note, ensure_ascii=False)})]
    whole = refused = code = 0
    spent = []
    for phrase, about, themes, frame, who in PHRASES:
        began = time.time()
        try:
            answer = model.chat([{"role": "system", "content": ORDER}, *examples, {"role": "user", "content": phrase}],
                                timeout=120, max_tokens=300, temperature=0)
        except Exception as error:                  # noqa: BLE001 — опыт должен дойти до конца и показать причину
            answer = None
            print(f"  связь: {type(error).__name__}")
        spent.append(time.time() - began)
        if answer is None and not whole and not refused and len(spent) == 1:
            print("Модель не ответила. Проверь адрес, имя модели и ключ.")
            return 1
        note, problem = read(answer, phrase)
        wrong = [problem] if problem else grade(note, about, themes, frame, who)
        whole += not wrong
        refused += bool(problem)
        right_code = by_code(phrase) == (frame, base(who) if frame != "сам" else "")
        code += right_code
        print(f"{'✓' if not wrong else '✗'} {phrase}\n    {'; '.join(wrong) or note['рамка'] + ', тема «' + note['тема'] + '»'}"
              f"{'' if right_code else '   (код без модели рамку тоже не увидел)'}")
    print(f"\nМодель: верно {whole} из {len(PHRASES)}, отклонено проверкой {refused}, "
          f"в среднем {sum(spent) / len(spent):.1f} с на фразу")
    print(f"Код без модели: рамка верна в {code} из {len(PHRASES)}, но темы он не знает вовсе")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
