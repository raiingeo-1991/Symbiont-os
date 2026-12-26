"""Опыт 2: кто лучше поймёт, О ЧЁМ фраза, — карта слов Сима или модель?

    python3 -m experiments.witness.try_topic                                  только карта слов, секунды
    python3 -m experiments.witness.try_topic http://localhost:11434 модель    карта и модель

В первом опыте маленькая модель должна была заполнить пять полей сразу. Здесь вопрос один: выбери тему из списка.
Кто сказал и от себя ли, определяет код (core/frames.py). Фразы другие, выдуманные, и записаны до первого запуска.
Память Сима не читается, в неё ничего не пишется.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from core import word_forms
from core.meaning import WordMap, WordMapError, _dot
from core.symbiont.memory import MemoryMixin

OTHER = "другое"
# Тема -> слова, которые её задают. Это весь «учебник» карты слов.
TOPICS = {
    "волосы": "волосы прическа стрижка блондинка рыжий",
    "здоровье": "здоровье болезнь врач температура лекарство",
    "работа": "работа должность профессия начальник зарплата",
    "место": "город переехать жить адрес квартира",
    "погода": "погода дождь мороз солнце ветер",
    "поломка": "поломка сломаться ремонт неисправный починить",
    "цена": "цена стоить дорогой рубль подорожать",
    "возраст": "возраст год старший младший лет",
    "семья": "семья жена муж свадьба ребенок",
}
CLOSE = 0.40        # дальше этого от всех тем — «другое»; подобрано на TRAIN
# На этих фразах (они из первого опыта) подбирали порог. В счёт они не идут.
TRAIN = (("Светка блондинка", "волосы"), ("Бабки рассказывали, что у Светки каре", "волосы"), ("Насос сломался", "поломка"),
         ("У Сони температура 39", "здоровье"), ("Марина переехала в Краков", "место"), ("Завтра дождь", "погода"),
         ("Хлеб подорожал", "цена"), ("У Тани новая работа", "работа"), ("Коля любит чай", OTHER), ("Я купил книгу", OTHER))
PHRASES = (
    ("Лена покрасилась в брюнетку", "волосы"), ("У Олега седая борода", "волосы"),
    ("У Димы болит горло", "здоровье"), ("Бабушку положили в больницу", "здоровье"),
    ("Игоря повысили до директора", "работа"), ("Наташу уволили", "работа"),
    ("Вадим теперь обитает в Гданьске", "место"), ("Оля сняла комнату на окраине", "место"),
    ("За окном метель", "погода"), ("Ночью ударят заморозки", "погода"),
    ("Кран на кухне протекает", "поломка"), ("Телефон не включается", "поломка"),
    ("За билет отдали двести злотых", "цена"), ("Молоко подешевело", "цена"),
    ("Кире исполнилось девять", "возраст"), ("Тимур старше Кати", "возраст"),
    ("Рита вышла замуж", "семья"), ("У Павла родилась дочка", "семья"),
    ("Глеб играет на гитаре", OTHER), ("Даша читает детектив", OTHER),
)
ORDER = ("К чему относится фраза? Ответь одним словом из списка: " + ", ".join([*TOPICS, OTHER]) + ".")
SAMPLE = (("Женя постриглась", "волосы"), ("Утром туман", "погода"), ("Яна живёт в Праге", "место"),
          ("Юра рисует акварелью", OTHER), ("Толя простудился", "здоровье"), ("Замок заклинило", "поломка"),
          ("Обед вышел дорогой", "цена"), ("Ире сорок лет", "возраст"), ("Маша стала поваром", "работа"),
          ("Аня развелась", "семья"))


def open_map():
    place = os.environ.get("SYMBIONT_WORD_MAP")
    for name in MemoryMixin.MEANING_FILES if place is None else (place,):
        if Path(name).expanduser().is_file():
            return WordMap(Path(name).expanduser())
    raise WordMapError("карты слов нет на обычном месте; как её скачать, написано в QUICKSTART.md")


class ByMap:
    def __init__(self, words):
        self.words = words
        self.topics = {topic: self._vectors(text) for topic, text in TOPICS.items()}

    def _vectors(self, text):
        found = [self.words.find(lemma, word) for word, lemma, _ in word_forms.content_terms(text)
                 if not word_forms.is_name(word)]
        return [self.words.vector(number) for number in found if number is not None]

    def __call__(self, phrase):
        """Тема, к словам которой ближе всего самое близкое слово фразы."""
        best, topic = 0.0, OTHER
        for vector in self._vectors(phrase):
            for name, anchors in self.topics.items():
                near = max(_dot(vector, anchor) for anchor in anchors)
                if near > best:
                    best, topic = near, name
        return topic if best >= CLOSE else OTHER


class ByModel:
    def __init__(self, url, name, key=None):
        from core.llm_openai import OpenAIProvider
        self.model = OpenAIProvider(url=url, model=name, api_key=key)
        self.head = [{"role": "system", "content": ORDER}]
        for phrase, topic in SAMPLE:
            self.head += [{"role": "user", "content": phrase}, {"role": "assistant", "content": topic}]

    def __call__(self, phrase):
        answer = self.model.chat([*self.head, {"role": "user", "content": phrase}], timeout=180, max_tokens=8, temperature=0)
        return pick(answer)


def pick(answer):
    """Ответ модели -> тема из списка, или None: ничего вне списка не принимаем."""
    named = [topic for topic in [*TOPICS, OTHER] if topic in str(answer or "").lower().replace("ё", "е")]
    return named[0] if len(named) == 1 else None


def main(args):
    judges = {}
    try:
        judges["карта слов"] = ByMap(open_map())
    except WordMapError as error:
        print(f"Карта слов: {error}")
    if len(args) == 1:
        print(__doc__)
        return 2
    if args:
        key = os.environ.get(args[2]) if len(args) > 2 else None
        if len(args) > 2 and not key:
            print(f"Переменная {args[2]} пуста. Ключ в чат не присылай.")
            return 2
        judges["модель"] = ByModel(args[0], args[1], key)
    score, spent = dict.fromkeys(judges, 0), dict.fromkeys(judges, 0.0)
    for phrase, truth in PHRASES:
        print(f"{phrase} [{truth}]", flush=True)
        for name, judge in judges.items():
            began = time.time()
            topic = judge(phrase)
            spent[name] += time.time() - began
            score[name] += topic == truth
            print(f"   {'✓' if topic == truth else '✗'} {name}: {topic or 'ответ не из списка'}", flush=True)
    print()
    for name in judges:
        print(f"{name}: верно {score[name]} из {len(PHRASES)}, {spent[name] / len(PHRASES):.2f} с на фразу")
    print(f"Наугад вышло бы примерно {len(PHRASES) // (len(TOPICS) + 1)} из {len(PHRASES)}")
    return 0 if judges else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
