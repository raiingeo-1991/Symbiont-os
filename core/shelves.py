"""Полки: кто владелец, что любит, чего хочет и что ему надо сделать, со слов, сказанных между делом.

Никто не говорит «запиши в цели». Говорят «хочу накопить на лодку», а через месяц «накопил, завтра
покупаю». Здесь каждая реплика читается так, как её понял бы человек:

    о себе              «привет, я Марина», «мне 41», «живу в Гданьске» (core/about_owner.py);
    люблю, не люблю     «обожаю рыбалку», «терпеть не могу укроп»;
    цели                «мечтаю съездить на Байкал», «решил бросить курить»;
    дела                «надо забрать посылку», «не забыть заплатить за интернет».

Чужое («Соня любит какао»), минутное («хочу спать») и совпадение букв («надоело» — не «надо») на полку
не попадают. А сделанное и отменённое с неё уходит, когда владелец сам об этом расскажет: «посылку
забрал», «собаку решили не заводить», «рыбалку разлюбил».

Ничего нового не хранится: полки выводятся из записей, поэтому видят и старую память, а сами записи не
меняются (Закон, статья 5). На диск пишется одно: что владелец убрал с полки командой.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from core import about_owner, change, frames, talk, word_forms
from core.change import Phrase
from core.local_reasoning import is_question, news
from core.memory_record import meant
from core.utils import atomic_write, parse_iso

ABOUT, LIKES, DISLIKES, GOALS, TASKS = "о себе", "люблю", "не люблю", "цели", "дела"
SHELVES = (ABOUT, LIKES, DISLIKES, GOALS, TASKS)


def _words(text):
    return frozenset(text.split())


# Записи без этих корней разбирать незачем: так вся память читается быстро.
HINT = re.compile(r"люб|нрав|обож|предпоч|ненавид|ненавиж|терп|перенос|перенош|вынос|вынош|душе|вкусу|хоч|хот|мечта"
                  r"|собира|собер|планир|дума|наде|реши|цел|надо|нужн|забы|долж|напомн|пора|остал|надое|привык")
LIKE = _words("любить обожать нравиться понравиться полюбить предпочитать")
HATE = _words("ненавидеть")
BEAR = _words("терпеть переносить выносить вынести перенести")       # «терпеть не могу», «не выношу»
CLAUSE = _words("когда как что")        # «люблю, когда в доме порядок», «нравится, как поёт Ольга»
OVER = _words("разлюбить надоесть опротиветь наскучить")
USED = _words("привыкнуть полюбить")                                  # к тому, что не нравилось
WISH = _words("хотеть мечтать собираться планировать надеяться думать решить намереваться захотеть")
NEED = _words("надо нужно необходимо пора")
# «Хочу спать» пройдёт само.
PASSING = _words("""спать поспать выспаться есть поесть пить попить лечь прилечь отдохнуть поужинать пообедать
    позавтракать перекусить домой курить покурить посидеть полежать молчать помолчать плакать умереть сказать
    верить надеяться думать знать""")
WONT = _words("буду будем стану станем хочу хотим")
# Отказался или бросил, не доделав.
GAVE_UP = _words("забросить передумать раздумать отказаться отменить отложить расхотеть")
COMPLETED = _words("закончить завершить успеть смочь")
# Сказано другим глаголом, а сделано то самое: «надо позвонить» — «поговорил». Карта смысла тут не
# поможет: для неё «купить» и «продать» почти одно и то же.
DONE_AS = tuple(map(_words, (
    "позвонить поговорить дозвониться созвониться переговорить связаться",
    "купить взять приобрести достать докупить закупить", "забрать получить взять привезти",
    "отдать вернуть возвратить отнести передать отвезти завезти", "отвезти отнести увезти доставить перевезти",
    "заплатить оплатить внести погасить рассчитаться расплатиться", "починить исправить отремонтировать наладить",
    "написать дописать сдать закончить", "сходить съездить поехать пойти побывать заехать зайти слетать быть",
    "выбросить выкинуть вынести",
    "поменять сменить заменить обновить", "сменить поменять устроиться перейти перевестись",
    "записать записаться", "помыть вымыть отмыть почистить", "проверить осмотреть", "найти искать отыскать подобрать",
    "выучить освоить", "повесить прибить", "сделать доделать закончить", "оформить получить", "продлить оформить")))
SAID = re.compile(r"\b(?:сказал\w*|говор\w*|спросил\w*|ответил\w*|пишет|написал\w*|крич\w*)\b[^«]*«[^»]*»", re.IGNORECASE)
GENERIC = change.PLAIN | _words("дело штука раз цель мечта план душа вкус мужик человек")


@dataclass
class Item:
    shelf: str
    record: object
    about: frozenset                # предметы: «лодка»; без предмета — само действие
    action: str = ""                # что сделать: «накопить»
    done: str = ""                  # номер записи, которая это закрыла
    told: bool = False              # так сказал другой: «жена сказала, что надо купить хлеб»

    @property
    def text(self):
        return str(self.record.text).strip()


@dataclass
class _Reading:
    """Что сказано об одном предмете: полка и предметы, а если прежнее кончилось — что именно."""
    shelf: str
    about: frozenset
    action: str = ""
    ends: tuple = field(default_factory=tuple)      # с каких полок уходит то же самое


def read(text, close=False):
    """[_Reading] — что из этой реплики ложится на полки. Без словаря — ничего.

    close — перед этим владелец уже говорил о себе (core/about_owner.py).
    """
    text = news(SAID.sub(" ", str(text or "")))
    low = text.lower()
    wishes, about = HINT.search(low), close or about_owner.HINT.search(low)
    if not word_forms.available() or not (wishes or about):
        return []
    phrase = Phrase(text)
    out = []
    if about:
        out += [_Reading("", frozenset({kind}), ends=(ABOUT,)) for kind in about_owner.ended(phrase)]
        out += [_Reading(ABOUT, frozenset({kind}), detail) for kind, detail in about_owner.read(phrase, text, close)]
    if not wishes:
        return out
    for i, word in enumerate(phrase.words):
        found = _read_word(phrase, i, word)
        if found:
            out.append(found)
            if found.shelf in (GOALS, TASKS):
                break               # «хочу купить, надо накопить» — одно желание
    return out


def _read_word(phrase, i, word):
    base = word_forms.lemma(word)
    denied = phrase.denied(i)
    if phrase.verb_in(i, OVER) or phrase.pos[i] in ("VERB", "ADVB", "PRED") and base in OVER:
        return _Reading("", _taste(phrase, i), ends=(LIKES,))
    if phrase.verb_in(i, USED) and _mine(phrase, i):
        about = _taste(phrase, i)
        return _Reading(LIKES if base == "полюбить" else "", about, ends=(DISLIKES,)) if about else None
    if phrase.verb_in(i, LIKE) and _mine(phrase, i):
        about = _taste(phrase, i)
        if not about and not CLAUSE & set(phrase.words[i:]):
            return None
        shelf, other = (DISLIKES, LIKES) if denied else (LIKES, DISLIKES)
        return _Reading(shelf, about, ends=(other,))
    if phrase.verb_in(i, HATE) and _mine(phrase, i):
        return _Reading(DISLIKES, _taste(phrase, i), ends=(LIKES,))
    if phrase.verb_in(i, BEAR) and _mine(phrase, i) and (
            denied or "не" in phrase.words[i:] and {"могу", "мог", "могла"} & set(phrase.words[i:])):
        return _Reading(DISLIKES, _taste(phrase, i), ends=(LIKES,))
    if word in ("душе", "вкусу") and phrase.words[i - 1:i] == ["по"] and _dative_is_mine(phrase, i):
        shelf, other = (DISLIKES, LIKES) if "не" in phrase.words[max(0, i - 3):i] else (LIKES, DISLIKES)
        return _Reading(shelf, _taste(phrase, i), ends=(other,))
    if phrase.verb_in(i, WISH) and not denied and _mine(phrase, i):
        return _wish(phrase, i)
    if base == "цель" and not phrase.says({"нет"}):
        action, about = _plan(phrase, i)
        return _Reading(GOALS, about, action) if action or about else None
    if _needed(phrase, i, word, base):
        action, about = _plan(phrase, i)
        return _Reading(TASKS, about, action) if action and action not in PASSING else None
    return None


# ------------------------------------------------------------------ о ком и о чём речь

def _subject(phrase, i):
    """Кто это делает, если назван кто-то другой: «Соня хочет», «он сказал»."""
    for j in range(len(phrase.words)):
        if j == i or phrase.part[j] != phrase.part[i]:
            continue
        word = phrase.words[j]
        if word in ("он", "она", "они", "ты", "вы"):
            return word
        # «С тётей Валей»: предлог относится к обоим словам.
        after = phrase.preposition(j) or j - 1 in phrase.nouns and phrase.preposition(j - 1)
        if j in phrase.nouns and phrase.can_be(j, "nomn") and not after and (
                word_forms.is_person(word) or word_forms.is_name(word)):
            return word
    return ""


def _dative_is_mine(phrase, i):
    """«Мне нравится» и просто «нравится» — о владельце, «Соне нравится» — нет."""
    for j in range(len(phrase.words)):
        word = phrase.words[j]
        if phrase.part[j] != phrase.part[i]:
            continue
        if word in ("мне", "нам"):
            return True
        if word in ("ему", "ей", "им", "тебе", "вам"):
            return False
        if j in phrase.nouns and j < i and not phrase.preposition(j) and phrase.can_be(j, "datv") \
                and not phrase.can_be(j, "nomn") and (word_forms.is_person(word) or word_forms.is_name(word)):
            return False
    return True


def _mine(phrase, i):
    tag = str(phrase.tags[i])
    if "1per" in tag:
        return True
    if phrase.verb_in(i, _words("нравиться понравиться")):
        return _dative_is_mine(phrase, i)
    if "2per" in tag or "3per" in tag:
        return False
    return phrase.pos[i] in ("VERB", "INFN") and not _subject(phrase, i)     # «решил», «терпеть не могу»


def _objects(phrase, i, start=0, taste=False):
    """Предметы той же части фразы. taste — о вкусах: осень тоже предмет, а не только время."""
    here = [j for j in range(start, len(phrase.words)) if j != i and phrase.part[j] == phrase.part[i]]
    times = [j for j in here if taste and phrase.pos[j] == "NOUN" and phrase.lemmas[j] & change.MEASURES]
    # «Ненавижу опаздывать», «люблю острое»: предмета нет, остаются действие и признак.
    for places in ([j for j in here if j in phrase.nouns and not phrase.lemmas[j] & change.MEASURES] + times,
                   [j for j in here if phrase.pos[j] == "INFN"], [j for j in here if j in phrase.signs]):
        found = {word_forms.lemma(phrase.words[j]) for j in places} - GENERIC - LIKE - BEAR - {"мочь"}
        if found:
            return frozenset(found)
    return frozenset()


def _taste(phrase, i):
    """О чём «люблю» и «нравится»; если в этой части не сказано — о том, что названо в прежней."""
    found = _objects(phrase, i, taste=True)
    if not found and phrase.part[i] and not CLAUSE & set(phrase.words[i:]):
        before = [j for j in range(i) if phrase.part[j] == phrase.part[i] - 1]
        found = _objects(phrase, before[-1], taste=True) if before else found
    return found


def _plan(phrase, i):
    """(что сделать, с чем): «накопить», {«лодка»}. Слова могут стоять и после двоеточия."""
    for j in range(i + 1, len(phrase.words)):
        if phrase.pos[j] == "INFN":
            action = word_forms.lemma(phrase.words[j])
            if phrase.denied(j):
                return "", frozenset()
            inner = [k for k in range(j + 1, len(phrase.words)) if phrase.pos[k] == "INFN"]
            about = _target(phrase, j)
            if not about and inner:
                about = frozenset({word_forms.lemma(phrase.words[inner[0]])})        # «бросить курить»
            return action, about - {action}
    return "", _objects(phrase, i, start=i)


def _target(phrase, j):
    """С чем это сделать: в «поменять масло в машине» дело в масле, а не в машине."""
    here = [k for k in phrase.nouns if phrase.part[k] == phrase.part[j] and not phrase.lemmas[k] & change.MEASURES
            and word_forms.lemma(phrase.words[k]) not in GENERIC]
    plain = [k for k in here if not phrase.preposition(k) and not _belongs(phrase, k)]
    # «Отдать Серёге дрель» — о дрели, «позвонить тёте Вале» — о тёте.
    for places in ([k for k in plain if phrase.can_be(k, "accs") and not _gets(phrase, k, plain)], plain, here):
        if places:
            return frozenset(word_forms.lemma(phrase.words[k]) for k in places)
    return frozenset()


def _belongs(phrase, k):
    """«Глава книги»: второе слово уточняет первое."""
    return k - 1 in phrase.nouns and phrase.pos[k - 1] == "NOUN" and phrase.can_be(k, "gent") and not (
        word_forms.is_name(phrase.words[k]) and word_forms.is_person(phrase.words[k - 1]))


def _gets(phrase, k, places):
    """Кому, если рядом сказано и что: «Серёге дрель»."""
    return phrase.can_be(k, "datv") and any(
        other != k and phrase.can_be(other, "accs") and not phrase.can_be(other, "datv") for other in places)


def _wish(phrase, i):
    base = word_forms.lemma(phrase.words[i])
    action, about = _plan(phrase, i)
    if action in PASSING or not action and PASSING & set(phrase.words):
        return None
    if not action and (not about or not phrase.verb_in(i, _words("хотеть мечтать"))):
        return None                 # «думаю, что дождь», «решил задачу»
    if base in ("решить", "думать") and not action:
        return None
    return _Reading(GOALS, about, action)


def _needed(phrase, i, word, base):
    after = phrase.words[i + 1:i + 3]
    if word in NEED or base == "должный" and phrase.pos[i] in ("ADJS", "PRED"):
        if phrase.denied(i) or {"было", "же", "был", "была"} & set(after[:1]):
            return False            # «надо же», «не надо было», «должен был»
        if base == "должный":
            return not _subject(phrase, i)
        return _dative_is_mine(phrase, i)
    if base in ("забыть", "забывать"):
        return phrase.denied(i) and phrase.pos[i] == "INFN"         # «не забыть заплатить»
    if base == "напомнить":
        return "impr" in str(phrase.tags[i])
    return base == "остаться" and "neut" in str(phrase.tags[i])     # «осталось подключить оплату»


# ------------------------------------------------------------------ чем кончилось

def closes(item, phrase):
    """Закрывает ли эта фраза дело или цель: сделано, отменено или брошено."""
    lemmas = [word_forms.lemma(word) for word in phrase.words]
    about = {i for i, base in enumerate(lemmas) if (base in item.about or phrase.lemmas[i] & item.about)
             and not _belongs(phrase, i)}
    if item.about and not about:
        return False
    # «Мотоцикл покупать не буду, дорого».
    if any(phrase.words[i] in WONT and phrase.denied(i) and phrase.pos[j] == "INFN" and phrase.part[i] == phrase.part[j]
           and _finished(lemmas[j], item.action) for i in range(len(lemmas)) for j in range(len(lemmas))):
        return True
    for i in range(len(phrase.words)):
        if phrase.pos[i] not in ("VERB", "PRTS") or "past" not in str(phrase.tags[i]) and phrase.pos[i] != "PRTS":
            continue
        base = lemmas[i]
        near = not item.about or any(phrase.part[j] == phrase.part[i] for j in about)
        if not near:
            continue
        infinitives = [j for j in range(len(lemmas)) if phrase.pos[j] == "INFN" and phrase.part[j] == phrase.part[i]]
        if any(phrase.denied(j) for j in infinitives) or phrase.verb_in(i, GAVE_UP) and not phrase.denied(i):
            return True             # «решили не заводить», «английский забросил»
        if phrase.denied(i) or not word_forms.is_done(phrase.words[i]) and base != "быть":
            continue                # «не купил», «строил всё лето»
        if infinitives and not word_forms.same_action(base, item.action):
            if base in COMPLETED and any(_finished(lemmas[j], item.action) for j in infinitives):
                return True         # «закончил писать отчёт», но не «начал» и не «решил»
            continue
        if item.action and _finished(base, item.action):
            return True             # «кран починил сосед» — тоже сделано
        if not _subject(phrase, i) and any(item.action in group and phrase.lemmas[i] & group for group in DONE_AS):
            return True             # но «Серёга вернул дрель» — не «отдал Серёге»
    return False


def _finished(base, action):
    """То же дело, и оно доведено до конца: «построить» — «построил», «достроили»."""
    return base == action or word_forms.same_action(base, action) or (
        base.startswith("до") and word_forms.same_action(base[2:], action))


# ------------------------------------------------------------------ полки владельца

class Shelves:
    """Живут в оперативной памяти, источник — MemoryVault."""

    def __init__(self, vault):
        self.vault = vault
        self.path = Path(vault.path).parent / "shelves.json"
        self._lock = threading.RLock()
        self.start_over()
        try:
            self._hidden = set(json.loads(self.path.read_text(encoding="utf-8"))["hidden"])
        except (OSError, ValueError, KeyError, TypeError):
            self._hidden = set()

    def start_over(self):
        """Разложить всё заново: так бывает, когда владелец что-то забыл."""
        with self._lock:
            self._items = []
            self._about_self = None     # когда владелец последний раз говорил о себе
            self._loaded = False

    def add(self, record):
        """Новая запись: на полку, с полки или мимо."""
        if self._loaded and _owners(record):
            with self._lock:
                self._take(record)

    def _load(self):
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            records = [record for record in self.vault.all_memories(limit=None) if _owners(record)]
            for record in sorted(records, key=lambda record: str(record.created_at)):
                self._take(record)

    def _take(self, record):
        # На полки ложатся слова владельца. Чужое «тебя зовут Олег» о нём ничего не говорит.
        whole, moment = str(meant(record)), parse_iso(record.created_at)
        text = frames.own(whole)
        readings = read(text, self._about_self is not None and abs(moment - self._about_self) <= talk.PAUSE)
        if any(reading.shelf == ABOUT for reading in readings):
            self._about_self = moment
        open_items = [item for item in self._items if not item.done]
        for reading in readings:
            for item in open_items:
                if item.shelf in reading.ends and _same_thing(item.about, reading.about):
                    item.done = record.memory_id
        waiting = [item for item in open_items if item.shelf in (GOALS, TASKS) and _mentions(text, item)]
        if waiting and news(text) and word_forms.available():
            phrase = Phrase(SAID.sub(" ", news(text)))
            for item in waiting:
                if not any(r.shelf == item.shelf and r.about & item.about for r in readings) and closes(item, phrase):
                    item.done = record.memory_id
        for reading in readings:
            if not reading.shelf or reading.shelf == ABOUT and any(
                    item.shelf == ABOUT and not item.done and item.about == reading.about
                    and about_owner.repeats(*reading.about, reading.action, item.action) for item in self._items):
                continue
            same = [item for item in self._items if not item.done and item.shelf == reading.shelf
                    and item.about == reading.about and _instead(reading, item)]
            for item in same:
                item.done = record.memory_id        # сказал ещё раз: важнее свежее
            self._items.append(Item(reading.shelf, record, reading.about, reading.action))
        for words in frames.heard(whole):           # просьбу или совет помним, но отдельно и с подписью
            self._items += [Item(reading.shelf, record, reading.about, reading.action, told=True)
                            for reading in read(words) if reading.shelf in (GOALS, TASKS)]

    def on(self, shelf, limit=None, past=False, told=False):
        """Что сейчас лежит на полке, свежее первым; past — и то, что с неё уже ушло; told — что велели другие."""
        self._load()
        with self._lock:
            away = self.vault.excluded_memory_ids() | self._hidden
            if "*" in away:
                return []
            found = [item for item in reversed(self._items) if item.shelf == shelf and item.told == told and (past or not item.done)
                     and item.record.memory_id not in away]
            return found[:limit]

    def hide(self, item):
        """Владелец убрал с полки сам; запись остаётся в памяти."""
        with self._lock:
            self._hidden.add(item.record.memory_id)
            atomic_write(self.path, json.dumps({"hidden": sorted(self._hidden)}, ensure_ascii=False))


def _instead(reading, item):
    if reading.shelf == ABOUT:
        return about_owner.replaces(*reading.about, reading.action, item.action)
    return item.action == reading.action


def _same_thing(first, second):
    """«Новый начальник» и «начальник» — одно, «запах краски» и «запах кофе» — нет."""
    return bool(first and second) and (first <= second or second <= first)


def _owners(record):
    return ((getattr(record, "source", "") or "") in ("human", "")
            and str(getattr(record, "kind", "")).lower() not in ("rule", "open_loop", "night", "question"))


def _mentions(text, item):
    """Быстрая проверка по первым буквам: разбирать стоит только то, где предмет назван."""
    low = text.lower().replace("ё", "е")
    return any(base[:max(3, len(base) - 3)] in low for base in item.about or {item.action})


# ------------------------------------------------------------------ о какой полке спрашивают

_AIMS = r"(?:цел(?:ь|и|ей|ях)|мечт(?:а|ы|ах)|план(?:ы|ов|ах))"
ASKS = tuple((shelf, re.compile("|".join(patterns))) for shelf, patterns in (
    (DISLIKES, (r"\b(?:что|чего)\b.*\bя\b.*\bне\s+(?:люблю|переношу|выношу)\b", r"\bчто\b.*\bне\s+нравится\b",
                r"\bтерпеть\s+не\s+могу\b", r"\b(?:что|чего)\b.*\bненавижу\b")),
    (LIKES, (r"\b(?:что|чего)\b.*\bя\b.*\b(?:люблю|обожаю|предпочитаю)\b",
             r"\b(?:что|чего)\s+мне\s+(?:больше\s+всего\s+)?нравится\b",
             r"\bмо(?:и|их)\s+(?:вкус(?:ы|ах|ов)|предпочтени(?:я|ях|й))\b")),
    (GOALS, (rf"\b{_AIMS}\s+у\s+меня\b", rf"\bу\s+меня\b.*\b{_AIMS}\b", rf"\bмо(?:и|их)\s+{_AIMS}\b", r"\bмечтаю\s+я\b",
             r"\bя\s+(?:мечтаю|планирую|собираюсь|собирал(?:ся|ась)|планировал\w?|хочу|хотел\w?)\b")),
    (TASKS, (r"\bмне\s+(?:ещ[её]\s+)?(?:надо|нужно)\b", r"\b(?:надо|нужно)\s+(?:мне\s+)?(?:ещ[её]\s+)?сделать\b",
             r"\bосталось\s+(?:с|до)?делать\b", r"\bчто\s+(?:у\s+меня\s+)?осталось$",
             r"\bу\s+меня\b.*\b(?:дела|дело|задачи|задача)\b", r"\bмои\s+(?:дела|задачи)\b",
             r"\bя\b.*\bне\s+(?:сделал|доделал|успел)\w*", r"\bнезаверш[её]нн\w+", r"\bнезакрыт\w+\s+дел\w*")),
))
# Слова самого вопроса; остальные сужают список: «что мне надо купить?».
FRAME = _words("""что чего кого какой какие какая какое я мне меня мой мои моих моя у в о об из на по жизнь самый больше всего
    все всё еще ещё и ли же так там ты знать знаешь помнить помнишь сказать напомнить расскажи добиться сделать
    делать дело дела задача цель мечта план вкус предпочтение любить обожать нравиться предпочитать ненавидеть терпеть мочь
    переносить выносить хотеть мечтать планировать собираться надо нужно остаться доделать успеть быть есть не
    незавершенный незакрытый вообще сейчас сегодня""")
ONE_ANSWER = _words("когда где куда откуда кто кого кому кем ком сколько почему зачем как чем отчего")  # ждут не списка


def asked(question):
    """(полка, слова, которые сужают список) или None."""
    low = " ".join(talk.words_of(question))
    if not is_question(question) or not low or ONE_ANSWER & set(low.split()):
        return None
    for shelf, pattern in ASKS:
        if pattern.search(low):
            more = [word for word in low.split() if word not in FRAME and word_forms.lemma(word) not in FRAME]
            return shelf, more
    return None
