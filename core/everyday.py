"""Житейское: то, чего не говорят вслух, потому что это знают все.

«Где мои документы?» — «паспорт лежит в синей папке». «Чем забить гвоздь?» — «молоток под раковиной».
«Когда поздравить сестру?» — «Нина родилась пятого февраля». Языковая модель знает такое сама. Без неё это
знание лежит рядом, в everyday.txt, обычными строками: их можно читать, править и дописывать.

Запись подходит, если каждое слово вопроса есть в ней само, под другим названием или как житейское
следствие, и в ней есть то, чего вопрос ждёт: место, время, число, человек. Понята только часть вопроса —
это догадка, так она и подаётся. Ответом всегда остаются слова владельца с датой: о нём самом отсюда ничего
не узнать, и в память ничего не пишется.

Нужен словарь pymorphy3; без него модуль молчит.
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from core import talk, word_forms
from core.local_reasoning import NEGATIONS, STOP
from core.memory_record import meant

FILE = Path(__file__).with_name("everyday.txt")
SAME, NAMED, KIND = 0.95, 0.9, 0.85     # «ноут» — это ноутбук; «загородный дом» — дача; паспорт — один из документов
CLEAR = 0.75                    # слово понято: само или через один-два шага
BACK = 0.7                      # спросили про паспорт, а рассказано о документах: только догадка
ENOUGH = 0.5                    # понята такая часть вопроса — это уже догадка
FREE = "*"                      # слову пара не нужна: «где лежит …?» — хватит места
A_STORY = 80                    # столько разных слов бывает в рассказе или вставленном тексте, а не в вопросе
CANDIDATES = 80
ME = frozenset("я меня мне мной мой моя мое моё мои моего моей моему моим моих мою".split())
# С этих слов начинается не новая мысль, а продолжение прежней: «спину сорвал, когда таскал мешки».
_GOES_ON = frozenset("""потому поскольку чтобы чтоб когда если что где куда откуда который которая которое которые пока хотя
    так как зачем поэтому""".split())
_ASKS = frozenset("почему зачем отчего почём почем откуда куда где когда сколько чем кем".split())
_ENDINGS = ("", *"а у ом е и ы ов ам ами ах ой ою ю я ев ем".split())       # сленг словарю незнаком: «байка», «ноута»
_AT = frozenset("в во на к ко с со до после перед по за".split())        # «в июне», «на праздник», «перед отпуском»
_HE = frozenset("он она оно они его ее её их ему ей им нем нём ней них".split())
_WORD = re.compile(r"[а-яё]+")
_COSTS = frozenset("стоить обойтись отдать заплатить платить цена стоимость потратить почем выйти купить".split())
_HALF = re.compile(r"\bпол(?:года|часа|дня|месяца|литра|кило|тора|торы)\b")
_TIMES = re.compile(r"\b\d{1,2}[:.]\d\d\b|\b\d{1,2}(?:-?го)?\s+(?:янв|фев|мар|апр|ма[яй]|июн|июл|авг|сен|окт|ноя|дек|числ|час|утр|вечер|дн|ноч|недел|"
                    r"месяц)|\b(?:19|20)\d\d\b|\b(?:в|к|до|с|после|по)\s+\d{1,2}(?=\s*(?:$|[.,;!?)]))")


class _Line(NamedTuple):
    asks: frozenset             # только в вопросах с этими словами: «чем:»
    when: frozenset             # только если в вопросе есть и такое слово: «(интернет)»
    whole: bool                 # это слово — часть названия, отдельно его не ищут: «убор [головной]»
    alone: bool                 # отвечает сам предмет, кому он нужен, неважно: «чем померить температуру ребёнку?»
    means: tuple
    strength: float


class _Asked(NamedTuple):
    word: str
    weight: float
    near: dict                  # слово записи -> насколько это о том же
    alone: frozenset
    free: bool
    renamed: bool               # «мать жены» — это тёща, а не мать
    aside: bool                 # «от чего я чихаю в июне?» — ответ об аллергии, даже если июнь не назван


def _keys(word):
    """Как строка файла узнаёт слово: оно само и его начальная форма («деньги» — «деньга»). Сленг — по окончаниям."""
    plain, base = word.replace("ё", "е"), word_forms.lemma(word)
    if len(plain) > 2 and (base[:3] != plain[:3] or not word_forms.lemmas(word)):
        stem = plain[:-1] if plain[-1:] in "аяоеь" else plain
        return {plain} | {stem + ending for ending in _ENDINGS}
    return {plain, base}


@lru_cache(maxsize=16384)
def _heard(word):
    """Всё, чем может оказаться слово вопроса или записи."""
    return frozenset(word_forms.lemmas(word) | {word_forms.lemma(word), word.replace("ё", "е")})


def read(text):
    """{слово: [_Line]} из строк файла. Непонятная строка пропускается: ошибка в ней не должна мешать остальным."""
    lines = defaultdict(list)
    for row in str(text).lower().splitlines():
        row = row.split("#")[0].strip()
        if row.startswith("="):
            group = _WORD.findall(row)
            for word in group:
                line = _Line(frozenset(), frozenset(), False, False, tuple(other for other in group if other != word), SAME)
                for key in _keys(word):
                    lines[key].append(line)
            continue
        left, arrow, right = row.partition(">")
        if not arrow:
            continue
        asks, colon, rest = left.partition(":")
        if not colon:
            asks, rest = "", left
        when = re.findall(r"[(\[]([^)\]]{0,200})[)\]]", rest)
        line = _Line(frozenset(_WORD.findall(asks)),
                     frozenset(key for word in _WORD.findall(" ".join(when)) for key in _keys(word)), "[" in rest,
                     right.startswith(">"), tuple(_WORD.findall(right)) + ((FREE,) if FREE in right else ()),
                     NAMED if "[" in rest else KIND)
        left = _WORD.findall(re.sub(r"[(\[][^)\]]{0,200}[)\]]", " ", rest))
        for word in left:
            for key in _keys(word):
                lines[key].append(line)
        if not line.asks and not line.when and FREE not in right:
            back = _Line(frozenset(), frozenset(), False, False, tuple(left), BACK)
            for word in _WORD.findall(right):
                for key in _keys(word):
                    lines[key].append(back)
    return lines


class Everyday:
    """Житейские подсказки поиску. Источник истины — MemoryVault."""

    def __init__(self, vault, path=FILE):
        self.vault = vault
        self.path = Path(path)
        self._lines = None
        self._lock = threading.Lock()

    def lines(self):
        with self._lock:
            if self._lines is None:
                try:
                    self._lines = read(self.path.read_text(encoding="utf-8")) if word_forms.available() else {}
                except OSError:
                    self._lines = {}
        return self._lines

    # -------------------------------------------------------------- что спросили

    def asked(self, question):
        """[_Asked] — слова вопроса и то, какими словами об этом могли рассказать."""
        words = talk.words_of(question)
        about = set(words) | {"какой" for word in words if word.startswith("как") and word != "как"}
        terms = [term for term in word_forms.content_terms(question)
                 if len(term[0]) > 1 and term[0] not in STOP | NEGATIONS | talk.PERSONS | _ASKS]
        shape = talk.asked_which(question)              # «в каком городе», «в какой день»
        every = {word: _heard(word) for word, *_ in terms}
        near, parts = {}, set()
        for word in every:
            others = set().union(*(_heard(other) for other in about if other != word))
            near[word], whole, alone = self._near(every[word], about, others)
            near[word] = near[word], alone, bool(whole)
            parts |= {other for other, keys in every.items() if other != word and keys & whole}
        aside = {word for i, word in enumerate(words) if _is_moment(word, words[max(0, i - 2):i])}
        return [_Asked(word, weight, near[word][0], near[word][1], FREE in near[word][0] or word in parts or word in shape,
                       near[word][2], word in aside) for word, _, weight in terms]

    def _near(self, keys, about, others):
        """({слово записи: сила}, части названия, предметы, которые отвечают сами)."""
        found, whole, alone = {key: 1.0 for key in keys}, set(), set()
        # Другое имя, потом «что это такое», потом другие имена найденного; и обратно: терапевт — это врач.
        for line in [line for key in keys for line in self.lines().get(key, ()) if line.strength == BACK]:
            found.update({other: BACK for word in line.means for other in _keys(word) if other not in found})
        for kinds in (False, True, False):
            for key, strength in list(found.items()):
                lines = [line for line in self.lines().get(key, ()) if strength > BACK < line.strength and (line.strength < SAME) == kinds
                         and not (line.asks and not line.asks & about or line.when and not line.when & others)]
                if any(line.whole for line in lines):
                    lines = [line for line in lines if line.whole]      # «прибор для давления» — уже не любой прибор
                for line in lines:
                    whole |= line.when & others if line.whole else set()
                    for word in line.means:
                        for other in ((FREE,) if word == FREE else _keys(word)):
                            found[other] = max(found.get(other, 0.0), strength * line.strength)
                            if line.alone or not kinds and key in alone:
                                alone.add(other)
        near = {key: strength for key, strength in found.items() if key not in keys and strength >= BACK}
        return near, whole, frozenset(alone)

    # -------------------------------------------------------------- что об этом рассказано

    def find(self, question, likeness, names=lambda word: {word}, limit=3):
        """[(какая часть вопроса понята, запись)], лучшие первыми; 1 — понятно всё и есть то, чего вопрос ждёт.

        likeness(слово вопроса, слово записи) — одно ли это слово или лицо; names(слово) — как ещё владелец его
        называет: «дочь» — «Эля».
        """
        if len(set(talk.words_of(question))) > A_STORY:
            return []
        asked = list({item.word: item for item in self.asked(question) if not item.free}.values())   # слово, сказанное сто раз, — одно
        if not asked or not self.lines():
            return []
        near = {item.word: item.near for item in asked}

        def same(first, second):
            return likeness(first, second) >= word_forms.RELATED or any(near.get(first, {}).get(key, 0.0) >= CLEAR for key in _heard(second))

        plainly = lambda first, second: likeness(first, second) >= word_forms.RELATED
        kind = talk.wanted(question)[0]
        mine = bool(ME & set(talk.words_of(question))) and kind not in ("имя", "кто")
        # «На чём я ездил?»: предмет не назван, места и времени не ждут — «помыл машину» остаётся догадкой.
        loose = kind == "предмет" and not any(item.weight >= 1.0 for item in asked)
        scored, seen = [], set()
        for record in self._told(asked, names, lambda: any(item[0] for item in scored)):
            if record.memory_id in seen:
                continue
            seen.add(record.memory_id)
            text = meant(record)
            share, _, _ = _understood(asked, text, likeness, names)
            if share < ENOUGH:
                continue
            other = mine and not is_mine(text, plainly, question)
            sure, dense = False, 0.0
            for part in clauses(text):
                part_share, clear, density = _understood(asked, part, likeness, names)
                if mine and not is_mine(part, plainly, question):
                    continue
                if clear and not other and not loose and part_share >= ENOUGH and not beside(
                        question, [item.word for item in asked], part, same) and fits(question, part, same) and self._stays(kind, part, same, question):
                    # «Чем накачать колесо?» — «насос в тумбе» полезнее, чем «продул компрессором».
                    found = any(item.alone for item in asked) and talk._places(talk.words_of(part), lambda word: False)
                    sure, dense = True, max(dense, density + (0.5 if found else 0.0))
            # Из догадок вперёд идёт та, где есть место, время или цена, если их и спрашивали.
            scored.append((sure, sure or any(fits(question, part, same) for part in clauses(text)), not other,
                           1.0 if sure else round(min(share, 0.98), 2), round(dense, 1), str(record.created_at), record))
        scored.sort(key=lambda item: item[:6], reverse=True)
        return [(item[3], item[-1]) for item in scored[:limit]]

    def _stays(self, kind, text, same, question):
        """«Где фильтры?» — «лежат в ящике», «убрал в ящик» или просто «в ящике», но не «на притоке забило пухом»."""
        if kind != "место":
            return True
        asked = talk.words_of(question)
        verbs = [word for word in talk.words_of(text) if str(getattr(word_forms.best_tag(word), "POS", "")) in ("VERB", "INFN", "PRTS")]
        return all(any(same(other, word) for other in asked) or self._places(word) for word in verbs)

    def _places(self, verb):
        """Глагол о том, где вещь или человек: «лежит», «убрал», «живёт». В файле это строка «место: …»."""
        return any(FREE in line.means and "место" in line.asks for key in _heard(verb) for line in self.lines().get(key, ()))

    def _told(self, asked, names, enough):
        """Записи, где есть и то и другое; если среди них ответа нет — где есть хотя бы один предмет."""
        things = [item for item in asked if item.weight >= 1.0]
        groups = {item.word: {name for word in (item.word, word_forms.lemma(item.word), *item.near) for name in {word} | set(names(word))}
                  for item in asked}
        for some in (asked, things) if len(things) < len(asked) else (asked,):
            if some and not enough():
                yield from self.vault.owner_about([groups[item.word] for item in some], CANDIDATES)
        # «Чем померить температуру ребёнку?»: о ребёнке рядом с градусником не скажут.
        for item in things if len(asked) > 1 and (not enough() or any(item.alone for item in asked)) else ():
            yield from self.vault.owner_about([item.alone or groups[item.word]], CANDIDATES)


def clauses(text):
    """Мысли по отдельности: «в салоне пахнет собакой, отдал 110» — две. «Дрова у Михалыча, пять кубов» — одна."""
    out = []
    for sentence in re.split(r"[.!?…\n]+", str(text)):
        parts, bare = [], False             # bare — в прошлой части нет глагола: «дрова осиновые, привёз Семёныч»
        for part in re.split(r"[,;:]| [—–-] ", sentence):
            words = talk.words_of(part)
            if not words:
                continue
            verb = any(str(getattr(word_forms.best_tag(word), "POS", "")) in ("VERB", "PRED", "PRTS") for word in words)
            if parts and (bare or not verb or words[0] in _GOES_ON or _HE & set(words[:3])):
                parts[-1] += ", " + part.strip()
                bare = bare and not verb
            else:
                parts.append(part.strip())
                bare = not verb
        out += parts
    return out


def _understood(asked, text, likeness, names):
    """(какая часть вопроса есть в тексте, понято ли каждое слово, насколько текст об этом).

    Одних действий мало, нужен предмет: «кто звонил?» — не о каждом, кто звонил. И житейская связь идёт от
    самого предмета: «котёл фирмы Лемакс» — об отоплении, а «кот лежал на батарее» — о коте.
    """
    spoken = talk.words_of(text)
    said = {word: _heard(word) for word, *_ in word_forms.content_terms(text)}
    said.update({word: frozenset({word}) for word in spoken if word == "нельзя"})
    if not said:
        return 0.0, False, 0.0
    total = found = 0.0
    clear, thing, matched, literal = True, False, set(), set()
    things = any(item.weight >= 1.0 for item in asked)
    missed = []
    alone = False
    # Сначала слова, которые в записи есть сами: одно слово записи не отвечает сразу за два слова вопроса.
    itself = lambda item, word: 0.0 if item.renamed else likeness(item.word, word) or 0.0
    for item in sorted(asked, key=lambda item: -max((itself(item, word) for word in said), default=0.0)):
        best, by = 0.0, ""
        for word, keys in said.items():
            if word in literal and not keys & item.alone:
                continue
            close = max(itself(item, word), max((item.near.get(key, 0.0) for key in keys), default=0.0),
                        max((strength for near, strength in item.near.items() if keys & names(near)), default=0.0))
            if close > best and (close > KIND or not is_place(spoken, word)):
                best, by = close, word
        if best < BACK:
            missed.append(item)
            continue
        clear = clear and best >= CLEAR
        alone = alone or bool(said[by] & item.alone)
        matched.add(by)
        if best > KIND:
            literal.add(by)
        total += item.weight
        found += item.weight * best
        thing = thing or item.weight >= 1.0 or not things and by == next((word for word in spoken if word_forms.is_noun(word)), "")
    for item in missed:
        if alone and (word_forms.is_person(item.word) or word_forms.is_name(item.word)) or matched and item.aside:
            continue
        if matched and not item.near and _is_trait(item.word) and not _has_trait(spoken, matched):
            total += 0.2            # «где старинная посуда?» — «сервиз стоит в серванте»: что старинная, не сказано
            continue
        total += item.weight
        clear = False
    return (found / total if total else 0.0), clear and thing, len(matched) / len(said)


def _is_moment(word, before):
    """«В июне», «зимой», «на праздник» — когда это было. А «когда отпуск?» и «сколько лет?» — о самом отпуске и летах."""
    if word in ("зимой", "летом", "весной", "осенью", "утром", "вечером", "днём", "днем", "ночью"):
        return True
    close = before[-1:] if before and not _is_trait(before[-1]) else before
    return bool(set(close) & _AT) and word_forms.lemma(word) in talk.DAYS | talk.MONTHS | talk.MOMENTS | {
        "зима", "лето", "весна", "осень", "сезон"}


def _is_trait(word):
    """Прилагательное, которое уточняет предмет: «старый», «зимняя». «Мамин» — уже чей, а не какой."""
    tag = str(word_forms.best_tag(word))
    return tag.startswith("ADJF") and "Poss" not in tag and "Apro" not in tag and "Anum" not in tag


def _has_trait(spoken, matched):
    """В записи тот же предмет, но описан иначе: «синяя папка» — не красная."""
    return any(first not in matched and _is_trait(first) and second in matched and word_forms.agrees(first, second)
               for first, second in zip(spoken, spoken[1:]))


def is_place(spoken, word):
    """Предмет здесь только место: «лежал на батарее». А «ходит на плавание» — о самом плавании."""
    if word not in spoken or not word_forms.is_noun(word):
        return False
    before, cases = set(spoken[:spoken.index(word)][-2:]), word_forms.cases(word)
    return bool(before & {"в", "во", "на"} and "loct" in cases and "accs" not in cases and word_forms.lemma(word) not in talk.WHICH_PLACE
                or before & {"у", "возле", "около", "вокруг", "напротив", "при"} or before & {"под", "над", "за", "перед"} and "ablt" in cases)


def beside(question, things, text, same):
    """«Какой у нас телевизор?» — «заснул перед телевизором» не о нём: он здесь только место."""
    if len(things) != 1 or not any(word.startswith("как") and word != "как" for word in talk.words_of(question)):
        return False
    spoken = talk.words_of(text)
    named = [word for word in spoken if same(things[0], word)]
    return bool(named) and all(is_place(spoken, word) for word in named)


def fits(question, text, same):
    """Есть ли в тексте то, чего ждёт вопрос. Человек — в любом падеже: «кто снимает гараж?» — «сдаю Виктору»."""
    kind = talk.wanted(question)[0]
    asked, words = talk.words_of(question), talk.words_of(text)
    bases = {word_forms.lemma(word) for word in asked}
    called = {"кличка", "имя", "фамилия", "отчество"} & bases
    if kind == "число" and not talk.found(question, text, same) and not _COSTS & bases and not _HALF.search(text):
        return False
    if kind == "число":
        counts = [word for word in words if word_forms.is_count(word) and "Anum" not in str(word_forms.best_tag(word))
                  and word_forms.lemma(word) != "раз"                      # «третий» — не сколько, а который
                  and not any(same(other, word) for other in asked)]
        return bool(counts or (_is_price(text) if _COSTS & bases else re.search(r"\d", text) or _HALF.search(text)))
    if kind == "время" and not talk.asks_hour(asked) and "часто" not in asked:
        return _when(text, words)
    if "номер" in bases and not (re.search(r"\d", text) or any(
            word_forms.is_count(word) and "Anum" not in str(word_forms.best_tag(word)) for word in words)):
        return False
    if kind not in ("имя", "кто") and not called:
        return kind == "предмет" or talk.answers(question, text, same)
    capital = {word.lower() for word in re.findall(r"(?<=[а-яё,] )[А-ЯЁ][а-яё]+", text)}
    someone = [i for i, word in enumerate(words) if (word in capital or word_forms.is_name(word) or word_forms.is_person(word))
               and not any(same(other, word) for other in asked)]
    if kind == "кто" and not called:
        return bool(someone)
    # Имя — это «зовут Пират» или имя сразу за тем, о ком спросили: «у пасечника Захара».
    return bool(someone) and (any(word in ("зовут", "звать", "звали", "кличка", "имя", "фамилия") for word in words)
                              or any(i and any(same(other, words[i - 1]) for other in asked) and (words[i] in capital or word_forms.is_name(words[i]))
                                     for i in someone)) and ("фамилия" not in called or "фамилия" in words or len(someone) > 1)


def _is_price(text):
    """Число, которое может быть ценой: «отдал 2300», «290 отдали», «640 злотых», а не «5 дюбелей» и не «23 июля»."""
    words = re.findall(r"\d+|[а-яёa-z]+", str(text).lower())
    for word, after in zip(words, words[1:] + [""]):
        if word.isdigit() and (not word_forms.is_noun(after) or re.match(r"злот|зл$|руб|р$|евро|доллар|грив|тенге|тыс|млн|миллион", after)):
            return True
    return False


def _when(text, words):
    """Названо время, а не любое число: «в июле», «в 9:30», «двадцатого», но не «77 градусов»."""
    if _TIMES.search(text.lower()):
        return True
    return any(word_forms.lemma(word) in talk.DAYS | talk.MONTHS | talk.MOMENTS or word in ("завтра", "послезавтра", "утром", "днём", "вечером", "ночью",
               "летом", "осенью", "зимой", "весной", "ежедневно", "вчера", "сегодня") or "Anum" in str(word_forms.best_tag(word))
               and {"gent", "accs", "datv"} & word_forms.cases(word) for word in words)


def is_mine(text, same=lambda first, second: False, question=""):
    """Рассказано о себе: «мне», «у меня», «езжу», просто «купил». «Соня боится уколов» — уже нет."""
    words = talk.words_of(text)
    if ME & set(words):
        return True
    asked = talk.words_of(question)
    tags = [word_forms.best_tag(word) for word in words]
    verbs = [str(tag) for tag in tags if tag is not None and str(tag.POS) in ("VERB", "PRED")]
    if any("1per" in tag for tag in verbs):
        return True
    people = [word for word in words if (word_forms.is_name(word) or word_forms.is_person(word)) and not any(same(other, word) for other in asked)]
    if any("nomn" in word_forms.cases(word) for word in people):
        return False
    # Дневник ведут от первого лица, поэтому «купил» — это я; «перенесли автобусы» — нет.
    if any("past" in tag and "sing" in tag for tag in verbs):
        return True
    return not any("gent" in word_forms.cases(word) for word in people) and not (verbs and all("plur" in tag for tag in verbs))
