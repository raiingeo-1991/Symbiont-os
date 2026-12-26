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
from functools import lru_cache

from core import word_forms
from core.memory_record import SHOWN
from core.utils import parse_iso

PAUSE = timedelta(minutes=10)       # молчали дольше — это уже другой разговор
RETURN = timedelta(hours=12)        # но поправить себя можно и через несколько часов
AT_ONCE = timedelta(minutes=2)
BEFORE, AFTER = 2, 6

_MARK = re.compile(
    r"^\W*(?:(?:ой|ай|а|ну|стоп|блин|тьфу)\W+)?"
    r"(?:(?<=\w)\W+)?(нет|не так|верне[ей]|точне[ей]|ошиб(?:ся|лась)|перепутал[а]?|оговорил(?:ся|ась)|поправка"
    r"|(?:на|со)?вру|(?:на|со)врал[а]?|в смысле|хотел[а]? сказать)\b(\W*)",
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
               "«Услышано» и «показано» — слова кого-то другого, не владельца.")


def who_said(record):
    """Чьи это слова: владельца, услышанные микрофоном, вставленные владельцем или записанные самой программой."""
    source = str(getattr(record, "source", "") or "")
    # Ночной разбор переписывает незавершённое дословно: это тоже слова владельца.
    return {"human": "владелец", "night_worker": "владелец", "mic": "услышано", SHOWN: "показано",
            "symbiont": "Симбионт", "xlink": "сообщил узел", "p2p": "сообщило другое устройство"}.get(source, "запись")


def signed(record, limit=180):
    """Строка памяти с подписью: «владелец: «я делаю обход на работе»»."""
    text = " ".join(str(record.text).split())
    return f"{who_said(record)}: «{text[:limit]}»"


def words_of(text):
    return re.findall(r"[а-яёa-z]+|\d+", str(text or "").lower())


def correction(text):
    """Новые слова поправки («ой нет, в субботу» → «в субботу») или пусто."""
    text = word_forms.from_latin(text)
    mark = _MARK.match(text)
    if not mark:
        return ""
    rest = text[mark.end():].strip(" .,!-—")
    # «Нет хлеба» — не поправка: после голого «нет» нужна пауза, а перед ним — «ой».
    if mark[1].lower() in ("нет", "не так") and "," not in mark[2] and not re.match(r"\W{0,20}(ой|а|стоп)\b", text, re.I):
        return ""
    return rest if 0 < len(words_of(rest)) <= 5 else ""


def _slots(text):
    """[(вид, слово, стоит ли перед ним предлог)]: день, месяц, порядковое, число, имя, предмет, какой он."""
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
        elif tag is not None and str(tag.POS) == "ADJF" and "Apro" not in tag:
            kind = "какой"
        if kind:
            out.append((kind, word, after_preposition))
        after_preposition = tag is not None and str(tag.POS) == "PREP"
    return out


def _replaces(new, old):
    """Поправка меняет день на день, имя на имя и «синюю» на «зелёную» в том же падеже."""
    (kind, word, preposition), (other_kind, other, other_preposition) = new, old
    if kind != other_kind or word_forms.lemma(word) == word_forms.lemma(other):
        return False
    return kind not in ("имя", "предмет", "какой") or word_forms.same_case(word, other) and preposition == other_preposition


def _fits(new, text):
    """В реплике есть то, что поправка заменяет."""
    return any(_replaces(slot, other) for slot in new for other in _slots(text))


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


# ------------------------------------------------------------------ мысль, сказанная кусками

HE = {"он": "masc", "его": "masc", "ему": "masc", "им": "мн", "него": "masc", "нему": "masc", "ним": "masc", "нем": "masc",
      "она": "femn", "ее": "femn", "ей": "femn", "ею": "femn", "нее": "femn", "ней": "femn", "нею": "femn",
      "оно": "neut", "они": "мн", "их": "мн", "них": "мн", "ими": "мн", "ними": "мн"}
CASE = {"он": "nomn", "она": "nomn", "оно": "nomn", "они": "nomn", "его": "accs", "него": "gent", "ее": "accs", "нее": "gent",
        "их": "accs", "них": "gent", "ему": "datv", "нему": "datv", "им": "datv", "ей": "datv", "ней": "datv",
        "ним": "ablt", "ею": "ablt", "нею": "ablt", "ими": "ablt", "ними": "ablt", "нем": "loct"}
CASE_AFTER = {"с": "ablt", "со": "ablt", "за": "ablt", "над": "ablt", "под": "ablt", "перед": "ablt", "между": "ablt", "к": "datv", "ко": "datv",
              "по": "datv", "о": "loct", "об": "loct", "в": "loct", "во": "loct", "на": "loct"}
# Это делают живые: «он приехал» — не график, «Эля его успокоила» — не фонарь.
ALIVE = frozenset("""понимать сказать говорить приехать прийти придти уехать уйти звонить позвонить спросить просить попросить смеяться
    плакать спать проснуться есть поесть болеть заболеть выздороветь поправиться устать любить бояться думать знать хотеть обещать
    помогать помочь купить продать подарить держать ругаться вернуться жить учиться играть гулять молчать обидеться родиться умереть
    прислать написать ответить отвечать кашлять чихать пить готовить забыть найти успокоить защищать защитить разбудить накормить
    обнять поцеловать ругать лечить одеть искупать мыть воспитывать хвалить похвалить угостить ждать встретить проводить""".split())
# «Машина не заводится», «завёл» — завёл машину; «сахар кончился», «купил» — купил сахар.
HANDLED = frozenset("""починить чинить завести купить найти забрать включить выключить закрыть открыть заменить поменять почистить
    помыть убрать отремонтировать выкинуть выбросить продать отдать вернуть поставить положить принести привезти покрасить съесть выпить
    полить постирать зарядить залить долить перекрыть потушить оплатить отправить получить проверить потерять сломать снять
    разобрать собрать сдать взять""".split())
THINGS = frozenset("""починить чинить завести включить выключить закрыть открыть заменить поменять почистить отремонтировать выкинуть
    выбросить продать поставить покрасить съесть выпить зарядить залить долить перекрыть потушить оплатить сломать разобрать собрать""".split())
# И через несколько часов: «завёл» — ту машину, что не заводилась.
SOLVED = {"завести": r"не завод", "починить": r"слома|не работа|гуд|теч|стуч|барахл|не включа|погас", "купить": r"конч|не осталось",
          "отремонтировать": r"слома|не работа|гуд|теч|стуч|барахл|не включа", "найти": r"потеря|пропал|не могу найти", "забрать": r"отдал|сдал"}
WORKS_AGAIN = {"работать", "заработать", "завестись", "включиться", "загореться", "ожить"}
AT_HAND = 6             # дальше в разговор за тем, о ком речь, не ходим
REMEMBERED = timedelta(days=14)     # «ей лучше» через четыре дня после «Ольга заболела»
LONG = 300              # знаков: в длинном рассказе и так всё сказано


def _said(text):
    """Есть ли во фразе, о чём говорят, и что о нём говорят: (подлежащее, сказуемое)."""
    subject, verb, after = False, None, ""
    for word in words_of(text):
        tag = word_forms.best_tag(word)
        kind = "ЧИСЛО" if word.isdigit() else str(tag.POS) if tag is not None else ""
        lasting = after == "ADJF" and word_forms.lemma(word) in MOMENTS         # «второй день не ест»
        cases = word_forms.cases(word) if kind in ("NOUN", "NPRO") and after not in ("PREP", "ЧИСЛО") and not lasting else ()
        # «Купила масло»: масло после глагола — не тот, кто купил.
        subject = subject or "nomn" in cases and (verb is None or "accs" not in cases)
        verb = verb or (tag if kind in ("VERB", "PRTS", "ADJS", "PRED") else None)
        after = kind
    return subject, verb


def _whom(gender, earlier, only_people=False, known=(), only_things=False):
    """Кто такой «он»: последнее подходящее слово разговора. Действующее лицо важнее предмета.
    Без рода — о ком шла речь: только подлежащее. known — имена, которые владелец назвал: «собаку зовут Гром»."""
    for text in reversed(earlier[-AT_HAND:]):
        found = []
        for place, word in enumerate(re.findall(r"[А-Яа-яЁё]+", text)):
            tag = word_forms.best_tag(word)
            if tag is None or str(tag.POS) != "NOUN" or word_forms.lemma(word) in DAYS | MONTHS | MOMENTS:
                continue
            if gender == "мн" and (word_forms.is_name(word) or str(tag.number) != "plur"):
                continue                                    # «Эли» — это о ней одной
            named = word_forms.lemma(word) in known
            fits = [alive or named for kind, alive in word_forms.agreement(word) if kind == gender or gender is None and kind != "мн"]
            if only_things and any(fits):
                continue
            nominative = "nomn" in word_forms.cases(word)
            if fits and (any(fits) or not only_people) and (gender or nominative):
                found.append((nominative and any(fits), any(fits), nominative, -place, word))
        if found:
            return max(found)[-1]
    return None


def _pronoun(word, before):
    """(род, падеж): «с ним» — он, «к ним» и «отправлю им» — они, «меньше смотреть в него» — винительный."""
    if word == "ним" and before in ("к", "ко", "по"):
        return "мн", "datv"
    if word in ("него", "нее", "них") and before in ("в", "во", "на", "за", "про", "через"):
        return HE[word], "accs"
    return HE[word], CASE_AFTER.get(before, CASE[word]) if word in ("ней", "нем", "ним", "нею", "ними") else CASE[word]


def _named(text, match, word, earlier, lately, people, known):
    """Кем заменить местоимение, или None. При сомнении — None: чужое имя хуже, чем «он»."""
    words = words_of(text)
    before = words_of(text[:match.start()])
    gender, case = _pronoun(word, before[-1] if before else "")
    if _whom(gender, (text[:match.start()],), known=known) or re.search(r"[a-z]{3,}", text[:match.start()], re.IGNORECASE):
        return None                                         # «Гром погрыз свитер. Эля его защищала»: сказано тут же
    verbs = {word_forms.lemma(other) for other in words}
    thing = case == "accs" and bool(verbs & THINGS)         # «надо её поменять» — деталь, а не Оксану
    alive = not thing and (case in ("datv", "ablt") or before[-1:] in (["без"], ["у"], ["для"], ["после"]) or bool(verbs & ALIVE)
                           or word in ("он", "она") and _said(text)[1] is None and not re.search(r"\d", text))
    who = _whom(gender, earlier[-2:], alive, known, thing)
    if case == "nomn" and verbs & WORKS_AGAIN:              # «он снова работает» — котёл, что утром погас
        who = next(filter(None, (_whom(gender, (told,), known=known, only_things=True) for told in reversed(lately + earlier)
                                 if any(re.search(trouble, told.lower()) for trouble in SOLVED.values()))), who)
    if gender != "мн" and not thing:
        who = who or _whom(gender, earlier, True, known) or _whom(gender, lately, True, known) or _whom(gender, people, True, known)
    if not who:
        return None
    if case == "accs" and (re.search(r"\b(?:нет|не\s+(?:было|будет|хватает|видно))\b", text.lower())
                           or gender == "masc" and word_forms.lemma(who) in known):       # «сердиться на Грома», а не «на гром»
        case = "gent"
    return word_forms.inflect(who if word_forms.is_name(who) or word_forms.lemma(who) in known else who.lower(), case, gender)


@lru_cache(maxsize=4096)
def whole(text, earlier, lately=(), people=(), known=frozenset()):
    """Мысль целиком. earlier — прежние реплики этого разговора, старые первыми; lately — сказанное сегодня,
    people — о ком говорили на днях.

    «Машина опять», «не заводится» — «Машина опять не заводится». «Ольга лежит», «у неё температура» —
    «у Ольги температура». «Купил масло за 120», «ой, за 140» — «Купил масло за 140». Непонятно — как сказано.
    """
    text = str(text or "").strip()
    if not (earlier or lately or people) or not word_forms.available() or not words_of(text):
        return text
    fix = earlier and (correction(text) or _instead(text, earlier[-1]) or _oops(text, earlier[-1]))
    if fix:
        for new in _slots(fix):
            for old in _slots(earlier[-1]):
                if _replaces(new, old) and new[2] == old[2]:
                    said = re.search(rf"\b{re.escape(new[1])}\b", fix, re.IGNORECASE)[0]           # «Ирене», а не «ирене»
                    return re.sub(rf"\b{re.escape(old[1])}\b", said, earlier[-1], count=1, flags=re.IGNORECASE)
        return text
    words = words_of(text)
    for match in re.finditer(r"[а-яё]+", text, re.IGNORECASE):
        word = match[0].lower().replace("ё", "е")
        if word in HE:
            after = words_of(text[match.end():])[:2]
            if word in ("его", "ее", "их") and (any(map(word_forms.is_noun, after[:1])) or len(after) > 1 and word_forms.is_noun(after[1])
                                                and str(word_forms.best_tag(after[0]).POS) == "ADJF"):
                continue                                    # «её новый телефон» — о телефоне
            who = _named(text, match, word, earlier, lately, people, known)
            if who is None:
                return text
            told, rest = text[:match.start()] + who, text[match.end():]
            also = re.match(r"(\s{1,20})(его|её|ее|их|ему|ей|им)\b", rest, re.IGNORECASE)       # «она его уронила»
            if also and (other := _named(told + rest, re.compile(also[2]).search(told + rest, len(told)), also[2].lower().replace("ё", "е"),
                                         earlier, lately, people, known)):
                rest = also[1] + other + rest[also.end():]
            return told + rest
    if not earlier:
        trouble = next((SOLVED[word_forms.lemma(word)] for word in words if word_forms.lemma(word) in SOLVED), None)
        before = next((told for told in reversed(lately) if trouble and re.search(trouble, told.lower())), "")
        return f"{text} {_handled(words, before)}".strip() if before else text
    before = earlier[-1].strip(" .,!…-—")
    if words[0] in ("там", "тут", "здесь"):
        where = re.findall(r"\b(в|на)\s+([а-яё]+)", before, re.IGNORECASE)
        return f"{where[-1][0]} {word_forms.inflect(where[-1][1], 'loct')} {text.split(None, 1)[-1]}" if where and len(words) > 1 else text
    subject, verb = _said(text)
    named, had_verb = _said(before)
    if len(words) > 6 or len(words_of(before)) > 6:
        return text
    holder = re.fullmatch(r"(?:а\s+)?у\s+(?:([а-яё]+)\s+)?([а-яё]+)", before, re.IGNORECASE)
    if holder and (holder[1] is None or str(word_forms.best_tag(holder[1]).POS) == "ADJF" or word_forms.is_person(holder[1]) and word_forms.is_name(holder[2])):
        return f"{before} {text}"                           # «у Давида», «температура 39»; но не «у меня диабет»
    if subject:
        return text
    unfinished = had_verb is None and not _complete(before)
    thing = not named and had_verb is None and re.fullmatch(r"[а-яё]+(?:\s+[а-яё]+)?", before, re.IGNORECASE) and any(
        word_forms.is_noun(word) and word_forms.cases(word) == {"accs"} for word in words_of(before))
    if thing and verb is not None:
        return f"{before} {text}"                           # «премию», «дали»
    if verb is not None and named and unfinished and not re.match(r"(?:а\s+)?у\s", before, re.IGNORECASE):
        # «Марек», «продал машину» и «ключи», «положил в куртку». Но не «Марина на работе», «устал»: устал не она.
        alive = _whom(None, earlier[-1:], True, known)
        fits = {kind for kind, _ in word_forms.agreement(alive)} if alive else set()
        gender = "мн" if str(verb.number) == "plur" else str(verb.gender)
        many = any("мн" in dict(word_forms.agreement(word)) and "nomn" in word_forms.cases(word) for word in words_of(before))     # «памперсы»
        strange = str(verb.tense) == "past" and gender not in fits and (fits or gender == "мн" and not many)
        mine = str(verb.person) in ("1per", "2per") and "tran" not in verb      # «Снег», «поеду домой»
        return text if strange or mine else f"{before} {text}"
    thing = _handled(words, before) if verb is not None and had_verb is not None else ""
    if thing:
        return f"{text} {thing}"
    if verb is not None:
        if str(verb.person) != "3per" or _before_verb(words):
            return text
        who = _whom("мн" if str(verb.number) == "plur" else None, earlier[-1:], known=known) or next((word for word in re.findall(r"[А-Яа-яЁё]+", before) if word_forms.is_person(word)
                                                 and "datv" in word_forms.cases(word)), None)
        # «Соня проснулась», «плачет»; «отдал куртку Мареку», «вернёт в пятницу».
        return f"{word_forms.inflect(who, 'nomn')} {text}" if who else text
    first = words[1 if len(words) > 1 and words[0] in ("минус", "плюс", "уже", "почти", "около", "примерно", "где-то", "всего") else 0]
    number = first.isdigit() or word_forms.is_count(first)
    if number and (unfinished or named or had_verb is not None):
        return f"{before} {text}"                           # «температура», «38 и 5»
    placed = re.search(r"\b(?:в|на|под|за)\s", before, re.IGNORECASE)
    if _only_where(words) and (had_verb is not None or named and not placed and unfinished):
        return f"{before} {text}"                           # «тёща приедет», «в субботу»
    return text


def _handled(words, before):
    """Что он сделал с вещью, о которой только что говорил: «завёл», «уже купил»."""
    tags = [(word, word_forms.best_tag(word)) for word in words]
    verbs = [word for word, tag in tags if str(tag.POS) == "VERB"]
    if len(verbs) != 1 or word_forms.lemma(verbs[0]) not in HANDLED or str(word_forms.best_tag(verbs[0]).tense) != "past" or any(
            str(tag.POS) not in ("VERB", "ADVB", "PRCL", "CONJ") for _, tag in tags):
        return ""
    things = [word for word in re.findall(r"[А-Яа-яЁё]+", before) if word_forms.is_noun(word) and not word_forms.is_person(word)
              and not word_forms.is_name(word) and word_forms.lemma(word) not in DAYS | MONTHS | MOMENTS]
    named = [word for word in things if "nomn" in word_forms.cases(word)] or [word for word in things if "accs" in word_forms.cases(word)]
    return word_forms.inflect(named[0].lower(), "accs") if named else ""


def _before_verb(words):
    """Есть ли до глагола предмет: «премии не будет» — уже не о том, кто был назван раньше."""
    for word in words:
        tag = word_forms.best_tag(word)
        if tag is not None and str(tag.POS) == "VERB":
            return False
        if tag is not None and str(tag.POS) in ("NOUN", "NPRO"):
            return True
    return False


def _only_where(words):
    """«В субботу», «в синей куртке», «от сестры»: предлог и то, к чему он относится, больше ничего."""
    kinds = [str(getattr(word_forms.best_tag(word), "POS", "")) for word in words]
    return kinds[0] == "PREP" and set(kinds) <= {"PREP", "ADJF", "NOUN", "NUMR"} and "NOUN" in kinds \
        and not any(a == b == "NOUN" and "gent" not in word_forms.cases(word) for a, b, word in zip(kinds, kinds[1:], words[1:]))


def _complete(text):
    """«Погода туманная», «влажность 80» — уже всё сказано, хотя глагола нет."""
    seen = False
    if re.search(r"[а-яё]\W+\d", text, re.IGNORECASE):
        return True
    for word in words_of(text):
        tag = word_forms.best_tag(word)
        if seen and tag is not None and str(tag.POS) in ("ADJF", "COMP") and "nomn" in word_forms.cases(word):
            return True
        seen = seen or tag is not None and str(tag.POS) == "NOUN"
    return False


def _oops(text, before):
    """«Ой, за 140» после «купил за 120»: без глагола и о том же — поправка."""
    match = re.match(r"\W{0,20}(?:ой|тьфу|то есть|стоп|погоди)\b\W*(.+)$", text, re.IGNORECASE)
    rest = match[1].strip(" .!") if match else ""
    return rest if rest and _said(rest)[1] is None and _fits(_slots(rest), before) else ""


def _lemmas(text):
    return {word_forms.lemma(word) for word in words_of(text)}


def in_full(text, now, said, is_question, is_rule, answer="", known=frozenset(), news=None):
    """(реплика целиком, номера записей, без которых её не понять).

    said — [(когда, прежняя реплика владельца, номер)] по порядку, now — когда сказана эта, known — имена, о которых он говорил.
    answer — что Сим ответил последним: «а кем он работает?» — о том, кого Сим только что назвал."""
    line, told, last, origin = [], [], None, ""
    for at, words, number in [*said, (now, text, "")]:
        words = word_forms.from_latin(words).strip()
        if news is not None and at != now:
            words = news(words) or words            # «насос сломался, что делать?» — «и течёт» продолжает новость
        goes_on = last is not None and at - last <= PAUSE
        line = line if goes_on else []
        last, full = at, words
        asks = is_question(words)
        if len(words) <= LONG and not is_rule(words) and not (asks and not HE.keys() & set(words_of(words.replace("ё", "е")))):
            quoted = re.findall(r"«([^»]{1,400})»", answer)[:1] if asks and at == now and goes_on else []
            lately = [t for when, t, *_ in told[-AT_HAND:] if at - when <= RETURN]
            people = [t for _, t, alive, *_ in told if alive][-AT_HAND:]
            full = whole(words, tuple([t for t, _ in line[-AT_HAND:]] + quoted), tuple(lately), tuple(people), known)
            if full != words and at == now:
                # Имя ищем там, где его сказал владелец: «Марина» — в «Марина заболела», а не в понятом из неё «Марине лучше».
                near = " ".join(where for *_, where, _ in told[-3 * AT_HAND:])
                origin = " ".join({next((where for *_, where, own in reversed(told) if word in own), near)
                                   for word in _lemmas(full) - _lemmas(words)})
            told.append((at, full, any(word_forms.is_name(word) or word_forms.is_person(word) for word in words_of(full)), number, _lemmas(words)))
            if not asks:
                line.append((full, number))
    return full, origin


def _instead(text, before):
    """«Не хлеб, а булку» — «булку», если про хлеб только что сказали."""
    match = re.match(r"\W{0,20}(?:ой\W{1,20})?не\s+([а-яёa-z0-9 ]{2,30}?),?\s+а\s+(.{2,40})$", text, re.IGNORECASE)
    if match and {word_forms.lemma(word) for word in words_of(match[1])} & {word_forms.lemma(word) for word in words_of(before)}:
        return match[2].strip(" .!")
    return ""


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
# «В каком городе?», «на какой улице?» ждут названия, «в какой папке?» — любого места.
NAMED_PLACE = frozenset("город село деревня поселок страна улица адрес район".split())
WHICH_PLACE = NAMED_PLACE | frozenset("""комната шкаф ящик папка коробка карман полка сумка банк больница школа кабинет этаж
    место магазин аптека сарай гараж""".split())
PERSONS = frozenset("""я меня мне мной ты тебя тебе тобой он его ему она ее ей мы нас нам нами вы вас вам
    они их им себя себе собой сам сама сами никто никого никому""".split())
NEAR_PLACE = frozenset("в во на у под над за около возле из с со от до к ко между при через напротив вокруг".split())
PLACES = frozenset("""дома домой здесь тут там наверху внизу слева справа снаружи внутри рядом везде нигде
    никуда туда сюда""".split())
OBLIQUE = ("gent", "datv", "accs", "ablt", "loct")
BECAUSE = frozenset("потому поскольку поэтому оттого чтобы чтоб ради".split())


def asked_which(question):
    """{слово: «время» или «место»} из вопроса «в какой день?», «в каком городе?»: это сам вопрос, а не предмет."""
    words = words_of(question)
    out = {}
    for i, (first, second) in enumerate(zip(words, words[1:])):
        if not first.startswith("как") or first == "как":
            continue
        base = word_forms.lemma(second)
        if base in WHICH_TIME:
            out[second] = "время"
        elif base in WHICH_PLACE and (base == "адрес" or i and words[i - 1] in NEAR_PLACE):
            out[second] = "место"
    return out


def asks_hour(words):
    """«Со скольки», «до скольки», «во сколько»: ждут часа, а не дня. «Сколько птиц во втором?» — о другом."""
    return "скольки" in words or ("во", "сколько") in zip(words, words[1:])


def wanted(question):
    """Чего ждёт вопрос: (вид, падежи).

    Виды: «число», «время», «место», «причина», «имя» — как зовут, «кто» — любой человек, иначе «предмет».
    """
    words = words_of(question)
    has = set(words)
    # «Какого числа», «до какого месяца», «в каком году».
    asks = set(asked_which(question).values())
    if asks_hour(words) and any(word_forms.lemma(word) in ("обойтись", "обходиться") for word in words):
        return "число", None            # «во сколько обошлась кроватка?» — о цене
    if has & {"часто", "когда"} or asks_hour(words) or "время" in asks:
        return "время", None
    if has & {"сколько", "почем", "почём"}:
        return "число", None
    if has & {"зовут", "звать", "назвали"}:
        return "имя", ("nomn",)
    if has & {"почему", "зачем", "отчего"}:
        return "причина", None
    if has & {"где", "куда", "откуда"} or "место" in asks:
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


NOT_THINGS = frozenset("раз минута час день неделя месяц год градус процент".split())


def _is_hour(words, i):
    before, after = words[i - 1] if i else "", words[i + 1] if i + 1 < len(words) else ""
    return before in ("в", "с", "со", "до", "к", "ко", "после", "около", "на") or word_forms.lemma(after) in (
        "час", "утро", "вечер", "ночь") or after.isdigit() and len(after) == 2


def _how_many_things(asked):
    """«Сколько птичников?» — счёт предметов, а «сколько стоит?», «сколько ждать?» — нет."""
    return any(first == "сколько" and word_forms.is_noun(second) and word_forms.lemma(second) not in NOT_THINGS
               for first, second in zip(asked, asked[1:]))


def _places(words, asked_about, which=lambda word: False):
    """Номера слов, которые называют место: «в сейфе», «к нам», «дома».

    Слова самого вопроса не в счёт: «ключ от дачи» — не место. А на «в какой папке?» (which) отвечает
    прилагательное: «в синей папке».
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
            if street is not None and which(near):
                break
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
        nouns = [word for word, what in asked_which(question).items() if what == "место"]
        places = _places(words, asked_about, lambda word: any(same(noun, word) for noun in nouns))
        if "где" in asked:              # «пароль от дневника» — не о том, где он
            places = [i for i in places if "от" not in words[max(0, i - 2):i]]
        if any(word_forms.lemma(noun) in NAMED_PLACE for noun in nouns):
            said = {word.lower() for word in re.findall(r"(?<=[а-яё,] )[А-ЯЁ][а-яё-]+", str(text))}
            return [i for i in places if (words[i] in said or word_forms.is_place_name(words[i]))
                    and not (word_forms.is_name(words[i]) or "у" in words[max(0, i - 2):i])]
        return places
    if kind == "причина":
        return [i for i, word in enumerate(words) if word in BECAUSE or (word, *words[i + 1:i + 2]) in (("из", "за"), ("так", "как"))]
    which = any(word.startswith("как") and word != "как" for word in asked)     # «какой», «какого»
    hour = kind == "время" and asks_hour(asked)
    out = []
    for i, word in enumerate(words):
        if pronouns and kind == "кто" and word in PERSONS:
            out.append(i)
            continue
        if asked_about(word):
            continue
        base, tag = word_forms.lemma(word), word_forms.best_tag(word)
        count = word.isdigit() or bool(word_forms.is_count(word))
        # «Сколько птичников?»: «обошёл птичник 3 раза» — это сколько раз, а не сколько птичников.
        if (kind == "число" and count and i + 1 < len(words) and word_forms.lemma(words[i + 1]) in NOT_THINGS
                and _how_many_things(asked) and not asked_about(words[i + 1])):
            continue
        if kind == "время" and word.isdigit() and not (int(word) <= 59 or 1900 <= int(word) <= 2100):
            continue                    # «тонна корма стоит 1555» — это не когда
        if hour and count and not _is_hour(words, i):
            continue                    # «с семи», «до 21», но не «7 мешков»
        if (kind == "число" and count
                or kind == "время" and (count or word in ("полдень", "полночь", "полудня", "полуночи")
                                        or not hour and (base in DAYS | MONTHS | MOMENTS or word in MOMENTS))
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
