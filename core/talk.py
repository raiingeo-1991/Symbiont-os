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
# У «воскресенья» словарь считает начальной формой «воскресение».
DAYS = {"понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье", "воскресение"}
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


# Модель читает память владельца его же словами. Без подписи «я делаю обход» она может принять
# за себя, поэтому у каждой строки названо, кто говорит, а правило стоит рядом.
WHOSE_WORDS = ("Записи сделаны словами владельца: «я», «мне», «мой» в них — это владелец, а не ты. "
               "«Услышано» — слова кого-то рядом, не владельца.")


def who_said(record):
    """Чьи это слова: владельца, услышанные микрофоном или записанные самой программой."""
    source = str(getattr(record, "source", "") or "")
    # Ночной разбор переписывает незавершённое дословно: это тоже слова владельца.
    return {"human": "владелец", "night_worker": "владелец", "mic": "услышано",
            "symbiont": "Симбионт"}.get(source, "запись")


def signed(record, limit=180):
    """Строка памяти с подписью: «владелец: «я делаю обход на работе»»."""
    text = " ".join(str(record.text).split())
    return f"{who_said(record)}: «{text[:limit]}»"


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


# ------------------------------------------------------------------ «да» и «нет» на вопрос Сима

YES = re.compile(r"^\W*(да|ага|угу|верно|точно|конечно|именно)\b", re.IGNORECASE)
NO = re.compile(r"^\W*(нет|неа|не то|разное|другое)\b", re.IGNORECASE)

# ------------------------------------------------------------------ отвечает ли запись на вопрос

WHICH_TIME = {"день", "число", "месяц", "год", "время", "час", "неделя"}
PERSONS = frozenset("""я меня мне мной ты тебя тебе тобой он его ему она ее ей мы нас нам нами вы вас вам
    они их им себя себе собой сам сама сами никто никого никому""".split())
NEAR_PLACE = frozenset("в во на у под над за около возле из с со от до к ко между при через напротив вокруг".split())
PLACES = frozenset("""дома домой здесь тут там наверху внизу слева справа снаружи внутри рядом везде нигде
    никуда туда сюда""".split())
OBLIQUE = ("gent", "datv", "accs", "ablt", "loct")


def wanted(question):
    """Чего ждёт вопрос: (вид, падежи).

    Виды: «число», «время», «место», «имя» — как зовут, «кто» — любой человек, иначе «предмет».
    """
    words = words_of(question)
    has = set(words)
    # «Какого числа», «до какого месяца», «в каком году».
    which_time = any(first.startswith("как") and first != "как" and word_forms.lemma(second) in WHICH_TIME
                     for first, second in zip(words, words[1:]))
    if has & {"часто", "когда", "скольки"} or ("во" in has and "сколько" in has) or which_time:
        return "время", None
    if has & {"сколько", "почем", "почём"}:
        return "число", None
    if has & {"зовут", "звать", "назвали"}:
        return "имя", ("nomn",)
    if has & {"где", "куда", "откуда"}:
        return "место", None
    if "кому" in has:
        return "кто", ("datv",)
    if "кто" in has:
        return "кто", ("nomn",)
    if "кем" in has and not has & {"с", "со", "над", "под", "за", "перед", "между"}:
        return "предмет", None          # «кем работает Костя?» — о занятии, а не о человеке
    if has & {"кого", "кем", "ком"}:
        return "кто", OBLIQUE
    return "предмет", None


def _places(words, asked_about):
    """Номера слов, которые называют место: «в сейфе», «к нам», «дома».

    Слова самого вопроса не в счёт: «ключ от дачи» — не место.
    """
    out = []
    for i, word in enumerate(words):
        if word in PLACES and not asked_about(word):
            out.append(i)
        if word not in NEAR_PLACE:
            continue
        street = None
        for j in range(i + 1, min(i + 4, len(words))):
            near = words[j]
            if near in PERSONS and word != "на":
                if not asked_about(near):
                    out.append(j)
                break
            if not word_forms.is_noun(near):
                if j == i + 1 and str(getattr(word_forms.best_tag(near), "POS", "")) == "ADJF":
                    street = j              # «на Лесную», «в синей»
                continue
            street = None
            base = word_forms.lemma(near)
            company = word in ("с", "со") and "gent" not in word_forms.cases(near)     # «с Дашей»
            if not (company or asked_about(near) or base in DAYS | MONTHS | MOMENTS | {"раз"}
                    or word_forms.is_count(near)):
                out.append(j)
            break
        if street is not None and not asked_about(words[street]) and not word_forms.is_count(words[street]):
            out.append(street)
    return out


def found(question, text, same, pronouns=True):
    """Номера слов записи, похожих на ответ: то, чего ждёт вопрос, кроме слов самого вопроса.

    same(слово вопроса, слово записи) — одно ли это слово. pronouns=False — «я» и «он» ещё не
    ответ на «кто?»: «я машину хотел продать», а дальше «нашёлся один, Рустам».
    """
    kind, cases = wanted(question)
    asked, words = words_of(question), words_of(text)
    asked_about = lambda word: any(same(a, word) for a in asked)
    if kind == "место":
        return _places(words, asked_about)
    which = any(word.startswith("как") and word != "как" for word in asked)     # «какой», «какого»
    out = []
    for i, word in enumerate(words):
        if pronouns and kind == "кто" and word in PERSONS:
            out.append(i)
            continue
        if asked_about(word):
            continue
        base, tag = word_forms.lemma(word), word_forms.best_tag(word)
        count = word.isdigit() or bool(word_forms.is_count(word))
        if (kind == "число" and count
                or kind == "время" and (count or base in DAYS | MONTHS | MOMENTS or word in MOMENTS)
                or kind in ("имя", "кто") and any(word_forms.can_be(word, case) for case in cases)
                or kind == "предмет" and (str(tag.POS) == "NOUN" and not count
                                          or which and (count or str(tag.POS) == "ADJF"))):
            out.append(i)
    return out


def answers(question, text, same, pronouns=True):
    """Есть ли в записи что-то похожее на ответ, а не только слова самого вопроса."""
    # Без словаря не понять; ведём себя как раньше.
    return not word_forms.available() or bool(found(question, text, same, pronouns))


# «На чём я езжу?» — «езжу на ладе»: предлог и падеж ответа те же, что в вопросе.
_ROLE = {"что": ("accs",), "чего": ("gent", "accs"), "чему": ("datv",), "чем": ("ablt", "loct"), "кого": ("gent", "accs"),
         "кому": ("datv",), "кем": ("ablt",), "ком": ("loct",)}
_NO_PREPOSITION_CASES = {"чем": ("ablt",)}


def same_role(question, text, same):
    """Есть ли в записи предмет с тем же предлогом и падежом, что в вопросе: «во что» — «в шахматы».

    «Я курю?» спрашивает не о предмете: ответ — само действие, «не курю уже год».
    """
    asked, words = words_of(question), words_of(text)
    place = next((i for i, word in enumerate(asked) if word.replace("ё", "е") in _ROLE), None)
    if place is None:
        return wanted(question)[0] == "предмет" and not any(word.startswith("как") for word in asked)
    plain = {"во": "в", "со": "с", "ко": "к", "обо": "о", "об": "о"}
    before = asked[place - 1] if place else ""
    before = plain.get(before, before) if str(getattr(word_forms.best_tag(before), "POS", "")) == "PREP" else ""
    cases = _ROLE[asked[place].replace("ё", "е")]
    if not before:
        cases = _NO_PREPOSITION_CASES.get(asked[place], cases)
    for i, word in enumerate(words):
        if not (word_forms.is_noun(word) or str(getattr(word_forms.best_tag(word), "POS", "")) == "ADJF") or any(
                same(a, word) for a in asked) or word_forms.lemma(word) in DAYS | MONTHS | MOMENTS:
            continue
        near = next((words[j] for j in range(i - 1, max(-1, i - 3), -1)
                     if str(getattr(word_forms.best_tag(words[j]), "POS", "")) == "PREP"), "")
        if plain.get(near, near) == before and set(cases) & word_forms.cases(word):
            return True
    return False
