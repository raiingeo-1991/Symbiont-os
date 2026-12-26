"""О чём сказано: «рыжая» — о волосах, «протекает» — о поломке.

В «Светка блондинка» нет слова «волосы», поэтому на «какие волосы у Светки?» память отвечает наугад. Тему словами не
перечислить, и её определяет модель: один короткий вопрос, ответ — одно слово из списка.

Что модели здесь не доверено:
  — она не решает, кто это сказал и правда ли это: рамку читает core/frames.py;
  — её слово не из списка не принимается;
  — тема не пишется ни в память, ни на диск: это мнение модели, а не сведение владельца. Забытая запись не
    оставляет следа, а ошибка модели не переживает перезапуска;
  — записи владельца для этого никуда не отправляются: годится только модель на этом же устройстве.

По умолчанию выключено. Отдельные фразы Qwen2.5 1.5B на телефоне разобрала хорошо (17 из 20, try_topic.py), но в
хаосе (26.12.2026, chaos.py, № 603540, 50 вопросов) вышло 21 верно и 8 обманов, а без темы — 12 и 5. Условились
заранее: больше пяти обманов — выключить. С моделью посильнее опыт стоит повторить: SYMBIONT_TOPICS=1.
"""
from __future__ import annotations

import os
import re

from core import frames, word_forms

OTHER = "другое"
# Тема -> слова, по которым её узнают карта слов и вопрос владельца.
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
ORDER = "К чему относится фраза? Ответь одним словом из списка: " + ", ".join([*TOPICS, OTHER]) + "."
SAMPLE = (("Женя постриглась", "волосы"), ("Утром туман", "погода"), ("Яна живёт в Праге", "место"),
          ("Юра рисует акварелью", OTHER), ("Толя простудился", "здоровье"), ("Замок заклинило", "поломка"),
          ("Обед вышел дорогой", "цена"), ("Ире сорок лет", "возраст"), ("Маша стала поваром", "работа"),
          ("Аня развелась", "семья"))
LONGEST = 160       # длиннее — рассказ: в нём не одна тема, и на таком модель не проверяли
NEW_PER_QUESTION = 6    # столько новых записей показывают модели за один вопрос: владелец ждёт
KEPT = 2000

# Начальная форма слова вопроса -> тема. Вопрос читает код: ошибись здесь модель, ответ был бы вообще о другом.
_ASKED = {word: topic for topic, words in {
    "волосы": "волос волосы прическа стрижка", "здоровье": "здоровье самочувствие болеть болезнь здоровый",
    "работа": "работа работать должность профессия", "место": "жить проживать адрес",
    "поломка": "поломка сломаться неисправность неисправный", "цена": "цена стоить стоимость",
    "возраст": "возраст", "семья": "муж жена замужем женатый семья"}.items() for word in words.split()}
_BESIDE = {"цвет", "человек", "дело"}      # «какого цвета волосы»: слова самого вопроса
_WORD = re.compile(r"[а-яё]+(?:-[а-яё]+)*", re.IGNORECASE)
_BEFORE = re.compile(r"\b(?:раньше|прежде|когда-то|в\s+(?:детстве|молодости|юности|школе|прошлом)|был[аои]?)\b", re.IGNORECASE)
_NOT_YET = re.compile(r"\b(?:хо(?:чет|тела?|тят|чу)|мечта\w+|собира\w+|планиру\w+|дума\w+|если|бы|будто|может|наверное|"
                      r"кажется|вдруг|пусть)\b", re.IGNORECASE)


def enabled():
    """Включил ли владелец опыт с темами."""
    return os.environ.get("SYMBIONT_TOPICS", "").strip().lower() in {"1", "true", "yes", "on"}


def _words(text):
    return [word.replace("ё", "е") for word in _WORD.findall(str(text).lower())]


def asked(request):
    """(тема, [о ком спросили]) или None. Только ясный вопрос: одна тема и названный предмет."""
    words = _words(request)
    if not word_forms.available() or len(words) > 10 or _BEFORE.search(str(request)) or _NOT_YET.search(str(request)):
        return None
    lemmas = [word_forms.lemma(word) for word in words]
    found = {_ASKED[lemma] for lemma in lemmas if lemma in _ASKED}
    about = [word for word, lemma in zip(words, lemmas) if lemma not in _ASKED and lemma not in _BESIDE
             and (word_forms.is_noun(word) or word_forms.is_name(word)) and word_forms.weight(word) >= 1.0]
    return (found.pop(), about) if len(found) == 1 and about else None


def said(text):
    """Само сведение без слов о том, кто его передал: модели незачем знать про бабок."""
    text = " ".join(str(text).split())
    if len(text) > LONGEST:
        return ""
    parts = frames.read(text)
    return frames.inside(*parts[0]) if len(parts) == 1 else text


def doubt(text, about, same):
    """Почему запись нельзя считать ответом о предмете: «другой», «не сбылось», «раньше» или ""."""
    text = said(text)
    if _NOT_YET.search(text):
        return "не сбылось"
    if any(word_forms.is_name(word) and word_forms.can_be(word, "nomn") and not any(same(one, word) for one in about)
           for word in _words(text)):
        return "другой"         # «Катя рыжая, а Светка смеялась». Но «Светка живёт с Петей» — о Светке
    return "раньше" if _BEFORE.search(text) else ""


def pick(answer):
    """Ответ модели -> тема из списка или None: вне списка не принимаем ничего."""
    low = str(answer or "").lower().replace("ё", "е")
    named = [topic for topic in (*TOPICS, OTHER) if topic in low]
    return named[0] if len(named) == 1 else None


def messages(phrase):
    talk = [{"role": "system", "content": ORDER}]
    for example, topic in SAMPLE:
        talk += [{"role": "user", "content": example}, {"role": "assistant", "content": topic}]
    return [*talk, {"role": "user", "content": phrase}]


class Topics:
    """Темы записей; живут, пока Сим запущен."""

    def __init__(self):
        self._known = {}        # текст -> тема

    def of(self, texts, model):
        """{текст: тема}. Модель молчит или упала — тем просто нет, и Сим отвечает как без неё."""
        left = NEW_PER_QUESTION
        for text in texts:
            phrase = said(text)
            if text in self._known or not phrase:
                continue
            if left <= 0:
                break
            left -= 1
            try:
                answer = model.chat(messages(phrase), timeout=30.0, max_tokens=8, temperature=0)
            except Exception:       # noqa: BLE001 — тема не стоит того, чтобы владелец остался без ответа
                answer = None
            if answer is None:
                break               # не ответила: ждать её ещё пять раз по полминуты незачем
            if len(self._known) >= KEPT:
                self._known.clear()
            self._known[text] = pick(answer)
        return {text: self._known[text] for text in texts if self._known.get(text)}

    def known(self, text):
        """Тема, которую уже определили, или None: модель здесь не зовут."""
        return self._known.get(text)

    def forget(self):
        self._known.clear()
