"""Закономерности: что у владельца обычно бывает после чего.

«Выпил вечером кофе», а утром «почти не спал» — это две разные реплики, между ними ночь, и общих слов
нет. Связывает их только время. Поэтому каждая пара дел сравнивается с обычными днями: как часто второе
бывает после первого и как часто — в те же часы соседних дней, когда первого не было. Соседние дни и те
же часы важны: ремонт и экзамен шли в одни и те же недели, а сериал и книга всегда по вечерам, но одно
не из-за другого.

Закономерностью считается только то, что вряд ли вышло случайно, даже с поправкой на то, что пар
проверены тысячи. И это всё равно предположение: «после» не значит «из-за». Поэтому Сим показывает
числа, один раз спрашивает, напоминать ли, и слушается ответа.

Источник — журнал разговора; сами записи не меняются (Закон, статья 5). На диск рядом с памятью пишется
только итог: какие дела связаны, сколько раз, о чём Сим уже спросил и что решил владелец. Слов владельца
там нет, есть номера реплик.
"""
from __future__ import annotations

import bisect
import json
import math
import re
import threading
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from core import empathy, talk, word_forms
from core.change import Phrase
from core.local_reasoning import is_question, is_rule_statement
from core.utils import atomic_write, parse_iso

DAY = 24 * 3600
SAME_TALK = 10 * 60             # сказано подряд — это один рассказ, а не закономерность
SAME_EVENT = 3 * 3600           # два упоминания рядом — одно событие
WINDOWS = (6 * 3600, DAY)       # следом или за сутки
LEAST = 4                       # реже — судить рано
AWAKE = 16 * 3600               # ночью никто не пишет
OFTEN = 0.4                     # реже этого — не «часто»
NEIGHBOURS = 12                 # столько дней до и после сравниваются с днём события
CLOSER = 4                      # и чем день ближе, тем он важнее: через четыре дня — вдвое меньше
FALSE_SHARE = 0.05              # сколько находок может оказаться случайными: пять из ста
WEEKDAYS = ("понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям")
EMPTY = frozenset("""раз дело вещь время место сторона часть половина начало конец вид случай образ слово
    тысяча сотня пара ряд штука цена сумма размер номер группа сорт фирма марка цвет""".split())
BAD = frozenset(("unwell", "fatigue", "stress", "anger", "sadness"))
TROUBLE = frozenset("не нет еле плохо ужасно урывками пропал пропала пропало сломался сломалась сломалось".split())
ILL = " (плохо)"                # «плохо спал» и «спал отлично» — разные события

HISTORY = 400 * DAY             # дальше в прошлое не смотрим: привычки меняются
MOST = 8000                     # и столько последних рассказов
FRESH = 20 * 3600               # чаще пересчитывать незачем
QUESTION = "Напоминать, когда снова об этом скажешь? «Да» или «нет»."
ASKED = re.compile(r"Замечаю: (после .+)\. Может быть, совпадение\. " + re.escape(QUESTION), re.DOTALL)
REMINDED = re.compile(r"Помню: после этого .+ часто «.+»: \d+ раз", re.DOTALL)
WHY = re.compile(r"\b(?:почему|отчего|из-за чего|с чего)\b", re.IGNORECASE)


@dataclass
class Habit:
    cause: str
    effect: str
    times: int                  # сколько раз случилось первое
    followed: int               # сколько раз за ним пришло второе
    usual: float                # как часто второе бывает в те же часы обычных дней
    chance: float               # вероятность, что это случайность (с поправкой)
    hours: int = 24
    weekday: str = ""           # оба просто по одному дню недели
    examples: list = field(default_factory=list)        # [(первая реплика, вторая)] — последние первыми
    also: list = field(default_factory=list)            # как ещё названо второе: «не спал» и «ворочался»

    @property
    def key(self):
        return f"{self.cause} -> {self.effect}"

    @property
    def soon(self):
        return "вскоре" if self.hours <= 6 else "за сутки"


def concepts(text):
    """Дела и предметы фразы в начальной форме; о плохом — ещё и с пометкой. Без словаря — ничего."""
    if not word_forms.available():
        return set()
    phrase = Phrase(text)
    out = set()
    # «Кот спал» и «спал плохо» — о разном: у чужого дела остаётся имя.
    who = {phrase.part[i]: word_forms.lemma(phrase.words[i]) + ": " for i in reversed(phrase.nouns)
           if phrase.can_be(i, "nomn") and (word_forms.is_person(phrase.words[i]) or word_forms.is_name(phrase.words[i]))}
    for i, word in enumerate(phrase.words):
        base = word_forms.lemma(word)
        if len(base) < 3 or base in EMPTY:
            continue
        if i in phrase.nouns and phrase.pos[i] == "NOUN":
            out.add(base)
        elif i in phrase.verbs and phrase.pos[i] != "ADJS":
            out.add(who.get(phrase.part[i], "") + base)
    if TROUBLE & set(phrase.words) or any(f.kind in BAD for f in empathy.read_feelings(text)):
        out |= {base + ILL for base in out}
    return out


def find(said):
    """[Habit] из рассказов [(когда, текст)], самые надёжные первыми."""
    return Life([(at.timestamp() if isinstance(at, datetime) else at, text, concepts(text))
                 for at, text in said]).habits()


class Life:
    """Рассказанное, разложенное по делам: что когда было и что после чего бывает."""

    def __init__(self, said):
        """said — [(когда, номер реплики, её понятия)]."""
        said = sorted(said, key=lambda item: item[0])
        self.begin, self.end = (said[0][0], said[-1][0]) if said else (0.0, 0.0)
        self.days = max(1.0, (self.end - self.begin) / DAY)
        mentions = defaultdict(list)
        for at, number, names in said:
            for name in names:
                mentions[name].append((at, number))
        self.leader, together = _one_root(mentions)
        # Упоминания рядом — одно событие; слишком редкое и каждодневное не в счёт.
        self.events = {}
        for name, found in together.items():
            merged = []
            for at, number in found:
                if not merged or at - merged[-1][0] > SAME_EVENT:
                    merged.append((at, number))
            if LEAST <= len(merged) <= self.days * 0.4:
                self.events[name] = merged
        # Плохое: о нём говорят, только когда плохо («мигрень», «спина болит»). Второй раз его не считаем.
        self.bad = {name for name in self.events if name.endswith(ILL)}
        for name in list(self.bad):
            plain = self.leader.get(name.removesuffix(ILL), "")
            if plain in self.events and len(self.events[name]) >= 0.6 * len(self.events[plain]):
                self.bad.add(plain)
                if len(self.events[name]) >= 0.9 * len(self.events[plain]):
                    self.bad.discard(name)
                    del self.events[name]
        self.times = {name: [at for at, _ in found] for name, found in self.events.items()}

    def _next(self, at, name, window):
        """Номер первого упоминания вскоре после этой минуты, но не в том же разговоре."""
        times = self.times[name]
        place = bisect.bisect_right(times, at + SAME_TALK)
        return place if place < len(times) and times[place] <= at + window else None

    def _usually(self, cause, effect, window):
        """Как часто второе бывает в те же часы соседних дней, если первого не было."""
        first, second = self.times[cause], self.times[effect]
        # Частота в ту пору, когда об этом вообще говорили: «зуб» болел три недели, а не весь год.
        span = max(7.0, (second[-1] - second[0]) / DAY)
        whole = 1 - math.exp(-len(second) / span * min(1.0, window / AWAKE))
        shares = []
        for at in first:
            seen = hits = 0.0
            for day in range(-NEIGHBOURS, NEIGHBOURS + 1):
                other = at + day * DAY
                if day == 0 or other < self.begin or other + window > self.end + DAY:
                    continue
                near = bisect.bisect_left(first, other - DAY)
                if near < len(first) and first[near] <= other + window:
                    continue            # в тот день первое тоже было
                share = 0.5 ** (abs(day) / CLOSER)
                seen += share
                hits += share * (self._next(other, effect, window) is not None)
            shares.append((hits + whole) / (seen + 1))
        return min(0.95, max(whole, sum(shares) / len(shares)))

    def habits(self):
        """[Habit], самые надёжные первыми."""
        line = sorted((at, name) for name, times in self.times.items() for at in times)
        moments = [at for at, _ in line]
        found = []
        for cause, happened in self.times.items():
            after = {window: defaultdict(list) for window in WINDOWS}
            for number, at in enumerate(happened):
                seen = set()
                for place in range(bisect.bisect_right(moments, at + SAME_TALK), len(moments)):
                    gap, name = moments[place] - at, line[place][1]
                    if gap > WINDOWS[-1]:
                        break
                    if name in seen or name.removesuffix(ILL) == cause.removesuffix(ILL):
                        continue
                    seen.add(name)
                    for window in WINDOWS:
                        if gap <= window:
                            after[window][name].append((number, moments[place]))
            best = {}
            for window, effects in after.items():
                for effect, hits in effects.items():
                    habit = self._judge(cause, effect, window, hits)
                    if habit and (effect not in best or habit.chance < best[effect].chance):
                        best[effect] = habit
            found += best.values()
        # «Выпил кофе» всегда вместе: числа равны, но дело в кофе, а не в «выпил».
        found = sorted(self._sure(found, bad=True) + self._sure(found, bad=False), key=lambda habit: (
            habit.chance, not _is_thing(habit.cause), not _is_thing(habit.effect), habit.key))
        kept = []
        for habit in found:
            if not any(self.same(habit, other) or self.same(habit, other, turned=True) for other in kept):
                habit.weekday = _same_weekday(self.times[habit.cause], self.times[habit.effect])
                habit.also = [name for name in self.times if name != habit.effect
                              and self._shared(name, habit.effect) >= 0.8]
                kept.append(habit)
        return kept

    def _sure(self, found, bad):
        """Проверены тысячи пар, и часть совпала бы и так. Порог такой, чтобы среди названных
        закономерностей случайных было не больше пяти из ста (Бенджамини — Хохберг). То, от чего
        плохо, важнее, и таких пар меньше, поэтому они считаются отдельно."""
        found = sorted((habit for habit in found if (habit.effect in self.bad) == bad), key=lambda habit: habit.chance)
        tested = len(self.bad if bad else self.times.keys() - self.bad) * (len(self.times) - 1)
        keep = max((place for place, habit in enumerate(found, 1) if habit.chance <= FALSE_SHARE * place / tested),
                   default=0)
        return found[:keep]

    def _judge(self, cause, effect, window, hits):
        """Habit, если второе и правда приходит следом чаще обычного."""
        k, n = len(hits), len(self.times[cause])
        if k < LEAST or k < OFTEN * n:
            return None
        usual = self._usually(cause, effect, window)
        if k / n < 2 * usual:
            return None
        # Вероятность получить столько совпадений или больше, если связи нет.
        chance = sum(math.comb(n, i) * usual ** i * (1 - usual) ** (n - i) for i in range(k, n + 1))
        pairs = [[self.events[cause][number][1],
                  self.events[effect][bisect.bisect_left(self.times[effect], at)][1]] for number, at in hits]
        return Habit(cause, effect, n, k, round(usual, 3), min(1.0, len(WINDOWS) * chance), window // 3600,
                     examples=pairs[:-4:-1])

    def same(self, habit, other, turned=False):
        """«Огород — спина» и «копать — болеть» — об одном: это те же самые дни."""
        cause, effect = (other.effect, other.cause) if turned else (other.cause, other.effect)
        return self._alike(habit.cause, cause) and self._alike(habit.effect, effect)

    def _alike(self, first, second):
        first, second = self.leader.get(first, first), self.leader.get(second, second)
        return first.removesuffix(ILL) == second.removesuffix(ILL) or self._shared(first, second) >= 0.4

    def _shared(self, first, second):
        """Какая доля упоминаний у них общая."""
        a, b = set(self.times.get(first, ())), set(self.times.get(second, ()))
        return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _one_root(mentions):
    """«Завелась» и «заводил», «ругались» и «поругались» — одно и то же дело: складываем."""
    groups = []
    for name in sorted(mentions, key=lambda name: (-len(mentions[name]), name)):
        home = next((group for group in groups if _same_deed(group[0], name)), None)
        if home is None:
            groups.append([name])
        else:
            home.append(name)
    return ({name: group[0] for group in groups for name in group},
            {group[0]: sorted({item for name in group for item in mentions[name]}) for group in groups})


def _same_deed(first, second):
    if first == second:
        return True
    if first.endswith(ILL) != second.endswith(ILL):
        return False
    (who, _, word), (other, _, same) = (name.removesuffix(ILL).rpartition(": ") for name in (first, second))
    return who == other and (word[:3] == same[:3] and bool(word_forms.likeness(word, same))
                             or (word[:3] == same[:3] or word[-5:] == same[-5:]) and word_forms.same_action(word, same))


def _is_thing(name):
    return word_forms.is_noun(name.removesuffix(ILL).rpartition(": ")[2])


def _same_weekday(first, second):
    names = []
    for times in (first, second):
        day, count = Counter(datetime.fromtimestamp(at).weekday() for at in times).most_common(1)[0]
        names.append(day if count >= 0.7 * len(times) else None)
    return WEEKDAYS[names[0]] if names[0] is not None and names[0] == names[1] else ""


# ------------------------------------------------------------------ что об этом решил владелец

def _times(count):
    return f"{count} раз" + ("а" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "")


class Habits:
    """Что Сим заметил, о чём уже спросил и что решил владелец."""

    def __init__(self, vault, small_talk=lambda text: None):
        self.vault = vault
        self.small_talk = small_talk
        self.path = Path(vault.path).parent / "habits.json"
        self._lock = threading.RLock()          # найденное и решения
        self._counting = threading.Lock()       # долгий подсчёт: ответы его не ждут
        self._thread = None
        self._row, self._said = 0, []           # [(когда, номер реплики, понятия)]
        self.bus = None                         # шина: «ольга» и «жена», «топливо» и «дрова» — одно и то же
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            known = Habit.__dataclass_fields__
            self.found = [Habit(**{name: value for name, value in item.items() if name in known})
                          for item in state["found"]]
            self.answers = dict(state["answers"])       # ключ -> «да», «нет» или «спросил»
            self.looked, self.asked_on = float(state["looked"]), str(state["asked_on"])
            self.pending, self.reminded = state["pending"], dict(state["reminded"])
        except (OSError, ValueError, KeyError, TypeError):
            self.found, self.answers, self.reminded = [], {}, {}
            self.looked, self.asked_on, self.pending = 0.0, "", None

    def _save(self):
        atomic_write(self.path, json.dumps({
            "looked": self.looked, "found": [asdict(habit) for habit in self.found], "answers": self.answers,
            "asked_on": self.asked_on, "pending": self.pending, "reminded": self.reminded}, ensure_ascii=False))

    # -------------------------------------------------------------- поиск

    def _read(self):
        """Новые рассказы владельца. Вопросы, правила и вежливость — не события."""
        for row, number, text, at in self.vault.said_after(self._row)[-MOST:]:
            self._row = row
            names = self._names(text)
            if names:
                self._said.append((parse_iso(at).timestamp(), number, names))
        if self._said:
            oldest = self._said[-1][0] - HISTORY
            self._said = [item for item in self._said[-MOST:] if item[0] >= oldest]
        return self._said

    def _names(self, text):
        return () if self.small_talk(text) or is_question(text) or is_rule_statement(text) else concepts(text)

    def look(self):
        """Пересчитать по всему разговору. Возвращает то, о чём с владельцем ещё не говорили."""
        with self._counting:
            one, meant = self._ask("one_name"), self._ask("meant")
            said, called = [], {}
            for at, number, names in self._read():
                now = self._called(names, lambda: self.vault.said_text(number), one, meant)
                said.append((at, number, set(now.values())))
                called.update({name: new for name, new in now.items() if new != name})
            life = Life(said)
            found = life.habits()
        with self._lock:
            self._rename(called)
            # То же самое, даже если теперь названо другим словом, второй раз не спрашиваем. А о чём уже
            # говорили, остаётся, даже если в последнее время совпадений меньше.
            told = [habit for habit in self.found if habit.key in self.answers]
            kept, answers = [], {}
            for old in told:
                again = [habit for habit in found if habit.key == old.key or life.same(habit, old)]
                for habit in again or [old]:
                    answers[habit.key] = self.answers[old.key]
                kept += [] if again else [old]
            self.found, self.answers, self.looked = found + kept, answers, time.time()
            self._save()
            return [habit for habit in found if habit.key not in answers and not habit.weekday]

    def _ask(self, topic):
        return next(iter(self.bus.ask(topic).values()), None) if self.bus is not None else None

    @staticmethod
    def _called(names, text, one, meant):
        """{дело: оно же, где каждый назван одним словом}: «ольга: заболеть» — «жена: заболеть».

        Слово меняется, только если речь точно о том же лице: «соседка Ольга» остаётся Ольгой.
        text — функция: сама фраза нужна редко."""
        if one is None or all(_renamed(name, one) == name for name in names):
            return {name: name for name in names}
        sure = {word_forms.lemma(word): others for word, others in (meant and meant(text() or "") or {}).items()}
        return {name: _renamed(name, lambda word: one(word) if one(word) in sure.get(word, ()) else word) for name in names}

    def _rename(self, called):
        """Замеченное раньше называем так же, как новое, чтобы не спросить о нём второй раз."""
        for habit in self.found if called else ():
            old = habit.key
            habit.cause, habit.effect = called.get(habit.cause, habit.cause), called.get(habit.effect, habit.effect)
            habit.also = [called.get(name, name) for name in habit.also]
            if old in self.answers:
                self.answers[habit.key] = self.answers.pop(old)
        self.found = list({habit.key: habit for habit in self.found}.values())

    def _concepts(self, text):
        return set(self._called(concepts(text), lambda: text, self._ask("one_name"), self._ask("meant")).values())

    def wake(self):
        """Если давно не считали, посчитать в стороне, чтобы ответ не ждал."""
        with self._lock:
            busy = self._thread is not None and self._thread.is_alive()
            if busy or time.time() - self.looked < FRESH or len(self.vault.said_after(0)) < 10 * LEAST:
                return
            self.looked = time.time()
            self._thread = threading.Thread(target=self._look_quietly, name="SymbiontHabits", daemon=True)
            self._thread.start()

    def _look_quietly(self):
        try:
            self.look()
        except Exception:
            pass                                # Сим закрывается или память занята: посчитает завтра

    def stop(self, timeout=5.0):
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    # -------------------------------------------------------------- слова владельцу

    def _phrases(self, habit):
        for pair in habit.examples:
            texts = [self.vault.said_text(number) for number in pair]
            if all(texts):
                return [text.strip().rstrip(".!…") if len(text) <= 90 else text[:89].rstrip() + "…" for text in texts]
        return [habit.cause.removesuffix(ILL), habit.effect.removesuffix(ILL)]

    def line(self, habit):
        first, then = self._phrases(habit)
        if habit.weekday:
            return f"«{first}» и «{then}» бывают в один день, по {habit.weekday}"
        usual = round(habit.usual * 10)
        rest = f"в другие дни {_times(usual)} из 10" if usual else "в другие дни почти никогда"
        return f"после «{first}» {habit.soon} часто «{then}»: {_times(habit.followed)} из {habit.times}, {rest}"

    def listed(self):
        """[(Habit, решение)] — сначала то, о чём Сим напоминает, в конце то, о чём просили молчать."""
        with self._lock:
            order = {"да": 0, "нет": 2}
            return sorted(((habit, self.answers.get(habit.key, "")) for habit in self.found),
                          key=lambda item: order.get(item[1], 1))

    def decide(self, number, remind):
        """Решение по номеру из listed(), с единицы. Возвращает Habit или None."""
        with self._lock:
            listed = self.listed()
            if not 1 <= number <= len(listed):
                return None
            habit = listed[number - 1][0]
            self.answers[habit.key] = "да" if remind else "нет"
            self._save()
            return habit

    def reply(self, text):
        """Ответ на «да» или «нет», если Сим только что спросил, напоминать ли."""
        with self._lock:
            if self.pending is None:
                return None
            key, self.pending = self.pending, None
            yes, no = talk.YES.match(text), talk.NO.match(text)
            asked = ASKED.search(self.vault.last_answer() or "")
            if asked and (yes or no):
                self.answers[key] = "да" if yes else "нет"
            self._save()
            if not asked or not (yes or no):
                return None
            return ("Хорошо, напомню. Передумаешь — команда «закономерности»." if yes
                    else "Понял, больше об этом не заговорю.")

    def remark(self, text, guess=True):
        """Что добавить к ответу: напоминание, вопрос владельцу, а на «почему?» — догадку. Или пусто.

        guess — отвечать ли на «почему?»: модели закономерности уже показаны, она скажет сама.
        """
        with self._lock:
            if self.small_talk(text) or not self.found:
                return ""
            names = self._concepts(text)
            silent = {key for key, answer in self.answers.items() if answer == "нет"}
            known = [habit for habit in self.found if habit.key not in silent and not habit.weekday]
            if is_question(text):
                near = [habit for habit in known if _speaks(names, habit.effect, *habit.also)]
                return (f"Наверняка не скажу, но замечаю: {self.line(near[0])}. Может быть, совпадение."
                        if guess and near and WHY.search(text) else "")
            today = datetime.now().date().isoformat()
            for habit in known:
                if (self.answers.get(habit.key) == "да" and _speaks(names, habit.cause)
                        and self.reminded.get(habit.key) != today):
                    self.reminded[habit.key] = today
                    self._save()
                    return (f"Помню: после этого {habit.soon} часто «{self._phrases(habit)[1]}»: "
                            f"{_times(habit.followed)} из {habit.times}.")
            for habit in known if self.asked_on != today else ():
                if (habit.key not in self.answers and _speaks(names, habit.effect, *habit.also)
                        and self._just_was(habit)):
                    self.answers[habit.key], self.asked_on, self.pending = "спросил", today, habit.key
                    self._save()
                    return f"Замечаю: {self.line(habit)}. Может быть, совпадение. {QUESTION}"
            return ""

    def _just_was(self, habit):
        """Было ли первое незадолго до этой минуты: тогда вопрос к месту."""
        now = time.time()
        since = datetime.fromtimestamp(now - habit.hours * 3600, timezone.utc).isoformat()
        return any(self._names(text) and _speaks(self._concepts(text), habit.cause) for text, at in self.vault.said_since(since)
                   if now - parse_iso(at).timestamp() > SAME_TALK)

    def about(self, text, limit=3):
        """Закономерности, которые касаются сообщения, — для модели."""
        with self._lock:
            names = self._concepts(text) if self.found else ()
            return [self.line(habit) for habit in self.found
                    if self.answers.get(habit.key) != "нет" and not habit.weekday
                    and _speaks(names, habit.cause, habit.effect, *habit.also)][:limit]


def _renamed(name, one):
    """«ольга: заболеть (плохо)» -> «жена: заболеть (плохо)»."""
    who, _, deed = name.removesuffix(ILL).rpartition(": ")
    return (f"{one(who) or who}: " if who else "") + (one(deed) or deed) + (ILL if name.endswith(ILL) else "")


def _speaks(names, *concepts):
    return any(_same_deed(name, concept) for name in names for concept in concepts)
