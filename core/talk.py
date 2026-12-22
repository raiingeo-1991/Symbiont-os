"""Разговор целиком: что владелец сказал рядом с этой записью.

Люди рассказывают кусочками: «Возил Рекса к врачу» … «Марина зовут» … через три часа
«ой нет, в субботу». Каждая реплика лежит в памяти отдельно, а связывает их время.
Здесь ничего не хранится и не меняется: разговор собирается заново из дат записей,
поэтому работает и для старой памяти, и после переезда.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta

from core import word_forms
from core.utils import parse_iso

PAUSE = timedelta(minutes=10)       # молчали дольше — это уже другой разговор
RETURN = timedelta(hours=12)        # но поправить себя можно и через несколько часов
AT_ONCE = timedelta(minutes=2)
BEFORE, AFTER = 2, 6

_MARK = re.compile(
    r"^\W*(?:(?:ой|ай|а|ну|стоп|блин|тьфу)\W+)?"
    r"(?:(?<=\w)\W+)?(нет|не так|вернее|точнее|ошиб(?:ся|лась)|перепутал[а]?|оговорил(?:ся|ась)|поправка)\b(\W*)",
    re.IGNORECASE)
DAYS = {"понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"}
MONTHS = {"январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь",
          "октябрь", "ноябрь", "декабрь"}
MOMENTS = {"утро", "вечер", "день", "ночь", "неделя", "месяц", "год", "праздник", "обед", "выходной",
           "весна", "лето", "осень", "зима", "час", "минута", "отпуск", "каникулы", "число",
           "вечером", "утром", "днем", "ночью", "завтра", "послезавтра", "вчера", "сегодня"}


@dataclass
class Talk:
    before: list = field(default_factory=list)
    after: list = field(default_factory=list)
    fixes: list = field(default_factory=list)       # поправки владельца к этой записи

    def __bool__(self):
        return bool(self.before or self.after or self.fixes)


def words_of(text):
    return re.findall(r"[а-яёa-z]+|\d+", str(text or "").lower())


def correction(text):
    """Новые слова поправки («ой нет, в субботу» → «в субботу») или пусто."""
    text = str(text or "")
    mark = _MARK.match(text)
    if not mark:
        return ""
    rest = text[mark.end():].strip(" .,!-—")
    # «Нет хлеба» — не поправка: после голого «нет» нужна пауза, а перед ним — «ой».
    if mark[1].lower() in ("нет", "не так") and "," not in mark[2] and not re.match(r"\W*(ой|а|стоп)\b", text, re.I):
        return ""
    return rest if 0 < len(words_of(rest)) <= 5 else ""


def _slots(text):
    """[(вид, слово, стоит ли перед ним предлог)]: день, месяц, порядковое, число, имя, предмет."""
    out, after_preposition = [], False
    for word in words_of(text):
        base, tag = word_forms.lemma(word), word_forms.best_tag(word)
        kind = None
        if base in DAYS:
            kind = "день"
        elif base in MONTHS:
            kind = "месяц"
        elif word.isdigit() or word_forms.is_count(word):
            kind = "порядковое" if tag is not None and "Anum" in tag else "число"
        elif word_forms.is_name(word):
            kind = "имя"
        elif word_forms.is_noun(word):
            kind = "предмет"
        if kind:
            out.append((kind, word, after_preposition))
        after_preposition = tag is not None and str(tag.POS) == "PREP"
    return out


def _fits(new, text):
    """В реплике есть то, что поправка заменяет: день на день, имя на имя в том же падеже."""
    for kind, word, preposition in new:
        for other_kind, other, other_preposition in _slots(text):
            if kind != other_kind or word_forms.lemma(word) == word_forms.lemma(other):
                continue
            if kind in ("имя", "предмет") and not (
                    word_forms.same_case(word, other) and preposition == other_preposition):
                continue
            return True
    return False


def corrected(fix, moment, earlier):
    """Какую из прежних реплик [(время, запись)] поправляет эта; None — непонятно."""
    new = _slots(correction(fix.text))
    if not new and word_forms.available():
        return None                 # «нет, не надо» — отказ, а не поправка
    recent = [(at, record) for at, record in earlier if moment - at <= RETURN]
    for _, record in reversed(recent):
        if not correction(record.text) and _fits(new, record.text):
            return record
    if recent and moment - recent[-1][0] <= AT_ONCE:
        return recent[-1][1]        # сказано тут же: поправляет только что сказанное
    return None


def around(vault, record, is_question):
    """Разговор, в котором прозвучала запись владельца."""
    at = parse_iso(record.created_at)
    lines = [(parse_iso(m.created_at), m) for m in vault.owner_lines(
        (at - RETURN).isoformat(), (at + 2 * RETURN).isoformat())]
    place = next((i for i, (_, m) in enumerate(lines) if m.memory_id == record.memory_id), None)
    talk = Talk()
    if place is None:
        return talk
    for step, found, limit in ((-1, talk.before, BEFORE), (1, talk.after, AFTER)):
        i = place + step
        while 0 <= i < len(lines) and len(found) < limit and abs(lines[i][0] - lines[i - step][0]) <= PAUSE:
            if not is_question(lines[i][1].text):
                found.append(lines[i][1])
            i += step
    talk.before.reverse()
    told = [(moment, m) for moment, m in lines if not is_question(m.text)]
    near = {m.memory_id for m in talk.after}
    for i, (moment, m) in enumerate(told):
        if moment >= at and m.memory_id != record.memory_id and correction(m.text):
            target = corrected(m, moment, told[:i])
            if target is None:
                continue
            if target.memory_id == record.memory_id:
                talk.fixes.append(m)
            elif target.memory_id in near and m.memory_id not in near:
                talk.after.append(m)        # поправка к продолжению, сказанная позже
    fixed = {m.memory_id for m in talk.fixes}
    talk.after = [m for m in talk.after if m.memory_id not in fixed]
    return talk


# ------------------------------------------------------------------ отвечает ли запись на вопрос

def wanted(question):
    """Чего ждёт вопрос: («число»|«время»|«имя», падеж) или («предмет», None)."""
    words = words_of(question)
    has = set(words)
    if "сколько" in has:
        return "число", None
    if "когда" in has or "скольки" in has or (
            has & {"какой", "какого", "какое", "какому"} and has & {"день", "дня", "дню", "числа", "число"}):
        return "время", None
    if "кому" in has:
        return "имя", "datv"
    if has & {"кто", "зовут", "звать", "назвали"}:
        return "имя", "nomn"
    return "предмет", None


def answers(question, text, same):
    """Есть ли в записи что-то похожее на ответ, а не только слова самого вопроса.

    same(слово вопроса, слово записи) — одно ли это слово.
    """
    if not word_forms.available():
        return True         # без словаря не понять; ведём себя как раньше
    kind, case = wanted(question)
    asked = words_of(question)
    which = any(word.startswith("как") and word != "как" for word in asked)     # «какой», «какого»
    for word in words_of(text):
        if any(same(a, word) for a in asked):
            continue
        base, tag = word_forms.lemma(word), word_forms.best_tag(word)
        count = word.isdigit() or bool(word_forms.is_count(word))
        if kind == "число" and count:
            return True
        if kind == "время" and (count or base in DAYS | MONTHS | MOMENTS or word in MOMENTS):
            return True
        if kind == "имя" and word_forms.can_be(word, case):
            return True
        if kind == "предмет" and (str(tag.POS) == "NOUN" and not count
                                  or which and (count or str(tag.POS) == "ADJF")):
            return True
    return False
