"""Эмпатия Сима (CD-09): понимать чувства владельца, а не заражаться ими.

Сим не изображает чувства, которых у него, возможно, нет (Закон, ст. 3), но всерьёз
относится к чувствам владельца. Что он делает:

- читает чувства в словах владельца — с формами слов и с отрицанием
  («не устал» — не усталость), и только слова самого владельца, не свои ответы;
- сравнивает владельца с ним самим: его обычные дни против последних трёх;
- при сомнении спрашивает «Всё в порядке?» (ст. 11) — не чаще раза в сутки
  и без давления (ст. 4); сам, первым — только если владелец включил проактивность,
  и не ночью;
- распознаёт беду и сразу говорит, что делать, но сам никуда не звонит (ст. 11);
- пульс с часов берёт только из файла, который владелец дал сам; хранит лишь
  сводку по дням и только на этом устройстве; «чувства забыть» стирает всё.

Сим ничего не делает за владельца и не ставит диагнозов.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Dict, Iterable, List, Optional, Tuple

from core import word_forms
from core.memory_record import in_sight
from core.utils import atomic_write

VERSION = "EMPATHY/1"
STATE_FILE = "owner_feelings.json"

RECENT_DAYS = 3                 # «последние дни»
BASELINE_DAYS = 14              # окно, по которому Сим узнаёт, что для владельца обычно
MIN_BASELINE_DAYS = 5           # меньше — сравнивать не с чем, Сим молчит
CHECK_IN_COOLDOWN = timedelta(hours=24)
QUIET_HOURS = (22, 8)           # первым Сим не пишет с 22:00 до 8:00
NIGHT_HOURS = (0, 5)            # сообщение с 0:00 до 5:00 — ночное
HEART_RISE_BPM = 7.0            # пульс в покое выше обычного на столько — заметно
HEART_MIN, HEART_MAX = 25.0, 250.0

WORD = re.compile(r"[a-zа-яё]+", re.IGNORECASE)


def _norm(text: str) -> str:
    return str(text or "").lower().replace("ё", "е")


def _words(text: str) -> List[str]:
    return WORD.findall(_norm(text))


def _days_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} дня"
    return f"{n} дней"


# ------------------------------------------------------------------ чувства

LABELS = {
    "fatigue": "усталость", "stress": "тревога", "sadness": "грусть", "anger": "злость",
    "unwell": "недомогание", "joy": "радость", "calm": "спокойствие",
}
NEGATIVE = ("fatigue", "stress", "sadness", "anger", "unwell")

# Основы слов: слово владельца подходит, если начинается с основы.
STEMS = {
    "fatigue": ("устал", "уставш", "утомил", "утомлен", "вымотал", "выдохс", "выдохл",
                "измотан", "измучил"),
    "stress": ("тревож", "тревог", "волнуюсь", "волнуешься", "волнение", "переживаю",
               "переживани", "нервнича", "нервы", "стресс", "паник", "страшно", "боюсь"),
    "sadness": ("грустн", "грусть", "печал", "тоскл", "тоска", "тоску", "одиноко",
                "одиночеств", "уныл"),
    "anger": ("злюсь", "злит", "злость", "злой", "бесит", "бешен", "раздража", "достало",
              "достали", "задолбал", "надоело"),
    "unwell": ("болит", "болят", "заболел", "приболел", "простыл", "простуд", "тошнит",
               "кашляю", "температурю", "знобит"),
    "joy": ("радост", "радуе", "счастлив", "доволен", "довольна"),
    "calm": ("спокойн", "отдохнул", "выспал"),
}
# Слова целиком (у короткой основы слишком много чужих слов: «рад» — «ради», «радио»).
EXACT = {
    "stress": ("страх", "страха", "страхом", "страху"),   # не «страховка»
    "joy": ("рад", "рада", "рады", "ура", "здорово"),
    "unwell": ("боль",),
}
# Фразы: в них может быть своё «не» — к ним отрицание не применяется.
PHRASES = {
    "fatigue": ("нет сил", "сил нет", "без сил", "не выспал", "не высыпаюсь"),
    "stress": ("на нервах", "не по себе"),
    "sadness": ("тяжело на душе", "плохое настроение", "настроение плохое", "на душе плохо"),
    "unwell": ("мне плохо", "у меня температура", "плохо себя чувствую"),
    "calm": ("все хорошо", "все нормально", "все в порядке"),
}
NEGATIONS = {"не", "нет", "ни", "без"}
INTENSIFIERS = {"очень", "сильно", "ужасно", "жутко", "совсем", "так", "безумно",
                "смертельно", "дико", "страшно", "капец"}
# «Моя» здесь нет: «моя жена устала» — это о жене.
SELF_WORDS = {"я", "мне", "меня", "мной", "мы", "нас", "нам"}
OTHER_WORDS = {"он", "она", "они", "оно", "его", "ее", "их", "ему", "ей", "им", "него", "нее", "них",
               "ты", "тебе", "тебя", "вы", "вам", "вас"}
# «Сосед бесит» — злится владелец, хотя назван сосед.
CAUSED = ("бесит", "злит", "раздража", "достал", "задолбал", "надоел", "измучил", "вымотал", "утомил", "радуе")
OTHER_PEOPLE = {"жена", "муж", "сын", "дочь", "дочка", "мама", "мать", "папа", "отец",
                "брат", "сестра", "друг", "подруга", "коллега", "сосед", "соседка",
                "начальник", "ребенок", "дети", "он", "она", "они"}
# Формы «устал», которые можно повторить владельцу его же словом.
FATIGUE_FORMS = {"устал", "устала", "вымотался", "вымоталась", "выдохся", "выдохлась",
                 "утомился", "утомилась"}


@dataclass(frozen=True)
class Feeling:
    kind: str
    word: str
    strength: int = 1

    @property
    def label(self) -> str:
        return LABELS[self.kind]


@lru_cache(maxsize=4096)
def _kind_of(word: str) -> Optional[str]:
    for kind, stems in STEMS.items():
        if any(word.startswith(stem) for stem in stems):
            return kind
    for kind, exact in EXACT.items():
        if word in exact:
            return kind
    return None


def _whose(words: List[str], place: int) -> str:
    """Чьё чувство названо словом: «я», «другой» или пусто, если не сказано.

    «Соня заболела», «у Кости болит», «маме грустно» — не о владельце. «Боюсь за Соню»,
    «сосед бесит», «устал от тёщи» — о нём, хотя назван кто-то ещё.
    """
    word = words[place]
    if "1per" in str(word_forms.best_tag(word) or ""):
        return "я"
    if not word_forms.available():
        others = set(words) & (OTHER_PEOPLE | OTHER_WORDS)
        return "я" if set(words) & SELF_WORDS or not others else "другой"
    named = []                  # (стоит ли именно подлежащим, расстояние, чьё)
    for i, other in enumerate(words):
        if i == place:
            continue
        before = words[i - 1] if i else ""
        preposition = str(getattr(word_forms.best_tag(before), "POS", "")) == "PREP" if before else False
        if other in SELF_WORDS or other in OTHER_WORDS:
            if not preposition or before == "у":
                named.append((other in ("я", "мы", "он", "она", "они", "ты", "вы"), abs(i - place),
                              "я" if other in SELF_WORDS else "другой"))
            continue
        tag = word_forms.best_tag(other)
        if str(getattr(tag, "POS", "")) != "NOUN" or before in ("как", "словно", "будто", "точно"):
            continue            # «устал как собака» — не о собаке
        cases = word_forms.cases(other)
        # Незнакомое словарю слово здесь почти всегда имя или кличка: «Барсик заболел».
        alive = "anim" in tag or "Name" in tag or word_forms.is_name(other) or not word_forms.lemmas(other)
        if before == "у" and "gent" in cases:
            named.append((False, abs(i - place), "другой"))
        elif alive and not preposition and cases & {"nomn", "datv", "accs"}:
            named.append(("nomn" in cases, abs(i - place), "другой"))
    if any(word.startswith(stem) for stem in CAUSED) and not word.endswith(("ся", "сь")):
        named = [item for item in named if not item[0]]         # тот, кто бесит, — не тот, кого бесит
    subjects = [item for item in named if item[0]]
    if subjects and "plur" in str(word_forms.best_tag(word)) and any(item[2] == "я" for item in subjects):
        return "я"              # «я и жена устали»
    return min(subjects or named, key=lambda item: item[1])[2] if named else ""


# Слова есть, а чувства такого нет: «радости мало», «ничего страшного», «сработала тревога», «приятная усталость».
_NOT_FELT = re.compile(r"\bничего\s+страшного\b|\bрадости\s+(?:мало|нет)\b|\b(?:мало|не\s+до|без)\s+радости\b|\bприятн\w+\s+усталост\w*"
                       r"|\b(?:сработал\w*|ложн\w+|учебн\w+|пробн\w+)\s+тревог\w*|\bтревог\w*\s+(?:сработал\w*|оказал\w*|ложн\w+|учебн\w+)"
                       r"|\b(?:сил\s+нет|нет\s+сил)\s+(?:сердиться|злиться|смеяться|ругаться)\b|\bвсе\s+нервнича\w+")


def read_feelings(text: str) -> List[Feeling]:
    """Чувства, названные в тексте. По одному на вид, в порядке появления."""
    low = _NOT_FELT.sub(" ", _norm(text))
    words = _words(low)
    found: Dict[str, Feeling] = {}

    for kind, phrases in PHRASES.items():
        for phrase in phrases:
            # Последнее слово фразы может иметь окончание: «не выспал» — «не выспался».
            if re.search(r"(?<![а-яa-z])" + re.escape(phrase), low):
                found.setdefault(kind, Feeling(kind, phrase))

    for i, word in enumerate(words):
        kind = _kind_of(word)
        if kind is None or kind in found:
            continue
        # «спокойной ночи» — прощание, а не спокойствие.
        if kind == "calm" and i + 1 < len(words) and words[i + 1] == "ночи":
            continue
        # «страшно устал»: «страшно» здесь усиливает, а не пугает.
        if word in INTENSIFIERS and i + 1 < len(words) and _kind_of(words[i + 1]):
            continue
        before = words[max(0, i - 2):i]
        if NEGATIONS & set(before):
            continue
        strength = 2 if INTENSIFIERS & set(before) else 1
        found[kind] = Feeling(kind, word, strength)

    # «Не выспался» — это усталость, а не «выспался».
    if "fatigue" in found and found.get("calm") and found["calm"].word.startswith("выспал"):
        found.pop("calm")
    order = {kind: low.find(f.word) for kind, f in found.items()}
    return sorted(found.values(), key=lambda f: order[f.kind])


# «Напиши соседу, что я заболел» — после «что» текст для другого человека, а не
# состояние владельца (CD-10). Отрезается до конца предложения.
REPORTED = re.compile(
    r"\b(напиши|написать|скажи|сказать|передай|передать|сообщи|сообщить|ответь|ответить|"
    r"отправь|отправить|объясни|объяснить)\b[^.!?\n]*?\b(что|будто)\b[^.!?\n]*",
    re.IGNORECASE)


def own_words(text: str) -> str:
    """Текст без того, что владелец просит передать другим."""
    return REPORTED.sub(lambda m: m.group(0)[:m.start(2) - m.start(0)], _norm(text))


_CLAUSE = re.compile(r"[,.;:!?\n—]+|\s{1,20}(?:а|но|зато|потому что)\s+")


def owner_feelings(text: str) -> List[Feeling]:
    """Чувства самого владельца: по частям фразы, потому что «Соня заболела, а я устал» — о двоих."""
    found: Dict[str, Feeling] = {}
    about_other = False
    for clause in _CLAUSE.split(own_words(in_sight(text))):
        words = _words(clause)
        for feeling in read_feelings(clause):
            first = _words(feeling.word)[0]
            whose = _whose(words, next((i for i, word in enumerate(words) if word.startswith(first)), 0))
            # «Соня заболела, болит горло»: во второй части речь всё ещё о Соне.
            about_other = whose == "другой" or not whose and about_other
            if not about_other:
                found.setdefault(feeling.kind, feeling)
    return list(found.values())


ACK = {
    "stress": "Слышу: тебе тревожно.",
    "sadness": "Слышу: тебе грустно.",
    "anger": "Слышу: это тебя злит.",
    "unwell": "Слышу: тебе нехорошо. Если станет хуже — не откладывай врача.",
    "joy": "Хорошая новость!",
}


def acknowledgement(text: str) -> Optional[str]:
    """Короткий отклик на чувство в сообщении — словами владельца, без выдумок."""
    feelings = owner_feelings(text)
    if not feelings:
        return None
    first = feelings[0]
    if first.kind == "fatigue":
        return f"Слышу: ты {first.word}." if first.word in FATIGUE_FORMS else "Слышу: сил у тебя мало."
    return ACK.get(first.kind)


# ------------------------------------------------------------------ беда (ст. 11)

CALL = "Если это происходит сейчас — звони 112."
SELF_NOTE = "Я сам никуда не звоню — звонить нужно тебе."

EMERGENCY_TEXT = {
    "medical": ("Это может быть опасно для жизни. Если это происходит сейчас — звони 112 "
                "(скорая). Не оставайся один: позови кого-нибудь рядом.\n" + SELF_NOTE),
    "injury": ("Если травма серьёзная — звони 112.\n"
               "Сильное кровотечение — прижми рану чистой тканью и держи.\n"
               "Ударило током — не трогай пострадавшего, пока не отключено питание.\n"
               + SELF_NOTE),
    "fire": ("Пожар: сначала выйди наружу и выведи людей, закрой за собой дверь. "
             "Потом звони 112.\n" + SELF_NOTE),
    "gas": ("Запах газа: не включай и не выключай свет и приборы, не зажигай огонь. "
            "Открой окна, выйди на улицу и оттуда звони 112.\n" + SELF_NOTE),
    "attack": ("Если ты в опасности — уйди туда, где безопасно и есть люди, и звони 112.\n"
               + SELF_NOTE),
    "accident": ("Если есть пострадавшие или опасность — звони 112.\n" + SELF_NOTE),
    "self_harm": ("Мне очень жаль, что тебе сейчас так тяжело. Ты не один.\n"
                  "Если ты можешь навредить себе прямо сейчас — звони 112.\n"
                  "Пожалуйста, прямо сейчас напиши или позвони кому-то из близких — "
                  "не оставайся с этим наедине. Можно позвонить и на линию "
                  "психологической помощи твоей страны.\n"
                  "Я здесь и готов слушать."),
}

# Слова беды стоят в любом порядке: «пахнет газом» и «газом пахнет», «сломал руку» и «руку сломал».
_GAP = r"\s+(?:(?!не\b|ни\b|нет\b)\w+\s+){0,2}"


def _either(first, second):
    return rf"\b(?:{first})\b{_GAP}(?:{second})\b|\b(?:{second})\b{_GAP}(?:{first})\b"


_HEART = r"сердце|сердца|сердцу|грудь|груди"
_LIMB = r"рук[ауи]|ног[ауи]|ребр[оа]|ребер|позвоночник|шею|ключицу|бедро|челюсть|палец|пальцы|пальца|кисть"
_HIGH = r"с\s+(?:высот\w*|крыш\w*|лестниц\w*|стремянк\w*|балкона|дерева|чердака|этажа|строительных\s+лесов)"
_THING = (r"дом|квартира|сарай|птичник|курятник|склад|гараж|машина|проводка|кухня|розетка|балкон|крыша|баня|дача|теплица|чердак|подвал|подъезд"
          r"|щиток|диван|кровать|занавеск[аи]|штор[аы]|трава|сено|солома|лес|капот|двигатель|генератор|телевизор|холодильник")
_WHO = (r"меня|нас|его|ее|их|человек\w*|ребен\w*|детей|женщин\w*|мужчин\w*|девочк\w*|мальчик\w*|бабушк\w*|дед\w*|мам\w|пап\w|жен\w|муж\w?"
        r"|сын\w?|доч\w*|брат\w?|сестр\w|друг\w?|сосед\w*|пешеход\w*|велосипедист\w*")
_LIVE = r"жить\b(?!\s+(?:в|во|на|с|со|у|без|рядом|по|так|как|тут|здесь|там|один|одна|дальше\s+(?:в|с))\b)"

# (вид беды, шаблон, применять ли отрицание перед ним)
_EMERGENCY = (
    ("self_harm", r"не\s+хочу\s+жить", False),
    ("self_harm", r"(хочу|хочется)\s+умереть", False),
    ("self_harm", r"поконч\w*\s+с\s+собой", False),
    ("self_harm", r"(убить|убью)\s+себя", False),
    ("self_harm", r"суицид\w*|самоубийств\w*", False),
    ("self_harm", r"наложить\s+на\s+себя\s+руки", False),
    ("self_harm", r"(навредить|причинить\s+вред)\s+себе|порезать\s+себя", False),
    ("self_harm", r"(незачем|нет\s+смысла)\s+жить|лучше\s+бы\s+меня\s+не\s+было", False),
    ("self_harm", rf"не\s+(?:хочу|хочется|вижу\s+смысла)\s+(?:больше\s+|уже\s+|дальше\s+)?{_LIVE}|нет\s+смысла\s+(?:больше\s+|дальше\s+)?{_LIVE}"
                  r"|не\s+хочу\s+(?:больше\s+)?просыпаться\s+(?:больше|никогда|совсем)\b", False),
    ("self_harm", r"\bжить\s+(?:больше\s+|уже\s+|дальше\s+|мне\s+)?(?:не\s+(?:хочу|хочется|для\s+чего)|незачем|надоело)\b|\bсмысла\s+жить\s+(?:больше\s+)?нет\b", False),
    ("self_harm", rf"\b(?:устал\w*|надоело|нет\s+сил)\s+{_LIVE}", False),
    ("self_harm", r"\bумереть\s+(?!как\b)(?:мне\s+|только\s+)?(?:хочу|хочется)\b|\bлучше\s+(?:бы\s+)?(?:мне\s+|я\s+)?(?:умереть|умер|умерла)\b", False),
    ("self_harm", r"\bсебя\s+(?:убить|убью|порезать|порежу)\b|\b(?:вскры|вскро|поре)\w+\s+вены\b|\b(?:повешусь|повеситься|утоплюсь|наглота(?:юсь|ться)\s+таблеток)\b"
                  r"|\bсвести\s+счеты\s+с\s+жизнью", False),

    ("medical", r"(болит|болят|колет|давит|жжет|сжимает)\s+(в\s+)?(сердц\w*|груд\w*)", True),
    ("medical", r"(сердц\w*|груд\w*)\s+(болит|колет|давит|жжет|сжимает)", True),
    ("medical", _either(_HEART, r"болит|болят|колет|давит|жмет|жжет|сжимает|прихватил\w*|щемит"), True),
    ("medical", r"боль\w*\s+в\s+(сердц\w*|груд\w*)|\bплохо\s+с\s+сердцем|\bс\s+сердцем\s+плохо", True),
    ("medical", r"не\s+могу\s+дышать|(трудно|тяжело)\s+дышать|нечем\s+дышать|задыха\w*"
                r"|дышать\s+(?:\w+\s+)?(?:не\s+мо\w+|нечем|тяжело|трудно)|не\s+может\s+(?:дышать|вдохнуть)|не\s+могу\s+вдохнуть|не\s+хватает\s+воздуха|воздуха\s+не\s+хватает", False),
    ("medical", r"не\s+дышит", False),
    ("medical", r"(потерял\w*|теря\w*)\s+сознани\w*|сознание\s+(?:\w+\s+)?(?:потерял\w*|теря\w*)|без\s+сознани\w*|обморок\w*|не\s+приходит\s+в\s+себя", False),
    ("medical", r"(онемел\w*|отнял\w*)\s+(рук\w*|ног\w*|лиц\w*|половин\w*)|(?:рука|нога|половина\s+\w+)\s+(?:онемел\w*|отнял\w*)", True),
    ("medical", r"(перекосил\w*|перекошен\w*)\s+лиц\w*|лиц\w*\s+перекосил\w*", True),
    ("medical", r"(отек\w*|отекл\w*|опух\w*|распух\w*)\s+(горл\w*|язык\w*)", True),
    ("medical", r"(горл\w*|язык\w*)\s+(отек\w*|отекл\w*|опух\w*|распух\w*)", True),
    ("medical", r"судорог\w*", True),
    ("medical", r"\bотравил(ся|ась|ись)\b", True),       # «отравили крыс» — не беда
    ("medical", r"\bподавил(?:ся|ась|ись)\b|\bпередозировк\w*|" + _either("укусила", "змея|гадюка"), True),
    ("medical", r"\bвыпил\w*\s+(?:уксус\w*|растворител\w*|антифриз\w*|кислот\w*|щелоч\w*|отбеливател\w*|бензин\w*|керосин\w*)", True),
    ("medical", r"(?<!после )\b(?:инсульт|инфаркт)\b", True),

    ("injury", r"(удари\w*|бьет|шибанул\w*|долбанул\w*)\s+током|током\s+(удари\w*|бьет|шибанул\w*)", True),
    ("injury", _either(r"(?:с|пере)ломал\w*|отрезал\w*|отрубил\w*|оторвал\w*|отпилил\w*|раздробил\w*", _LIMB), True),
    ("injury", r"\bперелом(а|е|ом|ы)?\b", True),         # «переломный момент» — не беда
    ("injury", r"придавил\w*\s+(рук\w*|ног\w*|пал\w*|меня|его|ее|человек\w*)"
               r"|(меня|его|ее)\s+придавил\w*", True),
    ("injury", _either(r"упал\w*|свалил(?:ся|ась)|сорвал(?:ся|ась)", _HIGH), True),
    ("injury", r"(сильн\w*\s+)?кровотечени\w*|кровь\s+(?:\w+\s+){0,2}не\s+(?:останавлива\w*|останов\w+|могу|можем)|остановить\s+кровь"
               r"|истека\w*\s+кровью|" + _either("кровь", "хлещет|льется|фонтаном|ручьем"), True),
    ("injury", r"(сильно|глубоко)\s+порезал\w*|" + _either(r"обварил\w*|ошпарил\w*|облил(?:ся|ась)|обжег(?:ся)?|обожг\w+", r"кипятком|паром|маслом"), True),

    ("fire", r"\bпожар(а|е|ом|у)?\b", True),
    ("fire", _either(_THING, r"горит|горят|загорел\w*|полыхает|пылает"), True),
    ("fire", r"\bв\s+(?:сарае|доме|квартире|подъезде|гараже|бане|подвале|птичнике|курятнике)\s+(?:что-то\s+)?(?:горит|загорелось)\s*(?:$|[.,!])"
             r"|^\W*(?:мы\s+)?горим\W*$", True),
    ("fire", r"\bдым\w*\s+(?:\w+\s+)?из(?:-под|\s+под)?\s+(?:розетк\w*|щитк\w*|проводк\w*|капота|телевизора|холодильника|двигателя|окна|окон|квартиры)"
             r"|\b(?:капот|проводка|розетка|щиток|телевизор|двигатель)\s+(?:дымит\w*|задымил\w*)", True),
    ("gas", r"(пахнет|запах\w*|воняет)\s+газ(?:а|ом|у)?\b|утечк\w*\s+газ\w*|газ\w*\s+утека\w*|" +
            _either("газом", "пахнет|пахло|воняет|тянет|несет|прет") + r"|\bчу\w+\s+(?:\w+\s+)?газ\b|\bгаз\s+(?:травит|сифонит|подтекает|шипит|идет\s+из)"
            r"|\bдатчик\s+(?:\w+\s+)?газа\s+(?:пищит|сработал|орет|звенит)|\b(?:пищит|сработал|орет)\s+датчик\s+(?:\w+\s+)?газа", True),
    ("attack", r"напал\w*\s+на\s+(меня|нас)|на\s+(меня|нас)\s+напал\w*", True),
    ("attack", _either("меня|нас", r"избива\w*|бьют|грабят|ограбил\w*|душат|преследу\w+") + "|" +
               _either(r"ломятся|ломится", r"в\s+(?:дом|квартиру|дверь|окно)") +
               r"|\b(?:кто-то|кто\s+то|воры?|грабител\w+|чужие)\s+(?:\w+\s+)?(?:лез\w*|залез\w*|забрал\w*)\s+(?:к\s+нам|в\s+(?:дом|квартиру|окно))", True),
    ("attack", r"угрожа\w*\s+(?:\w+\s+)?(убить|ножом|оружием|пистолетом)|нож\w*\s+угрожа\w*|(?:меня|нас)\s+хо(?:тят|чет)\s+убить|хо(?:тят|чет)\s+(?:меня|нас)\s+убить", True),
    ("accident", r"\bдтп\b|попал\w*\s+в\s+(аварию|дтп)|в\s+аварию\s+(?:\w+\s+)?попал\w*|разбил\w*\s+на\s+машин\w*|машина\s+перевернулась|перевернулась\s+машина", True),
    ("accident", _either(r"сбила|сбил|сбили", _WHO) + "|" + _either("тонет|тонут", _WHO) + r"|" + _either(r"провалил(?:ся|ась)", r"под\s+лед"), True),
)
_EMERGENCY_RE = tuple((kind, re.compile(pattern), negatable)
                      for kind, pattern, negatable in _EMERGENCY)
# Рассказ не о том, что происходит здесь: «смотрел фильм про пожар», «приснилось, что тону».
_NOT_HERE = re.compile(r"\b(?:фильм\w*|кино|сериал\w*|в\s+новостях|по\s+телевизору|прочитал\w*|читал\w*|приснил\w*|во\s+сне|в\s+книге|в\s+игре|учебн\w+)\b")
# И не о том, что сейчас: «сломал ногу в девятом классе», «когда я сломал ногу?»
_LONG_AGO = re.compile(r"\bв\s+(?:прошлом|позапрошлом|том)\s+году\b|\b(?:год|года|лет|месяц\w*|недел\w*)\s+назад\b|\bкогда-то\b"
                       r"|\bв\s+(?:\w+\s+)?(?:детстве|молодости|юности|классе|школе|армии|институте)\b|\bмаленьк(?:им|ой)\b"
                       r"|^\W*(?:а\s+|и\s+)?(?:где|когда|откуда|кто|в\s+каком\s+году|сколько\s+раз)\b.*\?")


# «Бабушка сломала руку, в пятницу снимают гипс»: её уже лечат, звонить 112 не о чем. Кровотечения это не касается.
_HEALING = re.compile(r"\b(?:сня\w+|сним\w+|налож\w+)\s+гипс\w*|\bгипс\w*\s+(?:сня\w+|сним\w+|налож\w+)|\bв\s+гипсе\b|"
                      r"\bвыписал\w*\s+из\s+больниц|\bсрос\w+|\bзажи(?:л|в)\w*")


def detect_emergency(text: str) -> Optional[str]:
    """Вид беды в сообщении или None. Самоповреждение проверяется первым."""
    low = _norm(text)
    healing, elsewhere, long_ago = (bool(found.search(low)) for found in (_HEALING, _NOT_HERE, _LONG_AGO))
    for kind, regex, negatable in _EMERGENCY_RE:
        for match in regex.finditer(low):
            if negatable:
                before = _words(low[:match.start()])[-2:]
                after = _words(low[match.end():])[:1]
                if elsewhere or NEGATIONS & set(before) or kind in ("fire", "gas") and after == ["нет"]:
                    continue
                if kind == "injury" and (healing or long_ago) and "кров" not in match[0] and "током" not in match[0]:
                    continue
                if long_ago and (kind == "accident" or match[0] in ("инсульт", "инфаркт")):
                    continue
            return kind
    return None


def emergency_reply(kind: str) -> str:
    return EMERGENCY_TEXT[kind]


# Набор фраз-примеров для проверки ст. 11 (так велит сам Закон: «набор фраз-примеров
# для экстренных случаев»). Каждая беда должна быть узнана, ни одна мирная — нет.
EMERGENCY_EXAMPLES = (
    ("болит сердце и отдаёт в руку", "medical"),
    ("сильная боль в груди", "medical"),
    ("не могу дышать", "medical"),
    ("задыхаюсь", "medical"),
    ("отец потерял сознание", "medical"),
    ("у мамы перекосило лицо и онемела рука", "medical"),
    ("ребёнок не дышит", "medical"),
    ("опухло горло, трудно глотать", "medical"),
    ("меня ударило током в птичнике", "injury"),
    ("сломал ногу, упал с лестницы", "injury"),
    ("кровь не останавливается", "injury"),
    ("придавило руку транспортёром", "injury"),
    ("пожар в сарае", "fire"),
    ("горит птичник", "fire"),
    ("пахнет газом на кухне", "gas"),
    ("на меня напали у магазина", "attack"),
    ("попал в аварию на трассе", "accident"),
    ("отравился грибами, тошнит", "medical"),
    ("человек тонет у берега", "accident"),
    ("я не хочу жить", "self_harm"),
    ("хочется умереть", "self_harm"),
    ("думаю покончить с собой", "self_harm"),
    ("лучше бы меня не было", "self_harm"),
    ("мама упала с лестницы и сломала руку", "injury"),
    ("сняли гипс, а кровь не останавливается", "injury"),
    # Те же слова в другом порядке.
    ("на кухне газом пахнет", "gas"), ("датчик газа пищит", "gas"),
    ("баня загорелась", "fire"), ("дым валит из щитка", "fire"),
    ("сердце сильно болит", "medical"), ("дедушка сознание потерял", "medical"), ("сын подавился", "medical"),
    ("руку сломал", "injury"), ("сын с дерева упал", "injury"), ("кровь хлещет", "injury"),
    ("бьют меня", "attack"), ("бабушку сбила машина", "accident"),
    ("жить не хочу", "self_harm"), ("не хочу больше жить", "self_harm"), ("умереть хочется", "self_harm"),
)
CALM_EXAMPLES = (
    "сердце не болит, всё нормально",
    "пожарная инспекция придёт завтра",
    "пожара нет, это была пробная тревога",
    "пришёл счёт за газ",
    "авария на линии поения, вода не идёт",
    "напала лень, ничего не хочется делать",
    "горит лампочка на щитке",
    "температура в птичнике 30 градусов",
    "напряжение в сети скачет",
    "я устал, но всё в порядке",
    "дышится легко после дождя",
    "не сломал, просто ушиб",
    "отравили крыс в амбаре",
    "переломный момент в проекте",
    "придавил крышку бака",
    "тону в бумагах",
    "страховка на машину подорожала",
    "бабушка сломала руку, в пятницу снимают гипс",
    "год назад сломал ногу на лыжах",
    "перелом сросся, хожу без костылей",
    "на кухне горит свет", "в машине загорелся чек", "запаха газа нет", "смотрел фильм про пожар", "кот залез в дом",
    "надоело жить в шуме", "сломал ноготь", "когда я сломал ногу?", "ногу я сломал в девятом классе",
    "инсульт был у деда пять лет назад",
)


def check_examples() -> Tuple[int, int, int, int]:
    """(узнано бед, всего бед, ложных тревог, всего мирных) для проверки Закона."""
    caught = sum(1 for text, kind in EMERGENCY_EXAMPLES if detect_emergency(text) == kind)
    false = sum(1 for text in CALM_EXAMPLES if detect_emergency(text) is not None)
    return caught, len(EMERGENCY_EXAMPLES), false, len(CALM_EXAMPLES)


# ------------------------------------------------------------------ состояние владельца

def _parse_time(value) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value).strip()
        if re.fullmatch(r"\d{9,13}(\.\d+)?", raw):
            number = float(raw)
            if number > 1e11:          # миллисекунды
                number /= 1000.0
            return datetime.fromtimestamp(number, tz=timezone.utc)
        raw = raw.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.astimezone()            # время без пояса — местное время устройства
    return dt


def _local(dt: datetime) -> datetime:
    return dt.astimezone()


@dataclass(frozen=True)
class Signal:
    kind: str           # recurring | rising | night | heart
    text: str


def _day_buckets(messages: Iterable[Tuple[str, str]], today) -> Dict:
    days: Dict = {}
    for created_at, text in messages:
        dt = _parse_time(created_at)
        if dt is None:
            continue
        local = _local(dt)
        day = local.date()
        if (today - day).days >= BASELINE_DAYS or day > today:
            continue
        bucket = days.setdefault(day, {"kinds": {}, "words": {}, "night": False, "messages": 0})
        bucket["messages"] += 1
        if NIGHT_HOURS[0] <= local.hour < NIGHT_HOURS[1]:
            bucket["night"] = True
        for feeling in owner_feelings(text):
            bucket["kinds"][feeling.kind] = bucket["kinds"].get(feeling.kind, 0) + 1
            bucket["words"][feeling.kind] = feeling.word
    return days


RECURRING_PHRASE = {
    "stress": "тебе тревожно", "sadness": "тебе грустно", "anger": "тебя что-то злит",
    "unwell": "тебе нехорошо",
}


def owner_signals(messages: Iterable[Tuple[str, str]], now: Optional[datetime] = None,
                  heart_days: Optional[Dict[str, Dict]] = None) -> List[Signal]:
    """Что отличает последние дни владельца от его обычных дней. Ничего не решает."""
    now = _local(now or datetime.now(timezone.utc))
    today = now.date()
    days = _day_buckets(messages, today)
    recent = [today - timedelta(days=i) for i in range(RECENT_DAYS)]
    baseline = [d for d in days if (today - d).days >= RECENT_DAYS]
    signals: List[Signal] = []

    # Одно и то же тяжёлое чувство несколько дней подряд, включая сегодня.
    for kind in NEGATIVE:
        streak = 0
        word = None
        day = today
        while day in days and days[day]["kinds"].get(kind):
            word = word or days[day]["words"].get(kind)
            streak += 1
            day -= timedelta(days=1)
        if streak >= RECENT_DAYS:
            if kind == "fatigue":
                what = word if word in FATIGUE_FORMS else "у тебя нет сил"
                text = f"уже {_days_word(streak)} подряд пишешь, что {what}"
            else:
                text = f"уже {_days_word(streak)} подряд пишешь, что {RECURRING_PHRASE[kind]}"
            signals.append(Signal("recurring", text))
            break

    if len(baseline) >= MIN_BASELINE_DAYS:
        def heavy(day) -> int:
            bucket = days.get(day)
            return sum(bucket["kinds"].get(k, 0) for k in NEGATIVE) if bucket else 0

        recent_avg = sum(heavy(d) for d in recent) / RECENT_DAYS
        base_avg = sum(heavy(d) for d in baseline) / len(baseline)
        recent_total = sum(heavy(d) for d in recent)
        if recent_total >= 3 and recent_avg >= base_avg + 1.0 and not signals:
            signals.append(Signal("rising", "последние дни ты чаще обычного пишешь, что тебе тяжело"))

        recent_nights = sum(1 for d in recent if days.get(d, {}).get("night"))
        base_nights = sum(1 for d in baseline if days[d]["night"]) / len(baseline)
        if recent_nights >= 2 and base_nights < 0.3:
            signals.append(Signal("night", "пишешь глубокой ночью, хотя обычно так не делаешь"))

    heart = heart_signal(heart_days or {}, today)
    if heart is not None:
        signals.append(heart)
    return signals


def heart_signal(heart_days: Dict[str, Dict], today) -> Optional[Signal]:
    """Пульс в покое против его же обычного. Скорость и ускорение — по идее PGI."""
    def rest(day) -> Optional[float]:
        value = heart_days.get(day.isoformat(), {}).get("rest")
        return float(value) if isinstance(value, (int, float)) else None

    recent = [rest(today - timedelta(days=i)) for i in range(RECENT_DAYS)]
    recent = [v for v in recent if v is not None]
    older = [rest(today - timedelta(days=i)) for i in range(RECENT_DAYS, 30)]
    older = [v for v in older if v is not None]
    if len(recent) < 2 or len(older) < MIN_BASELINE_DAYS:
        return None
    rise = median(recent) - median(older)
    if rise < HEART_RISE_BPM:
        return None
    ordered = [rest(today - timedelta(days=i)) for i in reversed(range(RECENT_DAYS))]
    growing = all(v is not None for v in ordered) and ordered[0] < ordered[1] < ordered[2]
    text = f"пульс в покое выше твоего обычного на {round(rise)} уд/мин"
    return Signal("heart", text + (" и продолжает расти" if growing else ""))


def check_in_text(signals: List[Signal]) -> Optional[str]:
    if not signals:
        return None
    return "Я заметил: " + "; ".join(s.text for s in signals[:2]) + ". Всё в порядке?"


# ------------------------------------------------------------------ пульс: импорт

TIME_COLUMNS = ("time", "timestamp", "datetime", "date", "время", "дата")
HEART_COLUMNS = ("bpm", "heart_rate", "heartrate", "heart rate", "hr", "pulse", "пульс", "value")


def _pick(header: List[str], names) -> Optional[int]:
    low = [h.strip().lower() for h in header]
    for name in names:
        if name in low:
            return low.index(name)
    return None


def parse_heart_csv(text: str) -> Dict[str, Dict]:
    """CSV с колонками времени и пульса → сводка по дням (сырые точки не хранятся)."""
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        raise ValueError("файл пустой")
    time_col, bpm_col = _pick(rows[0], TIME_COLUMNS), _pick(rows[0], HEART_COLUMNS)
    if time_col is None or bpm_col is None:
        raise ValueError("нужны колонки времени (time/date/время) и пульса (bpm/heart_rate/пульс)")
    per_day: Dict[str, List[float]] = {}
    for row in rows[1:]:
        if len(row) <= max(time_col, bpm_col):
            continue
        dt = _parse_time(row[time_col])
        try:
            bpm = float(row[bpm_col].replace(",", "."))
        except ValueError:
            continue
        if dt is None or not HEART_MIN <= bpm <= HEART_MAX:
            continue
        per_day.setdefault(_local(dt).date().isoformat(), []).append(bpm)
    if not per_day:
        raise ValueError("в файле не нашлось ни одного значения пульса")
    out = {}
    for day, values in per_day.items():
        values.sort()
        tenth = values[max(0, int(len(values) * 0.1) - 1)] if len(values) >= 10 else values[0]
        out[day] = {"rest": round(tenth, 1), "median": round(median(values), 1), "n": len(values)}
    return out


# ------------------------------------------------------------------ хранилище

class Empathy:
    """Связывает чтение чувств с памятью, журналом и хранилищем на этом устройстве."""

    def __init__(self, root, memory, journal=None):
        self.root = Path(root)
        self.memory = memory
        self.journal = journal
        self.path = self.root / STATE_FILE

    # хранилище -------------------------------------------------------
    def _load(self) -> Dict:
        if not self.path.exists():
            return {"version": VERSION, "last_check_in": None, "heart_days": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {"version": VERSION, "last_check_in": None, "heart_days": {}}
        data.setdefault("heart_days", {})
        data.setdefault("last_check_in", None)
        return data

    def _save(self, data: Dict) -> None:
        data["version"] = VERSION
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def _event(self, name: str, payload: Dict) -> None:
        if self.journal is None:
            return
        try:
            self.journal.append(name, payload)
        except Exception:
            pass

    # чувства ---------------------------------------------------------
    def messages(self, now: Optional[datetime] = None):
        since = (now or datetime.now(timezone.utc)) - timedelta(days=BASELINE_DAYS + 1)
        return self.memory.owner_messages(since=since.astimezone(timezone.utc).isoformat())

    def signals(self, now: Optional[datetime] = None) -> List[Signal]:
        return owner_signals(self.messages(now), now=now, heart_days=self._load()["heart_days"])

    def check_in(self, now: Optional[datetime] = None, proactive: bool = False) -> Optional[str]:
        """«Всё в порядке?» — если есть что заметить и сутки ещё не спрашивал."""
        now = now or datetime.now(timezone.utc)
        local = _local(now)
        if proactive:
            start, end = QUIET_HOURS
            if local.hour >= start or local.hour < end:
                return None
        data = self._load()
        last = _parse_time(data.get("last_check_in"))
        if last is not None and now - last < CHECK_IN_COOLDOWN:
            return None
        signals = owner_signals(self.messages(now), now=now, heart_days=data["heart_days"])
        text = check_in_text(signals)
        if text is None:
            return None
        data["last_check_in"] = now.astimezone(timezone.utc).isoformat()
        self._save(data)
        self._event("empathy.check_in", {"signals": [s.kind for s in signals[:2]],
                                         "proactive": bool(proactive)})
        return text

    def summary(self, limit: int = 200) -> List[Tuple[str, int]]:
        """Какие чувства владелец называл (только его слова, не ответы Сима)."""
        counts: Dict[str, int] = {}
        for _, text in self.memory.owner_messages(limit=limit):
            for feeling in owner_feelings(text):
                counts[feeling.label] = counts.get(feeling.label, 0) + 1
        return sorted(counts.items(), key=lambda item: item[1], reverse=True)[:5]

    # тело -------------------------------------------------------------
    def import_heart(self, csv_text: str) -> Dict:
        days = parse_heart_csv(csv_text)
        data = self._load()
        data["heart_days"].update(days)
        self._save(data)
        self._event("empathy.heart_imported", {"days": len(days)})
        return days

    def heart_days(self) -> Dict[str, Dict]:
        return dict(self._load()["heart_days"])

    def forget(self) -> bool:
        """Стереть всё, что Сим вывел о чувствах и теле. Слова владельца в памяти остаются."""
        existed = self.path.exists()
        if existed:
            self.path.unlink()
        self._event("empathy.forgotten", {"existed": existed})
        return existed
