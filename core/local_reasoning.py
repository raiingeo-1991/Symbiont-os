"""Локальное рассуждение Сима: правила из памяти + факты -> выводы.

Детерминированно и объяснимо, без LLM (Закон: ядро отвечает без LLM).
Сим только сообщает, что следует из правил; ничего не исполняет сам.

Что умеет:
- правила вида «если/когда/при УСЛОВИЕ, (то) СЛЕДСТВИЕ» и «СЛЕДСТВИЕ, если УСЛОВИЕ»;
- любые объекты: «насос Гамма», «корпус 3», «сервер Бета», «котёл»;
- числа: ниже/выше/не ниже/не выше/равно, а также < > <= >= =; единицы %, °, бар, л, кг...;
- формы слов («перегрев» = «перегрелся»), простые синонимы («упало» = «падение»);
- отрицание («не отключено», «нет воды») и неопределённость («возможно»);
- самый новый факт об объекте решает, старый не перебивает новый;
- цепочки: следствие одного правила становится фактом для другого;
- связь с вопросом: отвечает только если вопрос касается правила;
- честный ответ, если данных нет, они противоречат условию или устарели.
"""

import hashlib
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache

from core import empathy, frames, trust, word_forms
from core.memory_record import in_sight, thought
from core.asking import is_question, news  # noqa: F401  вопрос узнаётся там, а спрашивают об этом отсюда

# ------------------------------------------------------------
# Слова
# ------------------------------------------------------------

TOKEN_RE = re.compile(r"-?\d+(?:[.,]\d+)?|[a-zа-яё]+|[%°]|<=|>=|[<>=≤≥]", re.IGNORECASE)

STOP = {
    "при", "если", "когда", "то", "в", "во", "на", "из", "у", "с", "со", "к", "ко",
    "по", "за", "от", "до", "для", "и", "а", "но", "или", "же", "ли", "бы",
    "сейчас", "уже", "текущий", "текущая", "текущее", "текущие", "здании", "здание",
    "факт", "это", "этот", "эта", "эти", "все", "всё", "был", "была", "было", "были",
    "будет", "будут", "становится", "стал", "стала", "стало", "станет", "составляет",
    "составил", "составила", "равен", "равна", "равно", "около", "примерно", "случае",
    "опускается", "поднимается", "снова", "очень", "его", "её", "ее", "их", "там",
    "тут", "здесь", "нужно", "надо", "должен", "должна", "должно", "сегодня", "теперь",
    "что", "как", "так", "который", "которая", "которое", "о", "об",
}
NEGATIONS = {"не", "нет", "без"}
UNKNOWN_MARKERS = {"возможно", "предположительно", "вероятно", "кажется",
                   "наверное", "похоже", "видимо"}
QUESTION_WORDS = {"почему", "зачем", "что", "какой", "какая", "какие", "ли", "будет",
                  "ли", "скажи", "проверь", "посмотри", "объясни"}

# Корни-синонимы: слово -> смысловой корень. Пары up/down и on/off противоположны.
LEXICON = (
    ("обесточ", "off"), ("отключ", "off"), ("выключ", "off"),
    ("включ", "on"),
    ("упа", "down"), ("упал", "down"), ("паден", "down"), ("пада", "down"),
    ("сниж", "down"), ("сниз", "down"), ("пониж", "down"), ("пониз", "down"),
    ("уменьш", "down"),
    ("рост", "up"), ("вырос", "up"), ("раст", "up"), ("повыш", "up"),
    ("повыс", "up"), ("увелич", "up"),
    ("останов", "stop"), ("остановл", "stop"), ("прекращ", "stop"),
    ("перегре", "overheat"),
)
OPPOSITE = {"off": "on", "on": "off", "up": "down", "down": "up"}

ENTITY_NOUNS = (
    "сервер", "устройств", "насос", "корпус", "котел", "датчик", "поилк", "лини",
    "птичник", "склад", "бак", "вентилятор", "генератор", "аккумулятор", "цех",
    "зон", "камер", "комнат", "машин", "станци", "узел", "узл", "модул", "телефон",
    "компьютер", "кормушк", "клапан", "помещени", "этаж", "секци", "блок",
    "фильтр", "трубопровод", "резервуар", "емкост", "холодильник", "инкубатор",
    "контроллер", "роутер", "кормораздач", "ворот", "двигател", "мотор", "бункер",
    "транспортер", "конвейер", "печ", "нагревател", "охладител", "компрессор",
)

UNITS = (
    ("процент", "%"), ("%", "%"), ("градус", "°"), ("°", "°"), ("бар", "бар"),
    ("атм", "атм"), ("литр", "л"), ("л", "л"), ("килограмм", "кг"), ("кг", "кг"),
    ("тонн", "т"), ("метр", "м"), ("вольт", "в"), ("ампер", "а"), ("час", "ч"),
    ("минут", "мин"), ("секунд", "с"), ("штук", "шт"), ("шт", "шт"),
)

COMPARATORS = (
    (("не", "ниже"), ">="), (("не", "меньше"), ">="), (("не", "менее"), ">="),
    (("не", "выше"), "<="), (("не", "больше"), "<="), (("не", "более"), "<="),
    (("ниже",), "<"), (("меньше",), "<"), (("менее",), "<"),
    (("выше",), ">"), (("больше",), ">"), (("более",), ">"), (("превышает",), ">"),
    (("превысит",), ">"), (("превысила",), ">"), (("превысил",), ">"),
    (("равно",), "="), (("равен",), "="), (("равна",), "="),
    (("<=",), "<="), ((">=",), ">="), (("≤",), "<="), (("≥",), ">="),
    (("<",), "<"), ((">",), ">"), (("=",), "="),
)
OP_TEXT = {"<": "<", ">": ">", "<=": "≤", ">=": "≥", "=": "="}
# CD-11: слово сравнения — не имя объекта («в птичнике выше 30» — не объект «Выше»).
COMPARATOR_WORDS = {w for words, _ in COMPARATORS for w in words if w.isalpha() and w != "не"}

GENERIC_INTENT = ("проверь", "правил", "вывод", "что будет", "что произойд",
                  "что случ", "ситуац", "статус", "состояни", "анализ", "что следует")

# Слова вопроса, за которыми нет своего предмета.
GENERIC_WORDS = ("провер", "правил", "вывод", "произойд", "происход", "произош", "случ", "ситуац",
                 "статус", "состояни", "анализ", "следует", "дальше", "вообще", "мои", "мое", "наш",
                 "твои", "сдела", "дела", "везде", "ферм", "хозяйств", "дом")

# Вопрос о состоянии объекта: «что с X», «как там X», «X в порядке?»
STATUS_INTENT = ("что с ", "что со ", "как там", "в порядке", "как дела", "состояни",
                 "статус", "что происходит")

# «Что делать в парнике?», «почему стоит насос?» — о правиле достаточно одного общего слова.
RULE_INTENT = GENERIC_INTENT + STATUS_INTENT + (
    "что делать", "как быть", "как поступ", "что нужно", "что надо", "почему", "отчего", "зачем", "можно", "нужно ли",
    "надо ли", "пора ли", "стоит ли", "должен ли", "должна ли")
_LOOK = re.compile(r"\b(?:проверь|посмотри|глянь|объясни)\b")
_WHAT_NOW = re.compile(r"\bчто\s+(?:\w+\s+){0,3}делать\b|\bкак\s+(?:\w+\s+){0,2}быть\b")       # «и что мне теперь делать?»
_TO_DO = {"делать", "быть", "мне", "нам", "дальше"}

_WHEN = {"утро", "вечер", "день", "ночь", "неделя", "месяц", "год", "час", "январь", "февраль", "март", "апрель", "май", "июнь",
         "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь", "норма", "порядок", "минус", "плюс"}      # «в мае» — не место

STALE_HOURS_DEFAULT = 24.0
SHOWN_FOR, STATE_FOR, THIS_TALK = 3 * 86400, 14 * 86400, 1800     # секунд живут: показание, состояние, «что делать?» вслед
CONFLICT_SECONDS_DEFAULT = 120.0
MAX_DEPTH = 4


def is_rule_statement(text):
    return (bool(text) and not is_question(text) and not COURTESY_CONDITION.match(str(text))
            and split_rule(text) is not None)


def norm(text):
    return str(text).lower().replace("ё", "е")


def tokens(text):
    return [t for t in TOKEN_RE.findall(str(text))]


def is_number(tok):
    return bool(re.fullmatch(r"-?\d+(?:[.,]\d+)?", tok))


def to_float(tok):
    return float(tok.replace(",", "."))


_HUNDREDS = {"сто": 100, "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500}
_TENS = {"десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15,
         "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60,
         "семьдесят": 70, "восемьдесят": 80, "девяносто": 90}
_ONES = {"один": 1, "два": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9}
# «38 и 5» — градусы, «38 и 5 дней кашель» — градусы и дни.
_SPOKEN = re.compile(r"\b(\d{2})\s+(?:и\s+(\d)(?!\d|[.,]\d)(?!\s+(?:дн|ден|раз|сут|недел|ноч|час|таблет|капел|челов))"
                     r"|с\s+(половиной|небольшим|хвостиком|лишним))\b", re.IGNORECASE)
_THERMOMETER = re.compile(r"температур|градус", re.IGNORECASE)
_IN_WORDS = re.compile(r"температур|градус|давлени|пульс|минус|мороз", re.IGNORECASE)      # тут числа говорят и словами
_PRESSURE = re.compile(r"(давлени\w*\D{0,30}?\b\d{2,3})\s*(?:на|/)\s*\d{2,3}\b", re.IGNORECASE)
_FROST = ((re.compile(r"\bминус\s+(?=\d)", re.IGNORECASE), "-"), (re.compile(r"\bплюс\s+(?=\d)", re.IGNORECASE), ""),
          (re.compile(r"(?<![\d-])(\d+(?:\s+градус\w*)?)\s+(?:мороза|ниже нуля)\b", re.IGNORECASE), r"-\1"),
          (re.compile(r"\b(мороз\w*)\s+(?=\d)", re.IGNORECASE), r"\1 -"),
          (re.compile(r"\b(ниже|выше|больше|меньше)\s+нуля\b", re.IGNORECASE), r"\1 0"))


def _digits(text):
    """«Сто семьдесят на сто» — «170 на 100». Отдельное «два дня» остаётся словами, а «тридцать восемь и пять» — 38 и 5."""
    out, words, i = [], re.split(r"(\W+)", text), 0
    while i < len(words):
        total = size = 0
        for table in (_HUNDREDS, _TENS, _ONES):
            place = i + size
            if place < len(words) and (not size or not words[place - 1].strip()):
                number = table.get(word_forms.lemma(words[place]))
                if number is not None:
                    total, size = total + number, size + 2
        tail = total < 10 and i >= 4 and norm(words[i - 2]) == "и" and re.search(r"\d$", "".join(out[:-3]))
        if total and (total >= 10 or tail):
            out.append(str(total))
            i += size - 1
        else:
            out.append(words[i])
            i += 1
    return "".join(out)


def spoken_numbers(text):
    """Числа, как их говорят дома: «температура 38 и 5» — это 38,5; «давление 160 на 90» — это 160; «минус 12» — -12.

    «Тридцать восемь и пять» и «38 с половиной» — тоже градусы, поэтому без слова «температура»
    или «градус» такие числа не меняются.
    """
    text = re.sub(r"\bполтор[аы]\b", "1.5", str(text), flags=re.IGNORECASE)
    if _IN_WORDS.search(text):
        text = _digits(text)
    text = _PRESSURE.sub(r"\1", text)
    for frost, meant_so in _FROST:
        text = frost.sub(meant_so, text)
    if not _THERMOMETER.search(text):
        return text
    return _SPOKEN.sub(lambda m: f"{m[1]}.{m[2] or ('5' if m[3].lower() == 'половиной' else '1')}", text)


@lru_cache(maxsize=32768)       # в длинной памяти об одних и тех же словах спрашивают сотни тысяч раз
def root(word):
    w = norm(word)
    for prefix, canon in LEXICON:
        if w.startswith(prefix):
            return canon
    return None


def word_match(a, b):
    """Одно и то же слово в разных формах (или синонимы из LEXICON)."""
    a, b = norm(a), norm(b)
    if a == b:
        return True
    ra, rb = root(a), root(b)
    if ra and rb:
        return ra == rb
    if is_number(a) or is_number(b):
        return False
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    if common >= 5:
        return True
    shortest = min(len(a), len(b))
    if common >= 3 and common >= shortest - 2 and max(len(a), len(b)) - common <= 3:
        # «сорта» и «сорвал», «день» и «деньги» похожи только буквами: словарь это знает.
        return word_forms.compare(a, b) is not False
    return False


def unit_of(tok):
    t = norm(tok)
    for prefix, unit in UNITS:
        if t == prefix or (len(prefix) > 2 and t.startswith(prefix)):
            return unit
    return None


def name_key(name):
    n = norm(name)
    if is_number(n):
        return n
    for suffix in ("ой", "ей", "ом", "ем", "ам", "ям", "ою"):
        if n.endswith(suffix) and len(n) - len(suffix) >= 2:
            return n[: -len(suffix)]
    if n[-1:] in "аяыиуюеоь" and len(n) > 2:
        return n[:-1]
    return n


def noun_stem(word):
    w = norm(word)
    for stem in ENTITY_NOUNS:
        if w.startswith(stem) and len(w) - len(stem) <= 3:
            return stem
    return None


VERBISH = ("ется", "ются", "ится", "ятся", "ался", "алась", "алось", "ился", "илась",
           "лся", "лась", "лось", "ено", "ена", "ен", "ано", "ана", "ан", "ует", "ает",
           "яет", "ит", "ет", "ал", "ала", "ало", "ли", "ый", "ий", "ая", "ое", "ые",
           "ой", "ым", "ую")


# Окончания обычных существительных: «датчик давление» — это не датчик по имени «Давление».
NOUNISH = ("ние", "ния", "нию", "нием", "ция", "ции", "ость", "ости", "ство", "ства",
           "тура", "туры", "тель", "теля", "ние", "сть")


def _plain_name_ok(tok):
    t = norm(tok)
    if t in STOP or t in NEGATIONS or t in UNKNOWN_MARKERS or unit_of(t) or root(t):
        return False
    if len(t) < 2 or not t.isalpha():
        return False
    # «Холодильник чинил Рустам»: «чинил» — не имя холодильника.
    if str(getattr(word_forms.best_tag(t), "POS", "")) in ("VERB", "INFN", "PRTS", "GRND", "ADVB", "PREP", "NPRO"):
        return False
    return not any(t.endswith(e) for e in VERBISH + NOUNISH)


# ------------------------------------------------------------
# Объекты
# ------------------------------------------------------------

def find_entities(toks, known=None):
    """[(start, end, key, display)] — упоминания объектов в токенах."""
    known = known or {}
    found = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        stem = noun_stem(tok)
        after = toks[i + 2] if i + 2 < len(toks) else None
        if stem and nxt is not None:
            # CD-11: «птичник 2» — номер; «птичнике 31 градус» — измерение, а не птичник №31.
            if is_number(nxt) and not (after is not None and unit_of(after)):
                found.append((i, i + 2, f"{stem}#{nxt}", f"{norm(tok)} {nxt}"))
                i += 2
                continue
            if norm(nxt) in COMPARATOR_WORDS:
                pass
            elif nxt[:1].isupper() or name_key(nxt) in known or _plain_name_ok(nxt):
                key = name_key(nxt)
                found.append((i, i + 2, key, known.get(key, f"{norm(tok)} {nxt}")))
                i += 2
                continue
        if i > 0 and tok[:1].isupper() and tok.isalpha() and norm(tok) not in STOP:
            key = name_key(tok)
            found.append((i, i + 1, key, known.get(key, tok)))
            i += 1
            continue
        if tok.isalpha() and name_key(tok) in known and norm(tok) not in STOP:
            key = name_key(tok)
            found.append((i, i + 1, key, known[key]))
        i += 1
    return found


def first_unnamed_noun(toks):
    for i, tok in enumerate(toks):
        if noun_stem(tok):
            return i
    return None


# ------------------------------------------------------------
# Условия
# ------------------------------------------------------------

def _polarity_at(toks_low, i):
    before = toks_low[max(0, i - 2):i]
    after = toks_low[i + 1:i + 2]
    if before[-1:] in (["не"], ["нет"], ["без"]):
        return "FALSE"
    if len(before) == 2 and before[0] == "не" and before[1] in ("был", "была", "было", "были", "будет"):
        return "FALSE"
    if after == ["нет"]:
        return "FALSE"
    near = toks_low[max(0, i - 2):i + 3]
    if any(w.startswith("отсутств") for w in near):
        return "FALSE"
    return "TRUE"


def content_words(toks, skip=()):
    out = []
    low = [norm(t) for t in toks]
    for i, t in enumerate(low):
        if i in skip or t in STOP or t in NEGATIONS or t in UNKNOWN_MARKERS:
            continue
        if t.startswith("отсутств") or is_number(t) or unit_of(t) and len(t) <= 3:
            continue
        if not t.isalpha() or len(t) < 2:
            continue
        out.append((i, t))
    return out


def parse_condition_part(text, known):
    toks = tokens(text)
    low = [norm(t) for t in toks]
    ents = find_entities(toks, known)
    ent_name_idx = set()
    for s, e, _, _ in ents:
        ent_name_idx.add(e - 1)
    entity = ents[-1][2] if ents else None
    # числовое условие
    for i in range(len(low)):
        for words, op in COMPARATORS:
            if tuple(low[i:i + len(words)]) == words:
                j = i + len(words)
                if j < len(low) and is_number(low[j]):
                    value = to_float(low[j])
                    unit = unit_of(low[j + 1]) if j + 1 < len(low) else None
                    qty = [w for k, w in content_words(toks[:i], ent_name_idx)
                           if not root(w) and not any(w.endswith(v) for v in ("ется", "ится"))]
                    return {"type": "numeric", "quantity": qty, "op": op, "value": value,
                            "unit": unit, "entity": entity, "text": text.strip()}
    preds = []
    for i, w in content_words(toks, ent_name_idx):
        if noun_stem(w) and (i + 1) in ent_name_idx:
            continue  # «устройство» в «устройство Альфа» — часть имени объекта
        preds.append((w, _polarity_at(low, i)))
    if not preds:
        return None
    return {"type": "text", "predicates": preds, "entity": entity, "text": text.strip()}


def split_conditions(text):
    parts = re.split(r"\s{1,20}и\s+|\s{1,20}а также\s+", text)
    return [p for p in (x.strip(" ,") for x in parts) if p]


# ------------------------------------------------------------
# Правила
# ------------------------------------------------------------

NON_DECIMAL_COMMA = re.compile(r"(?<!\d),|,(?!\d)")
# Вежливые обороты («если хочешь, расскажи…») — просьба, а не правило владельца.
COURTESY_CONDITION = re.compile(
    r"^\s*(если|когда)\s+(?:тебе\s+|вам\s+)?(?:не\s+)?(хочешь|хотите|можешь|можете|"
    r"не\s+сложно|не\s+трудно|удобно|интересно|есть\s+время|получится|нужно\s+будет)\b",
    re.IGNORECASE)
RULE_HEAD = re.compile(r"^\s*(если|когда|в случае,? если|в случае|при)\s+", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[^\d\s][.!?…])\s+|\n+")
RULE_TAIL = re.compile(r"^(.+?),?\s{1,20}(?:если|когда)\s+(.+)$", re.IGNORECASE)
STORY_WORDS = re.compile(r"\b(когда|при)\b", re.IGNORECASE)
# «Не люблю, когда звонят после десяти» — о вкусе, а не правило, что из чего следует.
TASTE = re.compile(r"^(?:(?:я|мне|больше всего|очень|так|прямо|жутко|не|терпеть не могу)\s+)*"
                   r"(?:люблю|обожаю|ненавижу|нравится|терпеть|переношу|выношу|рад|рада|приятно|жаль|жалко|бесит|раздражает)\b")
_PAST_ENDING = re.compile(r"[а-я]{2,40}(л|ла|ло|ли)(ся|сь)?$")
LOOKS_PAST = frozenset("""стол пол угол отдел канал журнал вокзал футбол металл материал персонал сигнал узел орел
    козел мел мыло дело тело село масло весло одеяло зеркало начало школа пчела скала сила игла метла смола""".split())
_ACTION_ENDING = re.compile(r"[а-я]{2,40}(ть|ти|чь)(ся)?$")


def _verb_kind(word):
    kind = word_forms.verb_kind(word)
    if kind is not None:
        return kind
    if noun_stem(word) or word in LOOKS_PAST:
        return ""               # без словаря «котёл» похож на «пришёл»
    return ("action" if _ACTION_ENDING.fullmatch(word) else
            "past" if _PAST_ENDING.fullmatch(word) else "")


def _is_story(text, consequence):
    """Рассказ, а не правило: «Когда я был маленьким, мы жили в Мурманске».

    Правило говорит, как быть дальше. То, что уже случилось, — воспоминание, а «если бы
    я знал» — сожаление. «Если давление упало, фильтр забился» остаётся правилом-выводом.
    """
    if " бы " in f" {norm(text)} " or TASTE.match(norm(consequence).strip()):
        return True
    if not STORY_WORDS.search(str(text)):
        return False
    kinds = {_verb_kind(norm(word)) for word in tokens(consequence)}
    return "past" in kinds and "action" not in kinds


# «Если честно», «если подумать», «если что» — присказки: проверять в них нечего.
_ASIDE = re.compile(r"^(?:(?:уж|совсем|быть|очень|ну|бы|так)\s+)*(?:что$|честн|по-честн|откровен|начистоту|коротко|вкратце|короче|"
                    r"серьезно|грубо|точнее|проще|(?:по|за|в)?думат|разобрат|вспомнит|(?:по|со)?считат|судит|сравни|"
                    r"(?:по)?верит|говорит|сказат|(?:по)?смотрет|приглядет|присмотрет)")
_MUST = frozenset("""надо нужно нужен нужна нужны нельзя должен должна должно должны пора следует обязательно
    обязан обязана обязаны запрещено""".split())
_THOUGHT = re.compile(r"(?:представ|(?:по|за)?дума|вспомн|помн|(?:у)?зна|(?:по)?вер|пон[иея]|сказа|говор|спр[ао]|каж|наде|хо[чт]|жал|рад|скуч)")


def _says_what_follows(condition, consequence):
    """Правило говорит, что делать («вызвать врача», «открываем») или что станет с вещью («котёл остановится»).

    «Если честно, устал», «когда Диана поёт, Давид подпевает», «страшно представить, если дойдёт до нас» —
    просто речь: ждать от неё нечего, а сверять с ней каждое слово незачем.
    """
    if _ASIDE.match(" ".join(norm(word) for word in condition.split())):
        return False
    words = [norm(word) for word in tokens(consequence)]
    if words[-1:] == ["что"]:
        return False                    # «Нина говорит, что если…»
    if _MUST.intersection(words) or not word_forms.available():
        return True
    tags = [(word, word_forms.best_tag(word)) for word in words]
    finite = [(word, tag) for word, tag in tags if str(tag.POS) == "VERB" and "impr" not in tag]
    orders = [word for word, tag in tags if str(tag.POS) == "INFN" or "impr" in tag]
    if orders and not finite:
        return words[0] == orders[0] or not _THOUGHT.match(orders[0])
    if any("1per" in tag and not _THOUGHT.match(word) for word, tag in finite):
        return not any("1per" in word_forms.best_tag(norm(word)) for word in tokens(condition))
    if "нет" in words:
        return True
    thing = any(str(parse.tag.POS) == "NOUN" and parse.tag.case == "nomn" and parse.tag.animacy == "inan"
                for word in words for parse in word_forms._parses(word))
    return thing and any("3per" in tag or "past" in tag or str(tag.POS) in ("PRTS", "ADJS") for _, tag in tags)


def split_rule(text):
    """(условие, следствие) или None: рассказ о прошлом и обычная речь — не правило."""
    split = _split_rule(text)
    return None if split is None or _is_story(text, split[1]) or not _says_what_follows(*split) else split


def _split_rule(text):
    """Правило ищется в одном предложении: «Стоял в пробке. Красиво было, если не спешить» — два разных."""
    return next((split for split in map(_split_sentence, _SENTENCE.split(str(text))) if split), None)


def _split_sentence(text):
    raw = str(text).strip().rstrip(".!")
    head = RULE_HEAD.match(raw)
    if head:
        rest = raw[head.end():]
        m = re.search(r",\s{0,20}то\s+|\s{1,20}то\s+", rest)
        if m:
            return rest[:m.start()], rest[m.end():]
        # Запятая внутри числа («ниже 1,5 бар») — не граница условия.
        parts = NON_DECIMAL_COMMA.split(rest, 1)
        if len(parts) == 2:
            cond, cons = parts
            return cond, cons
        if head.group(1).lower() == "при":
            toks = tokens(rest)
            ents = find_entities(toks)
            cut = ents[0][0] if ents and ents[0][0] > 0 else first_unnamed_noun(toks)
            if cut:
                words = rest.split()
                # позиция токена -> позиция слова (токены почти совпадают со словами)
                cut_word = toks[cut]
                for k, w in enumerate(words):
                    if k > 0 and norm(w).startswith(norm(cut_word)):
                        return " ".join(words[:k]), " ".join(words[k:])
        return None
    m = RULE_TAIL.match(raw)
    if m and len(m.group(1).split()) >= 2:
        return m.group(2), m.group(1)
    return None


# Глаголы обращения: имя после них — тот, кому звонят или пишут, а не предмет правила.
RECIPIENT_VERBS = ("вызв", "вызыв", "позвон", "звон", "сообщ", "напис", "позов", "позва",
                   "предупред", "переда", "спрос", "обрат", "уведом")


def parse_rule(text, known=None, ref=None):
    split = split_rule(text)
    if not split:
        return None
    cond_text, cons_text = split
    cond_text = spoken_numbers(cond_text)
    known = dict(known or {})
    cons_toks = tokens(cons_text)
    cons_ents = find_entities(cons_toks, known)
    for _, _, key, display in cons_ents:
        known.setdefault(key, display)
    conditions = []
    for part in split_conditions(cond_text):
        parsed = parse_condition_part(part, known)
        if parsed is None:
            return None
        conditions.append(parsed)
    if not conditions:
        return None
    cond_ents = [c["entity"] for c in conditions if c.get("entity")]
    # CD-11: «вызвать электрика Руслана» — Руслан адресат, а не предмет правила.
    cons_low_all = [norm(t) for t in cons_toks]
    subjects = [ent for ent in cons_ents
                if not any(w.startswith(RECIPIENT_VERBS) for w in cons_low_all[max(0, ent[0] - 2):ent[0]])]
    subject_key = subjects[0][2] if subjects else (cond_ents[0] if cond_ents else None)
    subject_display = subjects[0][3] if subjects else None
    if subject_display is None and subject_key:
        subject_display = known.get(subject_key, subject_key)
    skip = {e - 1 for _, e, _, _ in cons_ents}
    cons_low = [norm(t) for t in cons_toks]
    cons_preds = [(w, _polarity_at(cons_low, i)) for i, w in content_words(cons_toks, skip)
                  if not (noun_stem(w) and (i + 1) in skip)]
    return {
        "text": str(text).strip(),
        "conditions": conditions,
        "consequence": cons_text.strip(" ."),
        "consequence_predicates": cons_preds,
        "subject": subject_key,
        "subject_display": subject_display,
        "ref": ref,
    }


# ------------------------------------------------------------
# Факты
# ------------------------------------------------------------

# Точка между цифрами — часть числа («1.5 бар»), а не конец предложения.
SEGMENT_SPLIT = re.compile(r"(?<!\d)\.+|\.+(?!\d)|[;!?]+|,\s*(?:а|но)\s+|\n+")


COUNTED = ("дн", "день", "раз", "сут", "недел", "месяц", "ноч", "год", "лет", "час")


def extract_facts(text, created_at, known, ref=None, derived_from=None, only_numbers=False):
    facts = []
    for clause in SEGMENT_SPLIT.split(spoken_numbers(text)):
        if not clause.strip():
            continue
        toks = tokens(clause)
        ents = find_entities(toks, known)
        if len(ents) <= 1:
            pieces = [(0, len(toks), ents[0] if ents else None)]
        else:
            pieces = []
            for n, ent in enumerate(ents):
                start = 0 if n == 0 else ent[0]
                end = ents[n + 1][0] if n + 1 < len(ents) else len(toks)
                pieces.append((start, end, ent))
        for start, end, ent in pieces:
            seg = toks[start:end]
            if not seg:
                continue
            name_idx = set()
            if ent:
                name_idx.add(ent[1] - 1 - start)
            low = [norm(t) for t in seg]
            said = content_words(seg, name_idx)
            measurements = []
            for i, t in enumerate(low):
                if not is_number(t) or i in name_idx:
                    continue
                after = low[i + 1] if i + 1 < len(low) else ""
                unit = unit_of(after) if after else None
                # «Гасим в 22», «обошёл 4 раза», «18 тысяч голов» — не градусы и не бары.
                other = unit is None and (low[max(0, i - 1):i] in (["в"], ["к"]) or after.startswith(COUNTED)
                                          or str(getattr(word_forms.best_tag(after or "и"), "POS", "")) == "NOUN")
                qty = [w for k, w in said if k < i]
                if not qty and i + 1 < len(low) and low[i + 1].startswith(COUNTED):
                    continue        # «2 дня температура 39»: двойка — это дни
                if not qty:
                    qty = [w for k, w in said if k != i + 1 and not unit_of(w)]
                measurements.append({"value": to_float(t), "unit": unit, "quantity": qty, "other": other})
            if only_numbers and not measurements:
                continue
            facts.append({
                "entity": ent[2] if ent else None,
                "tokens": low,
                "name_idx": name_idx,
                "measurements": measurements,
                "uncertain": any(w in UNKNOWN_MARKERS for w in low)
                or ("не" in low and any(w.startswith("подтвержд") or w.startswith("исключ") for w in low)),
                "created_at": str(created_at or ""),
                "text": " ".join(seg) if derived_from is None else str(text),
                "source_text": str(text).strip(),
                "ref": ref,
                "derived_from": derived_from,
                "only_numbers": only_numbers,
            })
    return facts


# ------------------------------------------------------------
# Проверка условий
# ------------------------------------------------------------

def _compare(a, op, b):
    return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "=": a == b}[op]


def _scope(cond, rule):
    if cond.get("entity"):
        return {cond["entity"]}, False
    return ({rule["subject"]} if rule["subject"] else set()), True


def _in_scope(fact, keys, allow_global):
    if fact["entity"] is None:
        return allow_global
    # CD-11: правило без имени объекта — общее: оно касается и фактов о конкретных
    # объектах («вентиляция в птичнике 2 не работает» подходит к «если вентиляция не работает»).
    return fact["entity"] in keys or (allow_global and not keys)


def _ordered(facts):
    return sorted(facts, key=lambda f: f["created_at"], reverse=True)


def conflict_seconds():
    try:
        return float(os.environ.get("SYMBIONT_REASONING_CONFLICT_SECONDS", CONFLICT_SECONDS_DEFAULT))
    except ValueError:
        return CONFLICT_SECONDS_DEFAULT


def _observed(fact):
    return fact.get("derived_from") is None and not fact.get("from_request")


def _own_word_first(evals):
    """Чужие слова не спорят со словами владельца на равных.

    Слух не отменяет сказанного им: «Петя говорит, что насос работает» после «насос сломался» ничего не меняет.
    А новый слух о беде против его старого слова виден вместе с этим словом.
    """
    newest = evals[0]
    if not newest[0].get("told"):
        return [one for one in evals if not one[0].get("told")], None
    own = [one for one in evals if not one[0].get("told") and _observed(one[0])]
    if own and (own[0][1] == newest[1] or own[0][1] == "TRUE"):
        return own, None
    return [newest], own[0][0] if own else None


def _decide(evals):
    """Самое новое свидетельство решает — если в то же время нет противоположного.

    Два наблюдения об одном и том же почти в одно время (или два значения в одной
    фразе), которые расходятся, — это противоречие, а не «новое побеждает».
    """
    evals, before = _own_word_first(evals)
    first_fact, first_status, first_detail = evals[0]
    result = {"status": first_status, "fact": first_fact, "detail": first_detail, "own_word": before}
    if first_status not in ("TRUE", "FALSE") or not _observed(first_fact):
        return result
    t0 = parse_time(first_fact["created_at"])
    for fact, status, detail in evals[1:]:
        if not _observed(fact) or status not in ("TRUE", "FALSE"):
            continue
        t1 = parse_time(fact["created_at"])
        if t0 is not None and t1 is not None and abs((t0 - t1).total_seconds()) > conflict_seconds():
            break
        if status != first_status:
            return {"status": "CONFLICT", "fact": first_fact, "detail": first_detail,
                    "other": fact, "other_detail": detail}
    return result


def _num(value, unit):
    """85° · 15% · 1,5 бар — по-русски: запятая в дробях, пробел перед словом-единицей."""
    text = f"{value:g}".replace(".", ",")
    if not unit:
        return text
    return f"{text}{unit}" if unit in ("%", "°") else f"{text} {unit}"


_FINE = re.compile(r"(?<!не )\b(?:в норме|в норму|норм\w*|в порядке|спал[аои]?)\b")       # «давление уже нормальное», «жар спал»


def _whose(toks):
    """(чьё это, где это): «у мамы давление» — {мамы}, «в теплице 8 градусов» — {теплице}. «Врач сказал: 170» — не его."""
    tags = [word_forms.best_tag(tok) if tok.isalpha() else None for tok in toks]
    acts = any(str(getattr(tag, "POS", "")) == "VERB" for tag in tags)
    holders, people, places, at = set(), set(), set(), ""
    for tok, tag in zip(toks, tags):
        kind = str(getattr(tag, "POS", ""))
        if at == "у" and norm(tok) in ("меня", "нас"):
            people.add("меня")
        elif kind == "NOUN" and (word_forms.is_person(tok) or word_forms.is_name(tok)):
            if at == "у":
                holders.add(tok)
            elif not acts or "меня" in people or "nomn" not in word_forms.cases(tok):
                people.add(tok)
        elif kind == "NOUN" and at == "в" and "loct" in word_forms.cases(tok) and word_forms.lemma(tok) not in _WHEN:
            places.add(tok)
        at = {"у": "у", "в": "в", "во": "в", "на": "в"}.get(norm(tok)) or (at if kind in ("ADJF", "NPRO") else "")
    others = people - {"меня"}                      # «у меня жена заболела, температура 39» — у неё
    return holders or others or people, places


def _of_another(cond, fact):
    """Условие о маме, а сказано о Кате; условие о теплице, а сказано об улице."""
    if "whose" not in cond:
        cond["whose"] = _whose(tokens(cond["text"]))
    if not any(cond["whose"]):
        return False
    if "whose" not in fact:
        fact["whose"] = _whose(tokens(fact["text"]))
    return any(asked and said and not any(word_match(a, b) for a in asked for b in said)
               for asked, said in zip(cond["whose"], fact["whose"]))


def check_numeric(cond, rule, facts):
    keys, allow_global = _scope(cond, rule)
    if not keys and not allow_global:
        allow_global = True
    evals = []
    for fact in _ordered(facts):
        if not fact["measurements"] and cond["quantity"] and _FINE.search(" ".join(fact["tokens"])) and any(
                word_match(q, w) for q in cond["quantity"] for w in fact["tokens"]) and not _of_another(cond, fact) and (
                fact["entity"] is None or _in_scope(fact, keys, allow_global)):
            evals.append((fact, "FALSE", "в норме"))        # «температура спала»: чья, уже не говорят
        if not _in_scope(fact, keys, allow_global):
            continue
        for m in fact["measurements"]:
            if cond["unit"] and (m["other"] or m["unit"] and cond["unit"] != m["unit"]) or _of_another(cond, fact):
                continue
            if cond["quantity"]:
                if not any(word_match(q, w) for q in cond["quantity"] for w in m["quantity"]):
                    continue
            elif not (cond["unit"] and m["unit"]):
                continue
            unit = cond["unit"] or m["unit"] or ""
            value, limit = _num(m["value"], unit), _num(cond["value"], unit)
            if fact["uncertain"]:
                evals.append((fact, "UNKNOWN", f"{value}, условие {OP_TEXT[cond['op']]} {limit}"))
            else:
                ok = _compare(m["value"], cond["op"], cond["value"])
                shown = (f"{value} {OP_TEXT[cond['op']]} {limit}" if ok
                         else f"{value}, а нужно {OP_TEXT[cond['op']]} {limit}")
                evals.append((fact, "TRUE" if ok else "FALSE", shown))
    if not evals:
        return {"status": "MISSING", "fact": None, "detail": None}
    result = _decide(evals)
    result["unsaid"] = result["status"] == "TRUE" and _observed(result["fact"]) and any(
        word_forms.is_noun(q) and not any(word_match(q, w) for w in result["fact"]["tokens"]) for q in cond["quantity"])
    return result


def _fact_polarity(fact, word):
    toks = fact["tokens"]
    hits = [i for i, t in enumerate(toks) if i not in fact["name_idx"]
            and (word_match(word, t) or word_forms.same_action(word, t))]
    if not hits:
        r = root(word)
        if r in OPPOSITE and any(root(t) == OPPOSITE[r] for t in toks):
            return "FALSE"
        return None
    if fact["uncertain"]:
        return "UNKNOWN"
    return _polarity_at(toks, hits[0])


def _text_status(cond, fact):
    results = [(w, want, _fact_polarity(fact, w)) for w, want in cond["predicates"]]
    mentioned = [r for r in results if r[2] is not None]
    if not mentioned:
        return None
    if any(got == "UNKNOWN" for _, _, got in mentioned):
        return "UNKNOWN"
    if len(mentioned) == len(results) and all(got == want for _, want, got in results):
        return "TRUE"
    if any(got != want for _, want, got in mentioned):
        return "FALSE"
    return "NOT_CONFIRMED"


def check_text(cond, rule, facts):
    keys, allow_global = _scope(cond, rule)
    if not keys:
        allow_global = True
    evals = []
    for fact in _ordered(facts):
        if fact.get("only_numbers") or not _in_scope(fact, keys, allow_global):
            continue
        status = _text_status(cond, fact)
        if status is not None:
            evals.append((fact, status, None))
    if not evals:
        return {"status": "MISSING", "fact": None, "detail": None}
    return _decide(evals)


def check_rule(rule, facts):
    checks = []
    for cond in rule["conditions"]:
        fn = check_numeric if cond["type"] == "numeric" else check_text
        checks.append((cond, fn(cond, rule, facts)))
    return checks


# ------------------------------------------------------------
# Время
# ------------------------------------------------------------

def parse_time(value):
    try:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def short_time(value):
    dt = parse_time(value)
    if not dt:
        return "?"
    try:
        dt = dt.astimezone()  # местное время телефона, а не UTC
    except Exception:
        pass
    return dt.strftime("%d.%m %H:%M")


def stale_hours():
    try:
        return float(os.environ.get("SYMBIONT_REASONING_STALE_HOURS", STALE_HOURS_DEFAULT))
    except ValueError:
        return STALE_HOURS_DEFAULT


# ------------------------------------------------------------
# Рассуждение
# ------------------------------------------------------------

FACT_KINDS = {"general", "fact", "observation", "state", "event", "status", "dialog"}
# Правило — только то, что владелец сохранил как правило (remember или «если …, то …» в
# разговоре) или принцип. Рассказ «когда я работаю ночью, я хочу …» — не правило.
RULE_KINDS = {"rule", "principle"}
NOT_OWNER_SOURCES = {"symbiont"}   # собственные ответы Сима — не факты о мире
OTHERS = {"p2p", "xlink"}          # другие устройства и узлы: их слова — чужие, даже когда владелец разрешил их запомнить


def _rec(record, name, default=""):
    if isinstance(record, dict):
        return record.get(name, default)
    return getattr(record, name, default)


def _says(record):
    """Что этой записью сказано: мысль целиком, если сама запись — кусок или написана латиницей."""
    return in_sight(_rec(record, "whole") or _rec(record, "text") if isinstance(record, dict) else thought(record))


DOCUMENT = 1000         # знаков: длиннее — это уже документ, а не рассказ о случившемся
_JOINT = re.compile(r"([,.;:!?\n]+|\s[—–-]\s|\b(?:и|а|но|что|чтобы|когда|пока|если|потому|котор\w+)\b)", re.IGNORECASE)


def _clauses(text):
    """Части фразы, у каждой своё подлежащее: «Ольга говорит, что | Диана заболела», «Марк плачет и | Соня смеётся».
    «Ольга, кажется, заболела» и «Ольга и Диана заболели» остаются целыми."""
    pieces = _JOINT.split(text)
    clauses, before = [pieces[0]], pieces[0].split()
    for joint, piece in zip(pieces[1::2], pieces[2::2]):
        words = piece.split()
        own = any(word_forms.is_noun(word) and word_forms.can_be(word, "nomn") for word in words)
        kinds = sorted({str(word_forms.best_tag(word).POS) for word in before} | {"ADJF"})
        listed = kinds == ["ADJF", "NOUN"] and sum(map(word_forms.is_noun, before)) == 1
        if re.search(r"[.;!?\n]|котор", joint.lower()) or own and not listed:
            clauses.append(piece)
        else:
            clauses[-1] += joint + piece
        before = words or before
    return clauses


_LASTING = {"жить", "учиться", "служить", "любить", "обожать", "бояться", "ненавидеть", "уметь", "знать", "иметь", "весить",
            "находиться", "называться", "страдать", "хранить", "храпеть", "носить"}


def _lasts(fact):
    """«У Давида аллергия», «Марек работает в банке» — надолго. «Заболел», «молчит», «в подвале сыро» — проходит."""
    words = fact["tokens"]
    tags = [(word, word_forms.best_tag(word)) for word in words if word.isalpha()]
    if not word_forms.available() or not tags or NEGATIONS & set(words) or empathy.read_feelings(fact["text"]):
        return False
    verbs = [word_forms.lemma(word) for word, tag in tags if str(tag.POS) == "VERB"]
    someone = any(word_forms.is_person(word) or word_forms.is_name(word) for word, _ in tags)
    if verbs:
        return not any(str(tag.tense) == "past" for _, tag in tags) and all(
            verb in _LASTING or verb == "работать" and someone for verb in verbs)
    return str(tags[-1][1].POS) not in ("PRED", "ADJS", "ADVB", "COMP", "PRTS")


def only_asks_how(request):
    """«Что с Лизой?», «как там дед?» — о нём самом, а не о том, что делать по правилам."""
    low = norm(request) + " "
    return (any(phrase in low for phrase in ("что с ", "что со ", "как там ", "как дела у ")) and "правил" not in low
            and not _WHAT_NOW.search(low) and not _LOOK.search(low))


class Reasoner:
    def __init__(self, records, request="", now=None, meant=None):
        """meant(фраза) — {слово: {как ещё называют того же}}: «Ольга» -> {«жена»}. Знают это aliases и own_words."""
        self.meant = meant
        self.request = str(request or "")
        self.now = now or datetime.now(timezone.utc)
        self.known = {}
        self.rules = []
        self.facts = []
        self.conclusions = []
        self._load(records)

    def _load(self, records):
        self.records = list(records or [])      # по ним видно, кто раньше оказывался прав (core/trust.py)
        seen = set()
        unique, says = [], {}
        for r in records or []:
            key = _rec(r, "memory_id") or _rec(r, "text")
            if key in seen or r is None:
                continue
            seen.add(key)
            if str(_rec(r, "source", "")).lower() in NOT_OWNER_SOURCES:
                continue
            says[id(r)] = news(_says(r))        # из «насос сломался, что делать?» — только «насос сломался»
            if says[id(r)]:
                unique.append(r)
        candidates = []
        rule_texts_seen = set()
        for r in unique:
            text = says[id(r)]
            if str(_rec(r, "kind", "")).lower() in RULE_KINDS and split_rule(text):
                key = re.sub(r"[\s.!]+", " ", norm(text)).strip()
                if key in rule_texts_seen:
                    continue    # одно и то же правило из разговора и из «remember»
                rule_texts_seen.add(key)
                candidates.append(r)
        # имена объектов из правил известны заранее — так «альфа» узнаётся и строчными
        for r in candidates:
            for _, _, key, disp in find_entities(tokens(says[id(r)]), self.known):
                self.known.setdefault(key, disp)
        for r in candidates:
            rule = parse_rule(says[id(r)], self.known,
                              ref={"memory_id": _rec(r, "memory_id"), "created_at": _rec(r, "created_at")})
            if rule:
                self.rules.append(rule)
        self.asked_about = defaultdict(set)     # начальная форма -> как это сказано в условиях правил
        for rule in self.rules if self.meant is not None else ():
            for condition in rule["conditions"]:
                for word in re.findall(r"[а-яёА-ЯЁ]+", condition["text"]):
                    self.asked_about[word_forms.lemma(word)].add(word)
        # «Что делать с Ольгой?» — о правиле про жену. А «что купила Ольга?» и «как Ольга?» — не о правилах.
        meant_here = self.asked_about and self._asks_what_follows() and self.meant(self.request) or {}
        self.called = {norm(word): others for word, others in meant_here.items()}
        rule_texts = {id(r) for r in candidates}
        for r in unique:
            if id(r) in rule_texts or _split_rule(says[id(r)]):
                continue            # и условие, которого не понял как правило, — не факт: «если дорога мокрая…»
            if str(_rec(r, "kind", "general")).lower() not in FACT_KINDS:
                continue
            stranger = str(_rec(r, "source", "")).lower() in OTHERS
            told = [(text, frame) for whole in self._in_words_of_rules(says[id(r)]) for text, frame in frames.read(whole)
                    if frame.kind != frames.DENIED]
            for text, frame in told:
                for fact in extract_facts(text, _rec(r, "created_at"), self.known, ref={"memory_id": _rec(r, "memory_id")}):
                    fact["told"] = frame.intro if frame.kind else "запись не от тебя" if stranger else ""
                    fact["source_text"] = str(_rec(r, "text")).strip()     # показываем сказанное, а не замену
                    fact["in_talk"] = str(_rec(r, "kind", "")).lower() == "dialog"
                    self.facts.append(fact)
        if self.request and is_question(self.request):
            # «если температура 90 — что будет?»: значение из вопроса — гипотеза, не факт.
            now_iso = self.now.isoformat()
            for fact in extract_facts(self.request, now_iso, self.known, only_numbers=True):
                fact["from_request"] = True
                self.facts.append(fact)

    def _in_words_of_rules(self, text):
        """Фраза и, если речь о том же, она же словами правил: «Ольга заболела» — «жена заболела».

        Слово меняется только в той же форме и только в своей части фразы: «подруга Ольги заболела» и
        «Ольга говорит, что Диана заболела» — не о жене. Из «жена Степана заболела» чужая жена убирается.
        """
        if not (self.asked_about and len(text) <= DOCUMENT and self.meant(text)):
            return [text]
        told, own = [], text
        for part in _clauses(text):
            for word, others in (self.meant(part) or {}).items():
                if others:
                    told += [re.sub(rf"\b{word}\b", form, part) for other in sorted(others & self.asked_about.keys())
                             for form in sorted(self.asked_about[other]) if word_forms.same_form(word, form)]
                elif word_forms.lemma(word) in self.asked_about:
                    whose = re.search(rf"\b{word}\s+(\w+)", part)[1]
                    if word_forms.lemma(whose) not in self.asked_about:
                        own = re.sub(rf"\b{word}\s+(?={whose}\b)", "", own)
        return list(dict.fromkeys(told)) + [own]

    def run(self):
        fired = set()
        facts = list(self.facts)
        for _ in range(MAX_DEPTH):
            new = False
            for idx, rule in enumerate(self.rules):
                if idx in fired:
                    continue
                checks = self._as_of_now(check_rule(rule, facts))
                if not all(res["status"] == "TRUE" for _, res in checks):
                    continue
                fired.add(idx)
                new = True
                times = [res["fact"]["created_at"] for _, res in checks]
                conclusion = {
                    "rule": rule, "checks": checks, "id": len(self.conclusions),
                    "created_at": max(times) if times else "",
                }
                self._observe(conclusion)
                self.conclusions.append(conclusion)
                if conclusion.get("counterexample") is not None:
                    continue    # реальность противоречит выводу — дальше по цепочке не идём
                derived = extract_facts(rule["consequence"], conclusion["created_at"],
                                        self.known, derived_from=conclusion["id"])
                for d in derived:
                    if d["entity"] is None and rule["subject"]:
                        d["entity"] = rule["subject"]
                facts.extend(derived)
            if not new:
                break
        self.all_facts = facts
        return self.conclusions

    def _as_of_now(self, checks):
        """Условие, которое выполнялось давно, — это прошлое. Показание прибора живёт дни, болезнь и поломка —
        недели, а «у Давида аллергия» — пока не сказано другое."""
        return [(cond, {**res, "status": "PAST"} if res["status"] == "TRUE" and self._has_passed(cond, res["fact"]) else res)
                for cond, res in checks]

    def _has_passed(self, cond, fact):
        said_at = parse_time(fact["created_at"])
        if said_at is None or not fact.get("in_talk"):
            return False                    # записанное командой живёт по-старому: старше суток — предположение
        age = (self.now - said_at).total_seconds()
        if cond["type"] == "numeric":
            return age > SHOWN_FOR
        return age > STATE_FOR and not _lasts(fact)

    def _observe(self, conclusion):
        """Проверка правила реальностью: что наблюдалось о следствии после условия."""
        rule = conclusion["rule"]
        predicates = rule["consequence_predicates"]
        if not predicates:
            return
        premises = {id(res["fact"]) for _, res in conclusion["checks"] if res.get("fact")}
        since = parse_time(conclusion["created_at"])
        keys = {rule["subject"]} if rule["subject"] else set()
        for fact in _ordered(self.facts):
            if id(fact) in premises or not _observed(fact) or fact.get("only_numbers") or fact.get("told"):
                continue
            if not _in_scope(fact, keys, not keys):
                continue
            seen_at = parse_time(fact["created_at"])
            if since is not None and seen_at is not None and seen_at < since:
                break           # то, что было до условия, правило не опровергает
            results = [(want, _fact_polarity(fact, word)) for word, want in predicates]
            mentioned = [(want, got) for want, got in results if got is not None]
            if not mentioned or not keys and not self._names_the_thing(predicates, fact):
                continue            # «отключали газ» не спорит с «включить обогрев»
            if any(got in ("TRUE", "FALSE") and got != want for want, got in mentioned):
                conclusion["counterexample"] = fact
            elif len(mentioned) == len(results) and all(got == want for want, got in mentioned):
                conclusion["confirmed_by"] = fact
            return

    @staticmethod
    def _names_the_thing(predicates, fact):
        things = [word for word, _ in predicates if word_forms.is_noun(word)]
        return not things or any(_fact_polarity(fact, word) is not None for word in things)

    # ---------------- связь с вопросом ----------------

    def _request_words(self):
        return [w for _, w in content_words(tokens(self.request))
                if w not in QUESTION_WORDS]

    def generic(self):
        """Вопрос обо всём сразу: «проверь правила», «что случилось?».

        «Что случилось с велосипедом?» — о велосипеде: чужие выводы на него не ответ.
        """
        low = norm(self.request)
        return (any(p in low for p in GENERIC_INTENT)
                and all(w.startswith(GENERIC_WORDS) for w in self._request_words()))

    def _rule_words(self, rule):
        words = [w for w, _ in rule["consequence_predicates"]]
        for cond in rule["conditions"]:
            if cond["type"] == "numeric":
                words.extend(cond["quantity"])
            else:
                words.extend(w for w, _ in cond["predicates"])
        return words

    def _names(self, rule):
        keys = {rule["subject"]} | {c["entity"] for c in rule["conditions"] if c.get("entity")}
        return {k for k in keys if k}

    def _asks_what_follows(self):
        low = norm(self.request) + " "
        return bool(_LOOK.search(low)) or is_question(self.request) and (
            any(phrase in low for phrase in RULE_INTENT) or bool(_WHAT_NOW.search(low)))

    def _told_now(self, conclusion):
        """Вывод следует из слов, которые владелец сказал только что."""
        said = norm(self.request).strip()
        if norm(conclusion["rule"]["text"]) == said.rstrip("."):
            return True
        for fact in [res.get("fact") for _, res in conclusion["checks"]] + [conclusion.get("counterexample")]:
            if fact is None:
                continue
            if fact.get("derived_from") is not None:
                if self._told_now(self.conclusions[fact["derived_from"]]):
                    return True
            elif norm(word_forms.from_latin(fact["source_text"])) == said:
                return True
        return False

    def _alike(self, asked, said):
        """«Что делать с Ольгой?» — и о правиле про жену."""
        return word_match(asked, said) or word_forms.lemma(said) in self.called.get(asked, ())

    def relevance(self, rule):
        """2 — вопрос о следствии/условии, 1 — только об объекте, 0 — не о нём.

        «Сколько птичников у нас работает?» — не о правиле «если в птичнике выше 30…»: одного общего
        слова мало, если вопрос о другом.
        """
        req = self._request_words()
        req_keys = {e[2] for e in find_entities(tokens(self.request), self.known)}
        req_keys |= {name_key(w) for w in req}
        names = self._names(rule)
        about_object = bool(names & req_keys)
        about_rule = any(self._alike(a, b) for a in req for b in self._rule_words(rule))
        if about_rule:
            said = [w for _, w in content_words(tokens(rule["text"]))]
            hits = [a for a in req if any(self._alike(a, b) for b in said)]
            low = norm(self.request)
            if not _WHAT_NOW.search(low) and all(map(word_forms.is_person, hits)):
                about_rule = "правил" in low        # «Как там жена?» — о ней самой, а не о правиле, где она названа
            elif not self._asks_what_follows():
                about_rule = 2 * len(hits) > len(req)
        if about_rule and (about_object or not names):
            return 2
        if about_object and any(p in norm(self.request) + " " for p in STATUS_INTENT):
            return 2
        if about_rule and not req_keys & set(self.known):
            return 2
        return 1 if about_object and self._asks_what_follows() else 0

    def _fact_relevance(self, conclusion):
        """CD-11: вывод касается вопроса, если его факт — о том объекте, о котором спросили.

        «Что делать в птичнике 2?» — и правило про вентиляцию без слова «птичник»
        относится сюда, если факт «вентиляция в птичнике 2 не работает».
        """
        req_keys = {e[2] for e in find_entities(tokens(self.request), self.known)}
        if not req_keys or not self._asks_what_follows():
            return 0
        for _, res in conclusion["checks"]:
            fact = res.get("fact")
            if fact and fact.get("entity") in req_keys:
                return 1
        return 0

    # ---------------- ответ ----------------

    def answer(self):
        self.run()
        generic = self.generic()
        if not (generic or is_question(self.request) or self._asks_what_follows()):
            # Он рассказывает, а не спрашивает: говорим, только если вывод следует из этих самых слов.
            chosen = [c for c in self.conclusions if self._told_now(c)][-3:][::-1]
            return {"kind": "conclusion", "text": self._format_conclusions(chosen), "conclusions": chosen} if chosen else None
        used_as_premise = set()
        for c in self.conclusions:
            for _, res in c["checks"]:
                if res["fact"] and res["fact"].get("derived_from") is not None:
                    used_as_premise.add(res["fact"]["derived_from"])
        relevant = [(max(self.relevance(c["rule"]), self._fact_relevance(c)), c)
                    for c in self.conclusions]
        picked = [(rel, c) for rel, c in relevant if rel >= 1]
        if not picked and _WHAT_NOW.search(norm(self.request)) and not set(self._request_words()) - _TO_DO:
            # «Что делать?» сразу после рассказа — о том, что только что сказано.
            picked = [(1, c) for c in self.conclusions if c["id"] not in used_as_premise
                      and (self.now - (parse_time(c["created_at"]) or self.now)).total_seconds() <= THIS_TALK]
        if not picked and news(self.request):
            picked = [(1, c) for c in self.conclusions if self._told_now(c)]      # «давление 1,5 бара, это нормально?»
        if not picked and generic:
            # «проверь правила», «что будет?» без объекта: все конечные выводы
            picked = [(rel, c) for rel, c in relevant if c["id"] not in used_as_premise]
        if picked:
            picked.sort(key=lambda x: (x[0], str(x[1]["created_at"]), x[1]["id"]), reverse=True)      # свежее — первым
            chosen = [c for _, c in picked[:3]]
            return {"kind": "conclusion", "text": self._format_conclusions(chosen),
                    "conclusions": chosen}
        gaps = [r for r in self.rules if self.relevance(r) == 2]
        if gaps:
            checked = [(r, self._as_of_now(check_rule(r, self.all_facts))) for r in gaps[:2]]
            return {"kind": "gap", "text": self._format_gaps(checked), "gaps": checked}
        return None

    def _fact_line(self, res):
        fact = res["fact"]
        if fact.get("derived_from") is not None:
            prev = self.conclusions[fact["derived_from"]]
            return f"выведено выше: {prev['rule']['consequence']}"
        where = "из твоего вопроса" if fact.get("from_request") else short_time(fact["created_at"])
        line = f"{'чужие слова' if fact.get('told') else 'факт'} ({where}): «{fact['source_text'].rstrip('.')}»"
        if res.get("detail"):
            line += f" → {res['detail']}"
        return line

    def _is_stale(self, fact):
        if fact is None or fact.get("from_request") or fact.get("derived_from") is not None:
            return False
        dt = parse_time(fact["created_at"])
        if dt is None:
            return False
        return (self.now - dt).total_seconds() / 3600.0 > stale_hours()

    def _chain_lines(self, conclusion, depth=0, seen=None):
        seen = seen if seen is not None else set()
        if conclusion["id"] in seen:
            return []
        seen.add(conclusion["id"])
        pad = "  " * depth
        lines = [f"{pad}• правило: «{conclusion['rule']['text'].rstrip('.')}»"]
        for _, res in conclusion["checks"]:
            fact = res["fact"]
            if fact.get("derived_from") is not None:
                prev = self.conclusions[fact["derived_from"]]
                lines.append(f"{pad}• выведено: {prev['rule']['consequence']}, потому что:")
                lines.extend(self._chain_lines(prev, depth + 1, seen))
            else:
                lines.append(f"{pad}• {self._fact_line(res)}{' ?' if fact.get('told') else ' ✓'}")
        return lines

    def _stale_facts(self, conclusion, out):
        for _, res in conclusion["checks"]:
            fact = res["fact"]
            if fact.get("derived_from") is not None:
                self._stale_facts(self.conclusions[fact["derived_from"]], out)
            elif self._is_stale(fact):
                out.append(fact)
        return out

    def _rumours(self, conclusion):
        """[(чужие слова в основании вывода, прежнее слово владельца против них), …]"""
        found = []
        for _, res in conclusion["checks"]:
            fact = res["fact"]
            if fact.get("derived_from") is not None:
                found += self._rumours(self.conclusions[fact["derived_from"]])
            elif fact.get("told"):
                found.append((fact, res.get("own_word")))
        return found

    def status_of(self, conclusion):
        """Эпистемический статус вывода (Knowledge Lifecycle): не всякий вывод — знание."""
        if conclusion.get("counterexample") is not None:
            fact = conclusion["counterexample"]
            return ("противоречие: наблюдение говорит обратное — "
                    f"«{fact['source_text'].rstrip('.')}» ({short_time(fact['created_at'])})")
        if any(res["fact"].get("from_request") for _, res in conclusion["checks"]):
            return "гипотеза: по значению из твоего вопроса, а не по сохранённому факту"
        rumours = self._rumours(conclusion)
        if rumours:
            fact, own = rumours[0]
            but = f"; а ты раньше говорил: «{own['source_text'].rstrip('.')}» ({short_time(own['created_at'])})" if own else ""
            past = trust.remember(fact["told"], self.records, short_time)
            return (f"не проверено: это чужие слова («{fact['told']}»), сам ты этого не подтверждал{but}"
                    + (f". {past}" if past else ""))
        stale = self._stale_facts(conclusion, [])
        if stale:
            oldest = min(stale, key=lambda f: f["created_at"])
            return (f"предположение: данные от {short_time(oldest['created_at'])}, старше "
                    f"{stale_hours():g} ч — проверь, актуальны ли они")
        unsaid = next((cond for cond, res in conclusion["checks"] if res.get("unsaid")), None)
        if unsaid is not None:
            return f"предположение: о чём эти цифры, ты не сказал, а правило — «{unsaid['text']}»"
        if conclusion.get("confirmed_by") is not None:
            fact = conclusion["confirmed_by"]
            return f"подтверждено наблюдением «{fact['source_text'].rstrip('.')}»"
        return "следует из твоего правила и факта"

    @staticmethod
    def _done(conclusion):
        """Правило велело «заменить картридж», и он уже сказал «поменял картридж»."""
        return conclusion.get("confirmed_by") is not None and any(
            str(getattr(word_forms.best_tag(word), "POS", "")) == "INFN" for word in tokens(conclusion["rule"]["consequence"]))

    def _format_conclusions(self, chosen):
        blocks = []
        for c in chosen:
            if c.get("counterexample") is not None:
                lines = [f"По правилу должно быть: {c['rule']['consequence']}.",
                         f"Статус: {self.status_of(c)}.",
                         "Значит, правило неверно или неполно — или наблюдение ошибочно. Проверь.",
                         "Почему по правилу:"]
            elif self._done(c):
                fact = c["confirmed_by"]
                blocks.append(f"Уже сделано ({short_time(fact['created_at'])}): «{fact['source_text'].rstrip('.')}».\n"
                              f"По правилу «{c['rule']['text'].rstrip('.')}».")
                continue
            else:
                unsure = ", если это правда" if self._rumours(c) else ""
                lines = [f"Вывод: {c['rule']['consequence']}{unsure}.", f"Статус: {self.status_of(c)}.",
                         "Почему:"]
            lines.extend(self._chain_lines(c))
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _format_gaps(self, checked):
        blocks = []
        for rule, checks in checked:
            lines = [f"По правилу «{rule['text'].rstrip('.')}» вывод «{rule['consequence']}» сейчас сделать нельзя:"]
            missing = []
            for cond, res in checks:
                status = res["status"]
                if status == "TRUE":
                    lines.append(f"• {cond['text']} — да ({self._fact_line(res)})")
                elif status == "FALSE":
                    lines.append(f"• {cond['text']} — не выполнено: {self._fact_line(res)}")
                elif status == "UNKNOWN":
                    lines.append(f"• {cond['text']} — неясно, факт неуверенный: {self._fact_line(res)}")
                elif status == "CONFLICT":
                    other = {"fact": res["other"], "detail": res.get("other_detail")}
                    if res["other"]["source_text"] == res["fact"]["source_text"] and res.get("detail"):
                        lines.append(f"• {cond['text']} — противоречие в одном сообщении "
                                     f"({short_time(res['fact']['created_at'])}): "
                                     f"«{res['fact']['source_text'].rstrip('.')}» — {res['detail']}; "
                                     f"{res.get('other_detail')}. Нужен третий источник или уточнение")
                    else:
                        lines.append(f"• {cond['text']} — противоречие: {self._fact_line(res)} и "
                                     f"{self._fact_line(other)}. Нужен третий источник или уточнение")
                elif status == "PAST":
                    days = (self.now - parse_time(res["fact"]["created_at"])).days
                    lines.append(f"• {cond['text']} — так было {days} дн. назад, как сейчас, не знаю: {self._fact_line(res)}")
                    missing.append("как сейчас: " + cond["text"])
                elif status == "NOT_CONFIRMED":
                    lines.append(f"• {cond['text']} — последний факт этого не подтверждает: {self._fact_line(res)}")
                else:
                    if cond["type"] == "numeric" and cond["quantity"]:
                        what = "текущее значение: " + " ".join(cond["quantity"])
                    else:
                        what = "есть ли сейчас: " + cond["text"]
                    if rule["subject_display"]:
                        what += f" ({rule['subject_display']})"
                    lines.append(f"• {cond['text']} — нет данных")
                    missing.append(what)
            if missing:
                lines.append("Сообщи: " + "; ".join(missing) + " — и я проверю.")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)


def journal_payload(request, result):
    if result["kind"] == "conclusion":
        first = result["conclusions"][0]
        rule = first["rule"]
        steps = []
        for c in result["conclusions"]:
            for cond, res in c["checks"]:
                steps.append({
                    "rule": c["rule"]["text"][:200],
                    "condition": cond["text"][:200],
                    "status": res["status"],
                    "fact": (res["fact"] or {}).get("source_text", "")[:200],
                    "fact_memory_id": ((res["fact"] or {}).get("ref") or {}).get("memory_id"),
                    "derived": (res["fact"] or {}).get("derived_from") is not None,
                })
        return {
            "request": str(request)[:300],
            "subject": rule["subject_display"],
            "inference": {
                "subject": rule["subject_display"],
                "condition": " И ".join(c["text"] for c in rule["conditions"]),
                "consequence": rule["consequence"],
            },
            "conclusions": [c["rule"]["consequence"][:200] for c in result["conclusions"]],
            "steps": steps,
            "llm_required": False,
        }
    return {
        "request": str(request)[:300],
        "rules": [r["text"][:200] for r, _ in result["gaps"]],
        "conditions": [
            {"condition": cond["text"][:200], "status": res["status"]}
            for _, checks in result["gaps"] for cond, res in checks
        ],
        "llm_required": False,
    }


def reason(request, records, now=None, meant=None):
    """Главная точка входа: dict(kind, text, ...) или None."""
    try:
        return Reasoner(records, request=request, now=now, meant=meant).answer()
    except Exception:
        return None


# ------------------------------------------------------------
# Сторож правил и контекст для LLM
# ------------------------------------------------------------

def _premise_ids(reasoner, conclusion):
    ids = set()
    ref = conclusion["rule"].get("ref") or {}
    if ref.get("memory_id"):
        ids.add(ref["memory_id"])
    for _, res in conclusion["checks"]:
        fact = res.get("fact") or {}
        if fact.get("derived_from") is not None:
            ids |= _premise_ids(reasoner, reasoner.conclusions[fact["derived_from"]])
        elif (fact.get("ref") or {}).get("memory_id"):
            ids.add(fact["ref"]["memory_id"])
    counter = conclusion.get("counterexample")
    if counter is not None and (counter.get("ref") or {}).get("memory_id"):
        ids.add(counter["ref"]["memory_id"])
    return ids


def alert_text(alert):
    if alert["counterexample"]:
        return f"⚠ Наблюдение противоречит правилу «{alert['rule'].rstrip('.')}»: {alert['status']}."
    return f"По правилу «{alert['rule'].rstrip('.')}»: {alert['consequence']}. Статус: {alert['status']}."


def alerts_for_record(records, memory_id, now=None, meant=None):
    """Что нового следует из только что записанного факта или правила (сторож правил).

    Только сообщает: ничего не делает в мире и ничего не меняет в памяти.
    """
    try:
        reasoner = Reasoner(records, now=now, meant=meant)
        reasoner.run()
    except Exception:
        return []
    alerts = []
    for conclusion in reasoner.conclusions:
        premises = _premise_ids(reasoner, conclusion)
        if memory_id not in premises:
            continue
        alert = {
            "rule": conclusion["rule"]["text"],
            "consequence": conclusion["rule"]["consequence"],
            "status": reasoner.status_of(conclusion),
            "counterexample": conclusion.get("counterexample") is not None,
            "key": hashlib.sha256(json.dumps(
                [conclusion["rule"]["text"], sorted(str(p) for p in premises)],
                ensure_ascii=False).encode("utf-8")).hexdigest(),
        }
        alert["text"] = alert_text(alert)
        alerts.append(alert)
    return alerts


def context_lines(records, request="", limit=3, now=None, meant=None):
    """Короткий список выводов по правилам владельца — для подсказки LLM."""
    try:
        reasoner = Reasoner(records, request=request, now=now, meant=meant)
        reasoner.run()
    except Exception:
        return []
    lines = []
    for conclusion in reasoner.conclusions[-limit:]:
        lines.append(f"• правило «{conclusion['rule']['text'].rstrip('.')}» → "
                     f"{conclusion['rule']['consequence']} ({reasoner.status_of(conclusion)})")
    return lines
