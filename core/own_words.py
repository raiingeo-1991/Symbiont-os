"""Переспросил, значит научил: какими словами владелец называет то, о чём рассказывал.

«Кто привезёт топливо для печки?» — Сим не понял. Через двадцать секунд: «у кого заказал дрова?» —
понял. Два вопроса подряд — это, скорее всего, один вопрос разными словами. Значит, «топливо» у
владельца — это дрова, и в следующий раз запись найдётся сразу.

    урок        вопрос, на который Сим не ответил, и сразу за ним — такой, на который ответил точно;
    сомнение    похоже, но не наверняка: Сим спрашивает «это про то же?» и верит только «да»;
    слово       «топливо» ведёт и к другим записям про дрова;
    обобщение   «горючее» по карте смысла близко к «топливу» — тоже к ним.

Уроки не хранятся отдельно, а выводятся из журнала разговора, где есть и слова, и время. Поэтому они
работают и для старой памяти, и после переезда, а сами записи не меняются (Закон, статья 5). На диск
пишется одно: какие уроки владелец отменил.

Найденное так — догадка и подаётся как догадка. Если урок оказался неверным, следующий переспрос его
поправит, а владелец может отменить его сам: команда «слова».
"""
from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from core import talk, word_forms
from core.local_reasoning import NEGATIONS, STOP, is_question, news
from core.memory_record import meant
from core.utils import atomic_write, parse_iso

SOON = timedelta(minutes=2)             # дольше молчал — это уже новый вопрос
ASKS_A_DAY = 3                          # чаще уточнять надоест
SURE = re.compile(r"^С твоих слов \([^)]*\): «(.+?)»[.;]", re.DOTALL)
UNSURE = ("Точного ответа не помню", "В памяти этого нет", "Одной фразой ты этого не говорил", "Думаю, ты об этом")
ASK = "Это про то же, что «{}»? Скажи «да», и я запомню."
ASKED = re.compile(r"Это про то же, что «(.+?)»\? Скажи «да»", re.DOTALL)

SOME, CLOSE = 0.12, 0.30                # близость двух вопросов по карте смысла: чуть и заметная
NEAR = 0.45                             # слова ближе этого — обобщение: «горючее» и «топливо»
LINK = 0.8                              # насколько верим слову на другой записи и обобщению
ENOUGH = 0.5                            # какая часть вопроса должна быть понята


@dataclass
class Lesson:
    own: str                            # как спросил своими словами
    plain: str                          # как спросил прямо
    memory_id: str
    text: str                           # запись, о которой шла речь
    confirmed: bool                     # владелец сказал «да»

    @property
    def key(self):
        return [_key(self.own), self.memory_id]


def _key(text):
    return " ".join(talk.words_of(text)).replace("ё", "е")


def _terms(text):
    """Слова, которыми что-то названо: без «на», «до», «не» и без «день» из «в какой день?»."""
    return [term for term in word_forms.content_terms(text)
            if len(term[0]) > 2 and term[0] not in STOP and term[0] not in NEGATIONS
            and term[1] not in talk.WHICH_TIME]


class OwnWords:
    """Уроки из журнала разговора. Живут в оперативной памяти, источник — MemoryVault."""

    def __init__(self, vault):
        self.vault = vault
        self.meaning = None                     # карта слов, если она включена
        self.path = Path(vault.path).parent / "own_words.json"
        self._lock = threading.RLock()
        self._near_cache = {}
        self._start_over()

    def start_over(self):
        """Перечитать уроки: владелец забыл запись, но слово, которому научил, остаётся."""
        with self._lock:
            self._start_over()

    def _start_over(self):
        self.lessons = []
        self._tags = defaultdict(dict)          # запись -> {слово владельца: вес}
        self._links = {}                        # слово владельца -> {слово записи: вес}
        self._words = {}                        # запись -> (слова, сама запись)
        self._row = 0
        self._question = None                   # вопрос владельца, ответа на который ещё не видели
        self._open = None                       # последний вопрос, на который Сим не ответил
        self._doubt = None                      # о чём Сим спросил сам
        self._reply = None                      # что сказать на «да» или «нет»
        self._asked = []                        # когда уточнял
        self._asked_about = set()               # и о чём: второй раз не спрашивает
        try:
            self._forgotten = json.loads(self.path.read_text(encoding="utf-8"))["forgotten"]
        except (OSError, ValueError, KeyError, TypeError):
            self._forgotten = []

    # -------------------------------------------------------------- уроки из журнала

    def _read(self):
        for row, role, text, at in self.vault.conversation_after(self._row):
            self._row = row
            if role == "human":
                self._heard(text, parse_iso(at))
            elif role != "symbiont":
                self._question = None       # показанный текст: ответ на него — не ответ на прежний вопрос
            elif self._question:
                self._answered(text)

    def _heard(self, text, at):
        doubt, self._doubt, self._reply = self._doubt, None, None
        if doubt and talk.YES.match(text):
            lesson = self._lesson(*doubt, confirmed=True)
            self._reply = (f"Запомнил: «{doubt[0]}» — это про «{lesson.text}»." if lesson
                           else "Понял, это одно и то же.")
        elif doubt and talk.NO.match(text):
            self._reply = "Понял, это о разном."
        self._question = (text, at)
        if self._open and at - self._open[1] > SOON:
            self._open = None

    def _answered(self, text):
        question, self._question = self._question, None
        sure, asked = SURE.match(text), ASKED.search(text)
        if sure and asked:
            self._doubt = (asked[1], question[0], sure[1])
            self._asked.append(question[1])
            self._asked_about.add((_key(asked[1]), _key(question[0])))
        elif sure and self._open and self._surely_same(self._open[0], question[0], sure[1]):
            self._lesson(self._open[0], question[0], sure[1])
        # «Приедет Марек, что приготовить?» — в этих словах новость, учить по ним, как он спрашивает, нельзя.
        unsure = text.startswith(UNSURE) and is_question(question[0]) and not news(question[0])
        self._open = question if unsure else None

    def _lesson(self, own, plain, answer, confirmed=False):
        record = self.vault.find_text(answer)
        told = record.text if record is not None else answer
        known = [word for word, *_ in word_forms.content_terms(f"{plain} {told}")]
        words = [(lemma, weight) for word, lemma, weight in _terms(own)
                 if not any(word_forms.likeness(other, word) for other in known)]
        if record is not None:
            lesson = Lesson(own.rstrip(" ?!."), plain, record.memory_id, record.text, confirmed)
        elif self.vault.forgotten_ids() and not any(key[0] == _key(own) for key in self._forgotten):
            # Запись владелец забыл, и цитировать её нельзя, а «топливо» по-прежнему значит дрова.
            lesson = Lesson(own.rstrip(" ?!."), plain, "", plain.rstrip(" ?!."), confirmed)
        else:
            return None
        if not words or lesson.key in self._forgotten:
            return None
        self.lessons = [old for old in self.lessons if old.key != lesson.key] + [lesson]
        if record is not None:
            for other, tags in self._tags.items():
                if other != record.memory_id:   # прежний урок об этих словах, выходит, был не о том
                    for lemma, _ in words:
                        if lemma in tags:
                            tags[lemma] /= 2
            self._tags[record.memory_id].update({lemma: 1.0 for lemma, _ in words})
        # Предмет прямого вопроса, который есть и в записи: «дрова». К нему ведёт ближайшее из
        # своих слов — «топливо», а не «печка». Вторая такая пара — только если слова и правда близки.
        said = [word for word, *_ in word_forms.content_terms(told)]
        targets = [lemma for word, lemma, weight in _terms(plain)
                   if weight >= 1.0 and any(word_forms.likeness(word, other) for other in said)]
        things = [lemma for lemma, weight in words if weight >= 1.0]
        pairs = sorted(((self._near(mine, target), -i, -j, mine, target) for i, mine in enumerate(things)
                        for j, target in enumerate(targets)), reverse=True)
        taken = set()
        for near, _, _, mine, target in pairs:
            if not taken or (near >= NEAR and not taken & {mine, target}):
                taken |= {mine, target}
                before = {old: value / 2 for old, value in self._links.get(mine, {}).items() if value > 0.2}
                self._links[mine] = {**before, target: LINK}
        return lesson

    # -------------------------------------------------------------- тот же это вопрос или другой

    def _surely_same(self, own, plain, answer):
        """Можно не спрашивать: ждут одного и того же, по смыслу вопросы близки, и слово не занято.

        «До какого числа страховка?» и «когда менял масло?» близки, но про страховку владелец
        рассказывал отдельно: это не другое название масла.
        """
        return (talk.wanted(own)[0] == talk.wanted(plain)[0] and self._close(own, plain, answer) >= CLOSE
                and not self._told_about(own, f"{plain} {answer}"))

    def _told_about(self, own, known):
        """Есть ли у владельца рассказ о предмете из этого вопроса."""
        said = [word for word, *_ in word_forms.content_terms(known)]
        things = [word for word, _, weight in _terms(own)
                  if weight >= 1.0 and not any(word_forms.likeness(other, word) for other in said)]
        return any(word_forms.likeness(word, other) == 1.0
                   for record in (self.vault.owner_later(things, "", limit=20) if things else ())
                   if news(record.text)
                   for word in things for other, *_ in word_forms.content_terms(meant(record)))

    def _maybe_same(self, own, plain, answer):
        return talk.wanted(own)[0] == talk.wanted(plain)[0] or self._close(own, plain, answer) >= SOME

    def _close(self, own, plain, answer):
        return self.meaning.closeness(own, f"{plain} {answer}") if self.meaning is not None else 0.0

    def ask_back(self, answer):
        """Вопрос владельцу в конце точного ответа; пусто, если спрашивать не о чем."""
        with self._lock:
            self._read()
            sure = SURE.match(answer)
            if not sure or not self._open or not self._question or not is_question(self._question[0]):
                return ""
            (own, asked_at), (plain, at) = self._open, self._question
            recent = [moment for moment in self._asked if at - moment < timedelta(days=1)]
            if (at - asked_at > SOON or len(recent) >= ASKS_A_DAY
                    or (_key(own), _key(plain)) in self._asked_about
                    or self._surely_same(own, plain, sure[1]) or not self._maybe_same(own, plain, sure[1])):
                return ""
            return "\n" + ASK.format(own.rstrip(" ?!."))

    def reply(self):
        """Что ответить, если последняя реплика владельца — «да» или «нет» на вопрос Сима."""
        with self._lock:
            self._read()
            return self._reply

    def learned(self):
        """Чему владелец научил: {«топливо»: {«дрова»}}. Только уверенные уроки."""
        with self._lock:
            self._read()
            return {own: {target for target, sure in links.items() if sure >= ENOUGH} for own, links in self._links.items()}

    # -------------------------------------------------------------- поиск

    def find(self, question, limit=3):
        """[(какая часть вопроса понята, запись)] — только то, чему научил владелец."""
        with self._lock:
            self._read()
            asked = _terms(question)
            hidden = self.vault.excluded_memory_ids()
            if not (self._tags or self._links) or not asked or "*" in hidden:
                return []
            # Сначала слова, которым учил, и только если их нет — похожие на них.
            for general in (False, True):
                links = {lemma: self._leads_to(lemma, weight, general) for _, lemma, weight in asked}
                scores = {memory_id: self._understood(asked, memory_id, tags, links, general)
                          for memory_id, tags in self._tags.items()}
                for record in self._also(links):
                    if record.memory_id not in scores:
                        scores[record.memory_id] = self._understood(asked, record.memory_id, {}, links, general)
                found = [(score, self._record(memory_id)[1]) for memory_id, score in scores.items()
                         if score >= ENOUGH and memory_id not in hidden]
                found = sorted((item for item in found if item[1] is not None),
                               key=lambda item: (item[0], str(item[1].created_at)), reverse=True)
                if found:
                    return found[:limit]
            return []

    def _record(self, memory_id):
        if memory_id not in self._words:
            record = self.vault.get_by_id(memory_id)
            words = [word for word, *_ in word_forms.content_terms(meant(record))] if record else []
            self._words[memory_id] = (words, record)
        return self._words[memory_id]

    def _understood(self, asked, memory_id, tags, links, general):
        """Какая часть вопроса есть в записи, буквально или «своим» словом; 0, если урок тут ни при чём."""
        words = self._record(memory_id)[0]
        total, taught = 0.0, False
        for word, lemma, weight in asked:
            literal = max((word_forms.likeness(word, other) or 0.0 for other in words), default=0.0)
            own = tags.get(lemma, 0.0)
            if general and not own and not literal and weight >= 1.0:
                near = max((self._near(lemma, tag) * value for tag, value in tags.items()), default=0.0)
                own = LINK * near if near >= NEAR else 0.0
            own = max([own] + [value for target, value in links[lemma].items()
                               if any(word_forms.likeness(target, other) for other in words)])
            taught = taught or own > literal
            total += weight * max(literal, own)
        return total / sum(weight for *_, weight in asked) if taught else 0.0

    def _leads_to(self, lemma, weight, general):
        """{слово записи: вес}, к которым ведёт слово вопроса."""
        found = dict(self._links.get(lemma, {}))
        if general and not found and weight >= 1.0:
            for own, targets in self._links.items():
                near = self._near(lemma, own)
                if near >= NEAR:
                    for target, value in targets.items():
                        found[target] = max(found.get(target, 0.0), LINK * near * value)
        return {target: value for target, value in found.items() if value > 0.2}

    def _also(self, links):
        """Другие записи о том же предмете: «где лежит топливо?» — «Дрова сложил за баней»."""
        targets = sorted({target for found in links.values() for target in found})
        records = self.vault.owner_later(targets, "", limit=40) if targets else []
        return [record for record in records if news(record.text)]

    def _near(self, first, second):
        if self.meaning is None:
            return 0.0
        pair = (first, second)
        if pair not in self._near_cache:
            self._near_cache[pair] = self.meaning.words_near(first, second)
        return self._near_cache[pair]

    # -------------------------------------------------------------- владелец смотрит и отменяет

    def taught(self):
        """Уроки по порядку: [Lesson]."""
        with self._lock:
            self._read()
            return list(self.lessons)

    def forget(self, number):
        """Отменить урок по номеру из taught(), с единицы. Возвращает его или None."""
        with self._lock:
            self._read()
            if not 1 <= number <= len(self.lessons):
                return None
            lesson = self.lessons[number - 1]
            atomic_write(self.path, json.dumps({"forgotten": self._forgotten + [lesson.key]}, ensure_ascii=False))
            self._start_over()
            return lesson
