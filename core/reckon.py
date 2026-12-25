"""Счёт и время: «который час», «15 процентов от 340», «когда я последний раз менял масло», «что я говорил вчера».

Модель для этого не нужна: считает код. Рядом с числом всегда показано, из чьих слов оно вышло, чтобы
владелец мог проверить. Не об этом спросили или данных нет — None, и отвечает обычная память.
"""

from __future__ import annotations

import ast
import operator
import re
from datetime import date, datetime, timedelta

from core.memory_record import meant
from core.utils import parse_iso

DAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
_DAY = re.compile(r"(?:(понедельник)|(вторник)|(сред)|(четверг)|(пятниц)|(суббот)|(воскресен))(?:а|у|ом|е|ы|ой|ей|ь[еяю]|ьем|и[еяю]|ием)?")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")
SHIFT = {"позавчера": -2, "вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2}
SHOWN = 10
_MONTH = "|".join(MONTHS)
_DATE = re.compile(rf"\b(\d{{1,2}})(?:-?го)?\s+({_MONTH})(?:\s+(\d{{4}}))?", re.IGNORECASE)
_MONEY = re.compile(r"(\d[\d ]{0,30}(?:[.,]\d{1,30})?)\s{0,9}(злот\w*|зл\b|pln|руб\w*|евро|доллар\w*|грив\w*|тенге)", re.IGNORECASE)
_SPENT = re.compile(r"\b(?:потратил\w*|истратил\w*|заплатил\w*|отдал\w*|ушло|вышло)\b", re.IGNORECASE)
_BACK = re.compile(r"\b(?:вернул\w*|получил\w*|заработал\w*|продал\w*|зарплат\w*|долг\w*)\b", re.IGNORECASE)
_LAST = re.compile(r"\b(?:в\s+)?последн(?:ий|юю)\s+раз\b|\bдавно\s+ли\b", re.IGNORECASE)


_WAS_AT = re.compile(r"\b(?:был[аи]?|быва\w+|ездил\w*|ходил\w*|съездил\w*|сходил\w*)\s+(?:у|к|ко|в|во|на)\b")


def names_money(text):
    """«500 злотых» — это деньги, хотя слова такого нет."""
    return bool(_MONEY.search(str(text)))


def answer(question, now, find, said):
    """now — местное время. find(слова) — записи владельца, где есть всё названное, новые первыми; find(слова, True) —
    где это место: «был у деда», «ездил к деду», но не «дед приехал».
    said(с, по) — [(когда, реплика)] за этот срок по порядку."""
    text = " ".join(str(question or "").lower().replace("ё", "е").split()).strip(" ?!.")
    if not text or len(text) > 200:
        return None
    for part in (_clock, _arithmetic, _last_time, _how_many_times, _how_much, _debt, _age, _until, _what_was):
        found = part(text, now, find, said)
        if found:
            return found
    return None


# ------------------------------------------------------------------ часы и календарь

def _weekday(word):
    """Номер дня по любой форме слова: «в субботу» → 5. Словарь форм для семи слов не нужен."""
    found = _DAY.fullmatch(word)
    return found.lastindex - 1 if found else None


def _day(moment):
    return f"{DAYS[moment.weekday()]}, {moment.day} {MONTHS[moment.month - 1]} {moment.year} года"


def _clock(text, now, find, said):
    if re.fullmatch(r"(?:а |скажи |подскажи )*(?:сколько (?:сейчас )?времени|который (?:сейчас |теперь )?час|сколько (?:сейчас )?на часах)(?: сейчас)?", text):
        return f"Сейчас {now:%H:%M}."
    rest = re.fullmatch(r"(?:а |скажи |подскажи )*как(?:ой|ое|ая)((?: (?:сегодня|сейчас|завтра|послезавтра|вчера|позавчера|был|была|было|будет"
                        r"|день|недели|число|дата))+)", text)
    if rest and re.search(r"день|число|дата", rest[1]):
        word = next((word for word in SHIFT if re.search(rf"\b{word}\b", text)), "сегодня")
        day = now + timedelta(days=SHIFT[word])
        was = {"среда": " была", "пятница": " была", "суббота": " была", "воскресенье": " было"}.get(DAYS[day.weekday()], " был")
        return f"{word.capitalize()}{was if SHIFT[word] < 0 else ''} {_day(day)}."
    return None


# ------------------------------------------------------------------ арифметика

_SIGNS = ((r"\bплюс\b|\bприбавить\b|\bи\b(?= \d)", "+"), (r"\bминус\b|\bотнять\b|\bвычесть\b|−|–", "-"),
          (r"\b(?:умножить|помножить|умноженн\w+)\s+на\b|[×х](?= ?\d)|\bx(?= ?\d)", "*"), (r"\b(?:разделить|поделить|делить|деленн\w+)\s+на\b|÷|(?<=\d) ?: ?(?=\d)", "/"))
_DOES = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg}


def _number(value):
    text = f"{value:.2f}".rstrip("0").rstrip(".") if abs(value) < 1e12 else f"{value:.6g}"
    whole, _, tail = text.partition(".")
    if len(whole.lstrip("-")) > 4:
        whole = f"{int(whole):,}".replace(",", " ")
    return whole + ("," + tail if tail else "")


def _value(node):
    if isinstance(node, ast.Expression):
        return _value(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _DOES:
        return _DOES[type(node.op)](_value(node.left), _value(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _DOES:
        return _DOES[type(node.op)](_value(node.operand))
    raise ValueError("не арифметика")


def _arithmetic(text, now, find, said):
    low = re.sub(r"^(?:а |ну |скажи |подскажи )*(?:сколько будет|посчитай|вычисли|чему равно|сколько это)\s*", "", text)
    asked = low != text
    for order, sign in ((r"(?:раздели|подели)\w* ([\d.,]+) на ([\d.,]+)", "/"), (r"умнож\w* ([\d.,]+) на ([\d.,]+)", "*"),
                        (r"слож\w* ([\d.,]+) (?:и|с) ([\d.,]+)", "+"), (r"прибав\w* к ([\d.,]+) ([\d.,]+)", "+"), (r"(?:отними|вычти) (?:от|из) ([\d.,]+) ([\d.,]+)", "-")):
        told = re.fullmatch(order, low)
        if told:
            low, asked = f"{told[1]} {sign} {told[2]}", True
    if asked:
        low = re.sub(r"^(\d+) на (\d+)$", r"\1 * \2", low)       # «сколько будет 7 на 8»
    low = re.sub(r"(?<=\d) (?=\d{3}\b)", "", low.replace(",", "."))
    low = re.sub(r"(\d{1,30}(?:\.\d{1,30})?)\s{0,9}(?:%|процент\w*)\s+(?:от|с|из)\s+(\d+(?:\.\d+)?)", r"(\1/100*\2)", low)
    low = re.sub(r"(\d{1,30}(?:\.\d{1,30})?)\s{0,9}([+-]|плюс|минус)\s{0,9}(\d{1,30}(?:\.\d{1,30})?)\s{0,9}(?:%|процент\w*)", lambda m: f"({m[1]}{'-' if m[2] in ('-', 'минус') else '+'}{m[1]}*{m[3]}/100)", low)
    for words, sign in _SIGNS:
        low = re.sub(words, sign, low)
    low = low.strip(" =?")
    if not re.fullmatch(r"[\d.+\-*/() ]{3,80}", low) or not re.search(r"\d\)?\s*[+\-*/]\s*\(?\d", low) or not (asked or re.search(r"[+*/%×÷]|процент|плюс|минус|умнож|дел", text)):
        return None
    try:
        return f"{_number(_value(ast.parse(low, mode='eval')))}."
    except ZeroDivisionError:
        return "На ноль делить нельзя."
    except (ValueError, SyntaxError, OverflowError):
        return None


# ------------------------------------------------------------------ срок, о котором спросили

def _period(text, now):
    """(с какого мига, по какой, как назвать) или None: «вчера», «на прошлой неделе», «в субботу», «5 декабря»."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for word in ("позавчера", "вчера", "сегодня"):
        if re.search(rf"\b{word}\b", text):
            start = day + timedelta(days=SHIFT[word])
            return start, start + timedelta(days=1), word
    if re.search(r"\b(?:итог\w* дня|за день)\b", text):
        return day, now + timedelta(seconds=1), "сегодня"
    monday = day - timedelta(days=day.weekday())
    if re.search(r"\bпрошл\w+ недел", text):
        return monday - timedelta(days=7), monday, "на прошлой неделе"
    if re.search(r"\bэт\w+ недел|\bитог\w* недели", text):
        return monday, now + timedelta(seconds=1), "на этой неделе"
    if re.search(r"\b(?:за|последн\w+) недел", text):
        return day - timedelta(days=6), now + timedelta(seconds=1), "за неделю"
    first = day.replace(day=1)
    if re.search(r"\bпрошл\w+ месяц", text):
        return (first - timedelta(days=1)).replace(day=1), first, "в прошлом месяце"
    if re.search(r"\bэт\w+ месяц|\bитог\w* месяца", text):
        return first, now + timedelta(seconds=1), "в этом месяце"
    if re.search(r"\b(?:за|последн\w+) месяц", text):
        return day - timedelta(days=30), now + timedelta(seconds=1), "за месяц"
    if re.search(r"\bэт\w+ год|\bза год\b", text):
        return (first.replace(month=1) if "эт" in text else day - timedelta(days=365)), now + timedelta(seconds=1), "за год"
    ago = re.search(r"\b(\d{1,3}) (?:дн\w+|день) назад\b", text)
    if ago:
        start = day - timedelta(days=int(ago[1]))
        return start, start + timedelta(days=1), f"{start:%d.%m}"
    dated = _DATE.search(text)
    if dated:
        start = _this_date(dated, now, past=True)
        return (day.replace(year=start.year, month=start.month, day=start.day),
                day.replace(year=start.year, month=start.month, day=start.day) + timedelta(days=1), f"{start.day} {MONTHS[start.month - 1]}") if start else None
    named = re.search(r"\bв[о]? (?:прошл\w+ )?([а-я]+)\b", text)
    number = _weekday(named[1]) if named else None
    if number is not None:
        back = (day.weekday() - number) % 7 or 7
        start = day - timedelta(days=back)
        return start, start + timedelta(days=1), f"{named[0]} ({start:%d.%m})"
    return None


def _without_period(text):
    """Вопрос без слов о сроке: искать в памяти надо остальное."""
    text = re.sub(r"\b(?:позавчера|вчера|сегодня|сейчас)\b|\b(?:на|за|в|с начала)? ?(?:эт\w+|прошл\w+|последн\w+) (?:недел\w+|месяц\w*|год\w*)"
                  r"|\bза (?:неделю|месяц|год|день|все время)\b|\b\d{1,3} (?:дн\w+|день) назад\b", " ", _DATE.sub(" ", text))
    return " ".join(text.split())


# ------------------------------------------------------------------ по памяти

def _when(record):
    """Когда это было: день записи, а «вчера» и «позавчера» в ней — на день-два раньше."""
    at = parse_iso(record.created_at).astimezone()
    low = meant(record).lower()
    return at + timedelta(days=-2 if "позавчера" in low else -1 if re.search(r"\bвчера\b", low) else 0)


def _ago(then, now):
    days = (now.date() - then.date()).days
    return {0: "сегодня", 1: "вчера", 2: "позавчера"}.get(days) or f"{_count(days, 'день', 'дня', 'дней')} назад"


def _count(number, one, few, many):
    tail = number % 100
    word = many if 10 < tail < 20 else one if tail % 10 == 1 else few if 1 < tail % 10 < 5 else many
    return f"{number} {word}"


def _quote(record):
    text = " ".join(str(record.text).split())
    return f"«{text[:140].rstrip(' .,;:') + '…' if len(text) > 140 else text.rstrip('.')}»"


def _last_time(text, now, find, said):
    if not _LAST.search(text) or not re.search(r"\bкогда\b|\bдавно\b|\bсколько\b", text):
        return None
    words = re.sub(r"\b(?:когда|давно|ли|сколько|времени|прошло|я|мы|это|было|с|тех|пор)\b", " ", _LAST.sub(" ", text))
    found = sorted(find(" ".join(words.split()), bool(_WAS_AT.search(text))), key=_when, reverse=True)
    if not found:
        return None
    line = f"Последний раз {_when(found[0]):%d.%m}, {_ago(_when(found[0]), now)}: {_quote(found[0])}."
    return line + (f" До этого {_when(found[1]):%d.%m}: {_quote(found[1])}." if len(found) > 1 else "")


def _how_many_times(text, now, find, said):
    if not re.search(r"\bсколько раз\b", text):
        return None
    span = _period(text, now)
    words = re.sub(r"\b(?:сколько|раз|я|мы|за|уже|всего)\b", " ", _without_period(text))
    found = [record for record in find(" ".join(words.split()), bool(_WAS_AT.search(text))) if span is None or span[0] <= _when(record) < span[1]]
    days = sorted({_when(record).date(): record for record in found}.items())
    if not days:
        return None
    listed = ", ".join(f"{day:%d.%m}" for day, _ in days[-SHOWN:])
    more = "" if len(days) <= SHOWN else "последние: "
    return (f"{_count(len(days), 'раз', 'раза', 'раз')}{' ' + span[2] if span else ''}, с твоих слов: {more}{listed}. "
            f"Последний: {_quote(days[-1][1])}.")


def _how_much(text, now, find, said):
    if not re.search(r"\bсколько\b", text) or not _SPENT.search(text):
        return None
    span = _period(text, now)
    words = re.sub(r"\b(?:сколько|всего|денег|я|мы|мне|нам|на|за|в|у|меня)\b", " ", _without_period(_SPENT.sub(" ", text)))
    sums, lines = {}, []
    for record in reversed(find(" ".join(words.split())) if words.strip() else []):
        when, low = _when(record), meant(record).lower()
        if span and not span[0] <= when < span[1] or _BACK.search(low):
            continue
        for amount, unit in _MONEY.findall(low):
            value = float(amount.replace(" ", "").replace(",", "."))
            unit = {"зл": "злотых", "pln": "злотых"}.get(unit, "злотых" if unit.startswith("злот") else "рублей" if unit.startswith("руб")
                                                         else "гривен" if unit.startswith("грив") else "долларов" if unit.startswith("долл") else unit)
            sums[unit] = sums.get(unit, 0) + value
            lines.append(f"  • {_number(value)} — {_quote(record)} ({when:%d.%m})")
    if len(lines) < 2:
        return None                                 # одна трата — обычный ответ из памяти, складывать нечего
    total = " и ".join(f"{_number(value)} {unit}" for unit, value in sums.items())
    hidden = [f"  и ещё {len(lines) - SHOWN}"] if len(lines) > SHOWN else []
    return "\n".join([f"{total}{' ' + span[2] if span else ''}, если сложить то, что ты называл:", *lines[-SHOWN:], *hidden])


def _debt(text, now, find, said):
    """«Сколько мне должен Марек?» — дал в долг минус вернул."""
    match = re.fullmatch(r"(?:а )?сколько (?:денег )?(?:мне )?(?:еще )?долж(?:ен|на) (?:мне )?([а-я]+(?: [а-я]+)?)", text)
    if not match or match[1].split()[0] in ("я", "быть"):
        return None
    left, lines, units = 0.0, [], set()
    for record in reversed(find(match[1])):
        low = meant(record).lower()
        money = _MONEY.search(low)
        sign = -1 if re.search(r"\bвернул\w*|\bотдал\w* (?:мне|долг)", low) else 1 if re.search(r"\bв долг\b|\bодолжил\w*|\bзанял\w*", low) else 0
        if money and sign:
            value = float(money[1].replace(" ", "").replace(",", "."))
            left, units = left + sign * value, units | {money[2][:3]}
            lines.append(f"  • {'дал' if sign > 0 else 'вернул'} {_number(value)} — {_quote(record)} ({_when(record):%d.%m})")
    if len(units) != 1 or not any("дал" in line for line in lines):
        return None
    word = {"зло": "злотых", "зл": "злотых", "pln": "злотых", "руб": "рублей", "гри": "гривен", "дол": "долларов"}.get(units.pop(), "")
    return "\n".join([f"{_number(left)} {word}".strip() + ", если считать по твоим словам:", *lines[-SHOWN:]])


def _age(text, now, find, said):
    match = re.fullmatch(r"(?:а )?сколько (?:сейчас |уже )?(?:лет ([а-я ]{2,40})|([а-я ]{2,40}?) (?:сейчас |уже )?лет)", text)
    if not match or (match[1] or match[2]) in ("мне", "тебе", "нам", "вам"):
        return None                                 # о возрасте владельца знает профиль
    for record in find(f"{match[1] or match[2]} родиться") or find(match[1] or match[2]):
        born = _DATE.search(meant(record))
        if born and born[3] and re.search(r"\bрод\w+", meant(record).lower()):
            day = date(int(born[3]), MONTHS.index(born[2].lower()) + 1, int(born[1]))
            years = now.year - day.year - ((now.month, now.day) < (day.month, day.day))
            return f"{_count(years, 'год', 'года', 'лет')}. С твоих слов: {_quote(record)}."
    return None


def _this_date(match, now, past=False):
    """Ближайшее такое число: впереди, а если past — позади."""
    month = MONTHS.index(match[2].lower()) + 1
    try:
        day = date(int(match[3] or now.year), month, int(match[1]))
        if not match[3] and past and day > now.date():
            day = day.replace(year=now.year - 1)
        elif not match[3] and not past and day < now.date():
            day = day.replace(year=now.year + 1)
    except ValueError:
        return None
    return day


def _until(text, now, find, said):
    left = re.search(r"\b(?:сколько(?: осталось)?(?: дней| недель| времени)?(?: осталось)?|скоро ли)\s+(?:до|к)\s+(.+)|\bчерез сколько (?:дней|недель)?\s*(.+)", text)
    since = re.search(r"\bсколько (?:дней|недель|времени) прошло (?:с|со)\s+(.+)", text)
    if not left and not since:
        return None
    about, why = next(group for group in (left or since).groups() if group), ""
    if since:
        dated = _DATE.search(about)
        day = _this_date(dated, now, past=True) if dated else None
        return f"С {day.day} {MONTHS[day.month - 1]} {day.year} года прошло {_count((now.date() - day).days, 'день', 'дня', 'дней')}." if day else None
    if re.search(r"\bнов\w+ год", about):
        day = date(now.year + 1, 1, 1)
    elif _DATE.search(about):
        day = _this_date(_DATE.search(about), now)
    else:
        number = _weekday(about.split()[-1])
        if number is not None:
            day = now.date() + timedelta(days=(number - now.weekday()) % 7 or 7)
        else:
            record = next((record for record in find(about) if _DATE.search(meant(record))), None)
            if record is None:
                return None
            day, why = _this_date(_DATE.search(meant(record)), now), f" С твоих слов: {_quote(record)}."
    if day is None:
        return None
    days = (day - now.date()).days
    return (f"{day.day} {MONTHS[day.month - 1]} — это сегодня." if not days
            else f"До {day.day} {MONTHS[day.month - 1]} {_count(days, 'день', 'дня', 'дней')}.") + why


def _what_was(text, now, find, said):
    if not re.search(r"\bчто (?:я|мы)? ?(?:тебе )?(?:говорил|рассказывал|делал|писал|сделал)\w*\b|\bчто (?:было|случилось|произошло)\b|\b(?:подвед\w+|какие|каков\w*) (?:у меня )?итог"
                     r"|\bитоги? (?:дня|недели|месяца)\b|\bрасскажи (?:про|что было)", text):
        return None
    span = _period(text, now)
    rest = re.sub(r"\b(?:что|я|мы|тебе|было|случилось|произошло|говорил\w*|рассказывал\w*|делал\w*|писал\w*|сделал\w*|подвед\w+|итог\w*|дня|недели|месяца|расскажи|про|какие|каков\w*|у|меня|в|во|на|за)\b", " ", _without_period(text))
    if span is None or [word for word in rest.split() if _weekday(word) is None]:
        return None                                 # «что я говорил вчера про огород» — ищет обычная память
    lines = said(span[0], span[1])
    if not lines:
        return f"{span[2].capitalize()} ты мне ничего не рассказывал."
    stamp = "%H:%M" if span[1] - span[0] <= timedelta(days=1) else "%d.%m"
    shown = [f"  • «{line}» ({when:{stamp}})" for when, line in lines[-SHOWN:]]
    return "\n".join([f"{span[2].capitalize()} ты рассказывал:"] + ([f"  сначала ещё {len(lines) - SHOWN}, потом:"] if len(lines) > SHOWN else []) + shown)
