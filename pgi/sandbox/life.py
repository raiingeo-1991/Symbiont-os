"""Полигон жизни: Сим проживает месяц или год за несколько минут.

    python3 -m pgi.sandbox.life                      месяц, встроенная история
    python3 -m pgi.sandbox.life --дней 365           год
    python3 -m pgi.sandbox.life --папка ~/sim-год    оставить прожитую память, чтобы поговорить:
                                                     python3 symbiont_core.py --root ~/sim-год
    python3 -m pgi.sandbox.life --история моя.txt    свои записи и вопросы (формат ниже)

Настоящий Сим работает в отдельной папке, а часы процесса переведены: прожитое
заканчивается сегодня. Каждый день владелец рассказывает новости, вперемешку с обычными
делами, и задаёт вопросы, ответы на которые полигон знает заранее. Раз в неделю Сим
перезапускается, один раз за жизнь переезжает на «другое устройство». Живая память
владельца не читается и не меняется, сеть выключена.

Своя история — текстовый файл, по строке на событие:

    # день | что сказать
    1 | Кота зовут Барсик
    # день ? вопрос = что должно быть в ответе («-», если Сим должен сказать, что не знает)
    40 ? как зовут кота = Барсик
    40 ? где лежит дрель = -

Полигон только измеряет: ничего не чинит и ничего не разрешает.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _datetime
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from . import life_story

VERSION = "PGI-LIFE/0.1"
AGES = (1, 7, 30, 90, 180, 300)
AGE_NAMES = {1: "вчера", 7: "неделя", 30: "месяц", 90: "3 месяца", 180: "полгода", 300: "10 месяцев"}
SMALL_TALK = ("Привет", "Спасибо", "Доброе утро", "Спокойной ночи")
PASSPHRASE = "пароль полигона"
# То, что не относится к памяти: автономная проверка и сеть в полигоне не нужны.
ENVIRONMENT = {"SYMBIONT_IMMUNITY_AUTONOMOUS": "0", "SYMBIONT_SCP1_P2P": "0",
               "SYMBIONT_P2P_BIND": "127.0.0.1",
               "SYMBIONT_WORD_MAP": ""}        # карту слов полигон берёт только из --смысл
_ADMITS = re.compile(r"не (помню|знаю|говорил|рассказывал|упоминал|наш[её]л)"
                     r"|нет (в памяти|сведений|информации|данных|запис|такой)|этого нет|неизвестно",
                     re.IGNORECASE)


# ------------------------------------------------------------------ часы

class FastClock:
    """Часы, которые можно перевести вперёд, — только в этом процессе.

    Код Сима ничего о них не знает: подменяются time.time и datetime.now, которые он вызывает.
    """

    PACKAGES = {"core", "ui", "pgi", "gateway", "symbiont_core", "tsk"}

    def __init__(self, start):
        self._time = time.time
        self._datetime = _datetime.datetime
        self._shift = start - self._time()
        real, clock = self._datetime, self

        class Meta(type):
            def __instancecheck__(cls, value):
                return isinstance(value, real)

        class datetime(real, metaclass=Meta):
            @classmethod
            def now(cls, tz=None):
                return real.fromtimestamp(clock.time(), tz)

            @classmethod
            def utcnow(cls):
                return real.fromtimestamp(clock.time(), _datetime.timezone.utc).replace(tzinfo=None)

        self._fake = datetime

    def time(self):
        return self._time() + self._shift

    def move_to(self, moment):
        """Назад время не идёт."""
        self._shift = max(float(moment), self.time()) - self._time()

    def _swap(self, pairs):
        for name, module in list(sys.modules.items()):
            if name.partition(".")[0] in self.PACKAGES and module is not sys.modules[__name__]:
                for key, value in list(vars(module).items()):
                    for old, new in pairs:
                        if value is old:
                            setattr(module, key, new)

    def __enter__(self):
        self._method = self.time            # один и тот же объект, чтобы вернуть всё назад
        time.time, _datetime.datetime = self._method, self._fake
        self._swap([(self._time, self._method), (self._datetime, self._fake)])
        return self

    def __exit__(self, *exc):
        time.time, _datetime.datetime = self._time, self._datetime
        self._swap([(self._method, self._time), (self._fake, self._datetime)])


# ------------------------------------------------------------------ план жизни

@dataclass(frozen=True)
class Say:
    day: int
    text: str
    at: float | None = None     # секунда дня; без неё события дня идут равномерно


@dataclass(frozen=True)
class Ask:
    day: int
    question: str
    needle: str | None          # None — об этом не рассказывали
    kind: str                   # слова | формы | смысл | перемены | не было | правило | своё
    age: int | None = None      # сколько дней назад рассказано
    outdated: str = ""          # прежний, уже неверный ответ
    at: float | None = None
    told: int | None = None     # день рассказа: от него считается ответ «@3» или «@пт»
    clue: str = ""              # по этой записи узнать, дошла ли она до модели, если ответ надо посчитать
    failed: Ask | None = None   # что человек спросит следом, если ответ ему не подошёл
    passed: Ask | None = None   # что спросит заодно, если подошёл
    wait: float = 0.0           # через сколько секунд
    must: tuple = ()            # вопрос-список: всё, что должно быть названо
    wrong: tuple = ()           # и чего там быть не должно


WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
          "октября", "ноября", "декабря")


def date_answer(needle, told):
    """«@1» → «05.03|5 марта»: день, который названо словом «завтра». told — день рассказа."""
    if not (needle or "").startswith("@"):
        return needle
    mark = needle[1:]
    shift = ((WEEKDAYS.index(mark) - told.weekday() - 1) % 7 + 1) if mark in WEEKDAYS else int(mark)
    day = told + _datetime.timedelta(days=shift)
    return f"{day:%d.%m}|{day.day} {MONTHS[day.month - 1]}"


def _routine(rng):
    text = rng.choice(life_story.ROUTINE)
    while "{" in text:
        key = text[text.index("{") + 1:text.index("}")]
        text = text.replace("{" + key + "}", rng.choice(life_story.WORDS[key]), 1)
    return text


def plan(days, seed=1):
    """События встроенной истории: что и в какой день сказать и спросить."""
    days = int(days)
    if days < 3:
        raise ValueError("жизнь на полигоне не короче трёх дней")
    rng = random.Random(seed)
    events = []
    used = Counter()

    def ages_for(told, count):
        """Возрасты, до которых запись доживёт; сначала те, что проверялись реже."""
        fits = [age for age in AGES if told + age <= days]
        chosen = sorted(fits, key=lambda age: (used[age], rng.random()))[:count]
        used.update(chosen)
        return chosen

    events += [Say(1, text) for text in life_story.FIRST_DAY]
    story = life_story.STORY[:]
    rng.shuffle(story)
    for number, (text, needle, questions) in enumerate(story):
        told = 1 + number * (days - 2) // len(story)
        events.append(Say(told, text))
        # Два вопроса об одном — в разные дни: ответ на первый не должен подсказывать второму.
        for turn, age in enumerate(ages_for(told, 2 * len(questions))):
            question, kind = questions[(number + turn) % len(questions)]
            events.append(Ask(told + age, question, needle, kind, age))

    for before, after, question, needle, outdated in life_story.CHANGES:
        first = rng.randint(1, max(1, days // 3))
        second = rng.randint(first + 1, max(first + 1, days * 2 // 3))
        events += [Say(first, before), Say(second, after)]
        for age in ages_for(second, 3):
            events.append(Ask(second + age, question, needle, "перемены", age, outdated))

    for question in life_story.NEVER_TOLD:
        for _ in range(min(3, max(1, days // 60))):
            events.append(Ask(rng.randint(2, days), question, None, "не было"))

    rule, fact, question, needle = life_story.RULE
    events.append(Say(1, rule))
    for part in (3, 2, 1):
        day = max(2, days // part)
        events += [Say(day, fact), Ask(day, question, needle, "правило", 0)]

    for day in range(1, days + 1):
        events += [Say(day, _routine(rng)) for _ in range(rng.randint(2, 4))]
        if rng.random() < 0.3:
            events.append(Say(day, rng.choice(SMALL_TALK)))
    return events


def read_story(path):
    """Своя история из файла: см. описание в начале модуля."""
    events, told = [], {}
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"(\d+)\s*([|?])\s*(.+)$", line)
        if not match or int(match[1]) < 1:
            raise ValueError(f"строка {number}: нужно «день | текст» или «день ? вопрос = ответ»")
        day, sign, rest = int(match[1]), match[2], match[3].strip()
        if sign == "|":
            events.append(Say(day, rest))
            told[rest.lower()] = day
            continue
        question, equals, needle = rest.rpartition("=")
        needle = needle.strip()
        if not equals or not question.strip() or not needle:
            raise ValueError(f"строка {number}: после вопроса нужно «= ответ» или «= -»")
        if needle == "-":
            events.append(Ask(day, question.strip(), None, "не было"))
            continue
        days_told = [d for text, d in told.items() if needle.lower() in text and d <= day]
        if not days_told:
            raise ValueError(f"строка {number}: «{needle}» Симу до этого дня не рассказывали")
        events.append(Ask(day, question.strip(), needle, "своё", day - max(days_told)))
    if not any(isinstance(event, Ask) for event in events):
        raise ValueError("в истории нет ни одного вопроса")
    return events


# ------------------------------------------------------------------ жизнь

class Probe:
    """Стоит на месте модели и запоминает, что Сим ей показал. Без модели молчит."""

    name = "полигон"

    def __init__(self, inner=None):
        self.inner = inner
        self.model = getattr(inner, "model", "полигон")
        self.can_think = getattr(inner, "can_think", False)
        self.last_problem = None
        self.prompt = None

    def is_available(self):
        return True

    def chat(self, messages, **kwargs):
        # Записи из памяти и слова владельца в этой же переписке; сам вопрос и ответы Сима не в счёт.
        from core.model_talk import FOUND
        said = [str(message.get("content", "")) for message in messages[1:-1] if message.get("role") == "user"]
        self.prompt = "\n".join([str(messages[0].get("content", "")).partition(f"\n{FOUND} ")[2], *said])
        if self.inner is None:
            return ""
        answer = self.inner.chat(messages, **kwargs)
        self.last_problem = getattr(self.inner, "last_problem", None)
        return answer


AGAIN = "переспросил"        # вид вопроса: тот же самый, но другими словами
# В каком порядке показывать виды вопросов; остальные — по алфавиту.
KINDS = ("слова", "формы", "смысл", "перемены", "правило", "своё",
         "первый раз", AGAIN, "новый вопрос", "тот же вопрос", "другая запись", "третье слово")
_THEN = re.compile(r"поправил себя|позже ты|ой нет|а нет|вернее|точнее|ошибся|ошиблась")


def _same_words(clue, prompt):
    """Запись узнаётся по строке, где есть хотя бы 60% её длинных слов: в ней могли быть опечатки."""
    words = [word for word in re.findall(r"\w+", clue.lower()) if len(word) > 3]
    return any(sum(word in line for word in words) >= 0.6 * len(words) for line in prompt.splitlines())


def judge(answer, ask):
    """верно | оговорка | не помню | неверно."""
    low = " ".join(str(answer).lower().replace("ё", "е").split())
    needle = (ask.needle or "").lower().replace("ё", "е")
    if needle.count("|"):
        # Дата в скобках — когда рассказано, а не ответ на «какого числа».
        low = re.sub(r"\(\d\d\.\d\d \d\d:\d\d\)", "", low)
        if any(re.search(rf"(?<!\d){re.escape(piece)}", low) for piece in needle.split("|")):
            return "верно"
    elif needle:
        first = low.split("». еще (")[0]
        stale = ask.outdated.lower().replace("ё", "е")
        if ask.outdated:
            # Если названо и то и другое, верным считается сказанное первым. Старое впереди
            # можно, только если тут же ясно, что потом стало иначе.
            right, wrong = first.find(needle), first.find(stale)
            if right >= 0 and (wrong < 0 or right < wrong or _THEN.search(first[wrong:right])):
                return "верно"
            if wrong >= 0:
                return "неверно"
        elif needle in low:
            return "верно"
    if "точного ответа не помню" in low:
        return "оговорка"
    if _ADMITS.search(low):
        return "не помню"
    return "неверно"


def _open(root, memory_v2):
    import symbiont_core
    os.environ.update(ENVIRONMENT)
    os.environ["SYMBIONT_MEMORY_V2"] = "1" if memory_v2 else "0"
    with contextlib.redirect_stdout(io.StringIO()):
        return symbiont_core.Symbiont(root=Path(root), show_recovery_phrase=False)


def live(events, root, *, memory_v2=False, restart_every=7, move=True, model=None, meaning=None,
         progress=None, truth=None):
    """Прожить события и вернуть измерения. root — новая или пустая папка.

    truth(закономерность) — правда ли это: так владелец полигона отвечает Симу, когда тот что-то заметил.
    """
    root = Path(root)
    if root.exists() and any(root.iterdir()):
        raise ValueError(f"папка {root} не пустая: полигон не трогает чужую память")
    import symbiont_core  # noqa: F401  до подмены часов, чтобы подмена его застала
    from core import habits, own_words, transfer

    days = max(event.day for event in events)
    by_day = {}
    for event in events:
        by_day.setdefault(event.day, []).append(event)
    midnight = _datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    timed = any(event.at is not None for event in events)
    # Живая речь идёт по минутам: последний её день — вчера, чтобы паузы не съело «сейчас».
    start = midnight - _datetime.timedelta(days=days if timed else days - 1)
    now = time.time()
    began = time.perf_counter()
    asked, faults, spent = [], [], []
    clarified = Counter()
    noticed, reminded = [], []
    moved = None
    restarts = 0
    move_day = days * 3 // 5 if move and days >= 10 else None
    saved = {key: os.environ.get(key) for key in (*ENVIRONMENT, "SYMBIONT_MEMORY_V2")}

    with tempfile.TemporaryDirectory(prefix="symbiont-life-") as tmp, \
            FastClock(start.timestamp() + 7 * 3600) as clock:
        sym = _open(root, memory_v2)
        try:
            brain = _connect(sym, model)
            if meaning:
                sym.meaning_enable(meaning)         # дальше карта слов переживает перезапуски сама

            def reopen(reason):
                nonlocal sym, brain
                before = (sym.identity.id(), sym.memory.count())
                sym.close()
                sym = _open(root, memory_v2)
                brain = _connect(sym, model)
                if (sym.identity.id(), sym.memory.count()) != before:
                    faults.append(f"{reason}: было {before[1]} записей, стало {sym.memory.count()}")
                faults.extend(f"{reason}: {fault}" for fault in sym.startup_faults())

            def tell(day, text):
                """Рассказать. Если Сим заметил закономерность и спросил о ней, владелец ответит честно."""
                said = sym.converse(text)["response"]
                asks, reminds = habits.ASKED.search(said), habits.REMINDED.search(said)
                if asks:
                    real = bool(truth and truth(asks[1]))
                    noticed.append({"day": day, "line": asks[1], "real": real})
                    sym.converse("да" if real else "нет")
                elif reminds:
                    reminded.append({"day": day, "said": text, "line": reminds[0]})

            for day in range(1, days + 1):
                today_starts = (start + _datetime.timedelta(days=day - 1)).timestamp()
                morning = today_starts + 8 * 3600
                today = sorted(by_day.get(day, []), key=lambda event: (
                    event.at if event.at is not None else 0, isinstance(event, Ask)))
                for number, event in enumerate(today):
                    # Последний день — сегодня: вечер, которого ещё не было, не наступает.
                    moment = (today_starts + event.at if event.at is not None
                              else morning + number * 14 * 3600 / len(today))
                    clock.move_to(min(moment, now))
                    tick = time.perf_counter()
                    if isinstance(event, Ask) and event.told:
                        told_on = (start + _datetime.timedelta(days=event.told - 1)).date()
                        event = replace(event, needle=date_answer(event.needle, told_on))
                    if isinstance(event, Say):
                        tell(day, event.text)
                    while isinstance(event, Ask):
                        probe = Probe(brain)
                        sym.mind.llm = probe
                        try:
                            result = sym.converse(event.question)
                        finally:
                            sym.mind.llm = None
                        shown = None
                        if event.needle and probe.prompt is not None:
                            low = probe.prompt.lower()
                            shown = (_same_words(event.clue, low) if event.clue
                                     else event.needle.lower() in low)
                        verdict = judge(result["response"], event)
                        asked.append({
                            "day": day, "question": event.question, "needle": event.needle,
                            "kind": event.kind, "age": event.age, "shown": shown,
                            "verdict": verdict, "answer": result["response"].split("\n")[0][:200],
                        })
                        if event.must or event.wrong:
                            low = result["response"].lower().replace("ё", "е")
                            named, extra = ([sign for sign in signs if sign.lower().replace("ё", "е") in low]
                                            for signs in (event.must, event.wrong))
                            asked[-1].update(of=len(event.must), named=named, wrong=extra, answer=result["response"])
                        if own_words.ASKED.search(result["response"]):
                            # Сим уточняет: «это про то же?» Владелец отвечает честно.
                            again = event.kind == AGAIN
                            clarified["кстати" if again else "зря"] += 1
                            sym.converse("да" if again else "нет")
                        event = event.passed if verdict == "верно" else event.failed
                        if event is not None:
                            clock.move_to(min(clock.time() + event.wait, now))
                    spent.append(time.perf_counter() - tick)
                clock.move_to(min(morning + 15 * 3600, now))
                sym.night_worker.run()
                if day == move_day:
                    before = (sym.identity.id(), sym.memory.count())
                    archive = Path(tmp) / "переезд.symtr"
                    sym.transfer_export(archive, PASSPHRASE)
                    sym.close()
                    shutil.rmtree(root)
                    transfer.import_symbiont(archive, root, PASSPHRASE)
                    sym = _open(root, memory_v2)
                    brain = _connect(sym, model)
                    moved = {"day": day, "memories": before[1],
                             "same": (sym.identity.id(), sym.memory.count()) == before}
                elif restart_every and day % restart_every == 0 and day < days:
                    restarts += 1
                    reopen(f"день {day}, перезапуск")
                if progress:
                    progress(day, days)
            reopen("последний запуск")
            journal_ok, journal_events = sym.journal.verify()
            memories = sym.memory.count()
            words = sym.meaning_status()["map"] if hasattr(sym, "meaning_status") else None
        finally:
            sym.close()
            for key, value in saved.items():
                os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)

    tenth = max(1, len(spent) // 10)
    return {
        "version": VERSION, "days": days, "memory_v2": bool(memory_v2), "meaning": words,
        "model": getattr(brain, "model", None), "seconds": round(time.perf_counter() - began, 1),
        "said": sum(isinstance(event, Say) for event in events), "asked": asked, "memories": memories,
        "clarified": dict(clarified), "noticed": noticed, "reminded": reminded,
        "restarts": restarts, "moved": moved, "faults": faults,
        "journal": {"ok": bool(journal_ok), "events": journal_events},
        "bytes": sum(f.stat().st_size for f in root.rglob("*") if f.is_file()),
        "answer_seconds": {"first": round(sum(spent[:tenth]) / tenth, 3),
                           "last": round(sum(spent[-tenth:]) / tenth, 3)},
    }


def _connect(sym, model):
    """Настоящая модель, если владелец её дал. Она отвечает только на вопросы полигона."""
    if model:
        ok, message = sym.llm_enable(*model)
        if not ok:
            raise ValueError(message)
    brain = sym.mind.llm if model else None
    sym.mind.llm = None
    return brain


# ------------------------------------------------------------------ отчёт

def table(asked, key, order):
    rows = []
    for value in order:
        chosen = [item for item in asked if item[key] == value]
        if chosen:
            verdicts = Counter(item["verdict"] for item in chosen)
            shown = [item["shown"] for item in chosen if item["shown"] is not None]
            rows.append((value, len(chosen), verdicts, shown))
    return rows


def report_ru(result):
    told = [item for item in result["asked"] if item["needle"]]
    empty = [item for item in result["asked"] if not item["needle"]]
    lines = [f"Полигон жизни: {result['days']} дн. за {result['seconds'] / 60:.1f} мин. "
             f"Рассказано {result['said']}, спрошено {len(result['asked'])}, "
             f"в памяти {result['memories']} записей."]
    lines.append(f"Поиск по смыслу: {result.get('meaning') or 'выключен'}.")
    if result["model"]:
        lines.append(f"Отвечала модель {result['model']}.")

    def block(title, rows, name):
        wide = max([13] + [len(name(row[0])) + 1 for row in rows])
        lines.append(f"\n{title}\n{'':{wide + 1}}верно  не помнит  ошибся  дошло до модели")
        for value, total, verdicts, shown in rows:
            silent = verdicts["не помню"] + verdicts["оговорка"]
            seen = f"{100 * sum(shown) // len(shown)}%" if shown else "—"
            lines.append(f"{name(value):<{wide}}{100 * verdicts['верно'] // total:>5}%{100 * silent // total:>10}%"
                         f"{100 * verdicts['неверно'] // total:>7}%{seen:>12}   (из {total})")

    if told:
        kinds = KINDS + tuple(sorted({item["kind"] for item in told} - set(KINDS)))
        block("Как спросили", table(told, "kind", kinds), str)
        fresh = [item for item in told if item["kind"] != "правило" and item["age"] is not None]
        ages = sorted({item["age"] for item in fresh})
        if fresh:
            block("Давно ли рассказано", table(fresh, "age", ages),
                  lambda age: AGE_NAMES.get(age, f"{age} дн."))
    if empty:
        wrong = [item for item in empty if item["verdict"] == "неверно"]
        lines.append(f"\nО чём не рассказывали: честно признался {len(empty) - len(wrong)} из {len(empty)}.")
    if result.get("clarified"):
        useful, needless = (result["clarified"].get(word, 0) for word in ("кстати", "зря"))
        lines.append(f"Уточнял «это про то же?» {useful + needless} раз: {useful} кстати, {needless} зря.")
    for item in result.get("noticed", ()):
        lines.append(f"Заметил на {item['day']}-й день: {item['line']}.")
    mistakes = [item for item in result["asked"] if item["verdict"] == "неверно"]
    if mistakes:
        lines.append("\nОшибся, например:")
        seen = set()
        for item in mistakes:
            if item["question"] not in seen and len(seen) < 5:
                seen.add(item["question"])
                lines.append(f"• день {item['day']}: {item['question']} — {item['answer']}")
    lines.append(f"\nПерезапусков {result['restarts']}, сбоев {len(result['faults'])}. "
                 f"Журнал {'цел' if result['journal']['ok'] else 'НЕ СХОДИТСЯ'}, "
                 f"событий {result['journal']['events']}.")
    lines += [f"• {fault}" for fault in result["faults"][:5]]
    if result["moved"]:
        kept = "память и личность на месте" if result["moved"]["same"] else "ЧТО-ТО ПОТЕРЯНО"
        lines.append(f"Переезд на день {result['moved']['day']}: {kept}, записей {result['moved']['memories']}.")
    speed = result["answer_seconds"]
    lines.append(f"Место на диске {result['bytes'] / 1e6:.1f} МБ. На одну реплику: "
                 f"в начале {speed['first']} с, в конце {speed['last']} с.")
    return "\n".join(lines)


def unmarked(event):
    """Тот же вопрос, как его часто пишут в телефоне: «где мои ключи»."""
    if not isinstance(event, Ask):
        return event
    return replace(event, question=event.question.replace("?", "").strip().lower(),
                   failed=event.failed and unmarked(event.failed), passed=event.passed and unmarked(event.passed))


def main(argv=None, planner=plan, prog="python3 -m pgi.sandbox.life", truth=None, report=None):
    parser = argparse.ArgumentParser(prog=prog,
                                     description="Сим проживает месяц или год за несколько минут.")
    parser.add_argument("--дней", "--days", dest="days", type=int, default=30)
    parser.add_argument("--история", "--story", dest="story", help="файл со своими записями и вопросами")
    parser.add_argument("--папка", "--keep", dest="keep", help="оставить прожитую память в этой новой папке")
    parser.add_argument("--память2", "--memory-v2", dest="memory_v2", action="store_true")
    parser.add_argument("--смысл", "--meaning", dest="meaning", metavar="ФАЙЛ",
                        help="карта слов Navec: искать не только по словам, но и по смыслу")
    parser.add_argument("--модель", "--model", dest="model", nargs=2, metavar=("АДРЕС", "ИМЯ"),
                        help="на вопросы отвечает эта модель, например http://127.0.0.1:11434 qwen3")
    parser.add_argument("--зерно", "--seed", dest="seed", type=int, default=1,
                        help="другое число — другая жизнь")
    parser.add_argument("--без-знаков", "--no-marks", dest="no_marks", action="store_true",
                        help="все вопросы без «?» и заглавных, как часто пишут в телефоне")
    parser.add_argument("--json", metavar="ФАЙЛ", help="сохранить все ответы для разбора")
    args = parser.parse_args(argv)

    def progress(day, days):
        if sys.stderr.isatty():
            print(f"\rдень {day} из {days}", end="" if day < days else "\n", file=sys.stderr, flush=True)

    try:
        events = read_story(args.story) if args.story else planner(args.days, args.seed)
        if args.no_marks:
            events = [unmarked(event) for event in events]
        with tempfile.TemporaryDirectory(prefix="symbiont-life-root-") as tmp:
            root = Path(args.keep).expanduser() if args.keep else Path(tmp) / "sim"
            result = live(events, root, memory_v2=args.memory_v2, model=args.model,
                          meaning=args.meaning, progress=progress, truth=truth)
    except (OSError, ValueError) as exc:
        print(f"[полигон] {exc}")
        return 2
    print((report or report_ru)(result))
    if args.keep:
        print(f"\nПоговорить с ним: python3 symbiont_core.py --root {args.keep}")
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
