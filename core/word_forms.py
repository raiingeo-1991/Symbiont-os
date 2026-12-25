"""Формы русских слов для поиска по памяти: «ребёнок» находит «дети», «пёс» находит «псом».

Необязательная помощь: нужен пакет pymorphy3 (pip install pymorphy3). Без него функция
возвращает пустой список, и поиск работает по основам слов, как раньше. Сеть не нужна.
Память и индекс не меняются: расширяется только запрос.

Идея брать словарные формы и все варианты разбора подсмотрена в библиотеке assoc
проекта Ava (Artemy Voikhansky, MIT): https://github.com/artemyvo/ProjectAva
"""

from __future__ import annotations

import heapq
import re
from functools import lru_cache

# Местоимения, союзы и предлоги не расширяем: они есть почти в каждой записи.
CONTENT_POS = frozenset({"NOUN", "ADJF", "ADJS", "COMP", "VERB", "INFN"})
MIN_PARSE_SCORE = 0.1
MAX_FORMS = 60
_RUSSIAN_WORD = re.compile(r"[а-яё]{3,}")


@lru_cache(maxsize=1)
def _analyzer():
    try:
        import pymorphy3
        return pymorphy3.MorphAnalyzer()
    except Exception:
        return None


def available() -> bool:
    return _analyzer() is not None


@lru_cache(maxsize=4096)
def forms_of(word: str) -> tuple[str, ...]:
    """Другие формы слова, с «ё» и с «е»; пусто, если словаря нет или слово служебное."""
    word = str(word or "").lower()
    if not _RUSSIAN_WORD.fullmatch(word):
        return ()
    analyzer = _analyzer()
    if analyzer is None:
        return ()
    forms: dict[str, None] = {}
    for parse in analyzer.parse(word):
        # Имя считаем, даже если словарю оно кажется редким: «Света» — это ещё и «Светы», «Светой».
        if parse.score < MIN_PARSE_SCORE and "Name" not in parse.tag or str(parse.tag.POS) not in CONTENT_POS:
            continue
        for form in parse.lexeme:
            if str(form.tag.POS) in CONTENT_POS:
                forms.setdefault(form.word)
                forms.setdefault(form.word.replace("ё", "е"))
    forms.pop(word, None)
    return tuple(forms)[:MAX_FORMS]


def same_word(first: str, second: str) -> bool:
    """Формы одного слова: «ребёнок» и «дети». Без словаря — всегда False."""
    second = str(second or "").lower().replace("ё", "е")
    return second in forms_of(str(first or "").lower())


@lru_cache(maxsize=8192)
def lemmas(word: str) -> frozenset:
    """Начальные формы известного словарю слова («ё» как «е»); пусто, если слово незнакомо."""
    analyzer = _analyzer()
    if analyzer is None or not _RUSSIAN_WORD.fullmatch(word) or not analyzer.word_is_known(word):
        return frozenset()
    # Имена считаем, даже если словарю они кажутся редкими: «у Кости» — это про Костю, а не про кость.
    return frozenset(parse.normal_form.replace("ё", "е") for parse in analyzer.parse(word)
                     if parse.score >= MIN_PARSE_SCORE or "Name" in parse.tag)


_ENDING = re.compile(r"(ться|ть|ти|ый|ий|ой|[аеиоуыэюяьй])$")


@lru_cache(maxsize=8192)
def _stem(word: str) -> tuple[str, str]:
    """(начальная форма без окончания, часть речи) самого вероятного разбора."""
    parse = _analyzer().parse(word)[0]
    return _ENDING.sub("", parse.normal_form.replace("ё", "е")), str(parse.tag.POS)


# Пары, где корень другой или чередуется так, что правилом не выразить.
_ACTION_PAIRS = tuple(frozenset(pair.split()) for pair in (
    "приходить прийти", "уходить уйти", "заходить зайти", "выходить выйти", "приезжать приехать",
    "уезжать уехать", "заезжать заехать", "приносить принести", "привозить привезти", "брать взять",
    "говорить сказать", "ложиться лечь", "садиться сесть", "засыпать заснуть", "просыпаться проснуться",
    "пропадать пропасть", "начинаться начаться", "находиться найтись", "падать упасть", "умирать умереть",
    "вставать встать", "ловить поймать", "класть положить", "расти вырасти", "пить выпить", "есть съесть",
    "есть поесть", "забывать забыть", "покупать купить", "возвращать вернуть", "решать решить", "вешать повесить",
    "сажать посадить", "готовить приготовить", "мыть помыть", "мыть вымыть", "печь испечь", "успевать успеть",
    "надевать надеть", "варить сварить", "шить сшить",
    "заменить поменять", "менять заменить", "вернуться прийти", "вернуться приходить", "возвращаться приходить"))
# Перед этими концами приставка должна быть та же: «отдавать» — «отдать», но не «продать».
_ACTION_TAILS = tuple(tuple(pair.split()) for pair in (
    "давать дать", "бирать брать", "нимать нять", "крывать крыть", "зывать звать", "сылать слать", "ходить йти",
    "езжать ехать", "носить нести", "возить везти", "водить вести", "ливать лить", "бивать бить", "мывать мыть",
    "ставать стать", "кладывать ложить", "писывать писать", "правлять править", "могать мочь", "чинать чать",
    "летать лететь", "бегать бежать"))
# С этими глаголами приставка меняет смысл: «приехал» и «уехал», «забить» и «бить».
_PREFIX_MATTERS = frozenset("""быть дать давать бить брать крыть нести вести везти идти ехать ходить лететь
    бежать плыть стать лить рвать жить думать ставить ложить класть носить водить возить играть
    читать весить""".split())
_SOFT_PREFIXES = ("за", "по", "с", "съ", "на", "вы")
_STEM_ENDS = ("ива", "ыва", "ева", "ва", "а", "я", "и", "е", "ну", "у", "о")
_SOUNDS = str.maketrans({"о": "а", "д": "ж", "з": "ж", "г": "ж", "т": "ч", "к": "ч", "ц": "ч", "с": "ш", "х": "ш"})


@lru_cache(maxsize=65536)
def same_action(first: str, second: str) -> bool:
    """Одно и то же дело, хотя вид глагола разный: «болеет» и «заболела», «заканчивается» и «закончился».

    Для likeness это разные слова, и поиску такая разница бывает важна. А правилу «если Соня болеет»
    всё равно, болеет она или заболела. Без словаря — нет.
    """
    verbs = [{parse.normal_form.replace("ё", "е") for parse in _parses(word) if str(parse.tag.POS) in ("VERB", "INFN")}
             for word in (first, second)]
    return any(_one_action(a, b) or _one_action(b, a) for a in verbs[0] for b in verbs[1])


def _parses(word):
    analyzer = _analyzer()
    return () if analyzer is None else _parsed(analyzer, str(word).lower())


@lru_cache(maxsize=32768)       # слов в жизни меньше, чем пар слов: разбирать каждое заново незачем
def _parsed(analyzer, word):
    return tuple(parse for parse in analyzer.parse(word) if parse.score >= MIN_PARSE_SCORE)


def may_be_verb(word: str) -> bool:
    """«Полью» — чаще «полить», хотя словарь ставит первым «полье»; «дети» — не действие."""
    return any(str(parse.tag.POS) == "VERB" and "impr" not in parse.tag for parse in _parses(word))


def is_done(word: str) -> bool:
    """Законченное действие: «построил», «сходил», но не «строил»."""
    found = [parse for parse in _parses(word) if parse.tag.tense == "past" or str(parse.tag.POS) == "PRTS"]
    done = [parse for parse in found if parse.tag.aspect == "perf"]
    if len({parse.tag.aspect for parse in found}) < 2:
        return bool(done)
    # Словарь допускает оба вида. Есть «построить» — значит, просто «строил» ещё не закончено.
    return bool(done) and not _analyzer().word_is_known("по" + done[0].normal_form)


def _one_action(plain, other):
    if plain == other or frozenset((plain, other)) in _ACTION_PAIRS:
        return True
    a, b = (re.sub(r"(ть|ти|чь)(ся|сь)?$", "", verb) for verb in (plain, other))
    if plain.removesuffix("ся") not in _PREFIX_MATTERS and len(a) >= 3 and any(
            b == prefix + a for prefix in _SOFT_PREFIXES):
        return True             # «болеть» — «заболеть», «звонить» — «позвонить»
    for lasting, once in _ACTION_TAILS:
        first, second = plain.removesuffix("ся").removesuffix("сь"), other.removesuffix("ся").removesuffix("сь")
        start = first.removesuffix(lasting)
        if start != first and len(start) > 0 and second == start + once:
            return True
    return bool(_stems(a) & _stems(b))


def _stems(body):
    """«Заканчива» и «закончи» → «ЗАКАНЧ»: без суффикса вида и чередований."""
    bodies = {body[:-len(end)] for end in _STEM_ENDS if body.endswith(end)}
    return {short.translate(_SOUNDS) for short in bodies if len(short) >= 4}


def _same_root(first: str, second: str) -> bool:
    """Однокоренные: «мечта» и «мечтает». Наречия не в счёт: «завтра» — не «завтрак»."""
    (short, pos_a), (long, pos_b) = _stem(first), _stem(second)
    if "ADVB" in (pos_a, pos_b):
        return False
    verbs = sum(pos in ("VERB", "INFN") for pos in (pos_a, pos_b))
    if verbs == 1:                                  # «заправка» — «заправился», «стрижка» — «стригся»
        done, thing = (short, long) if pos_a in ("VERB", "INFN") else (long, short)
        if len(thing) >= 5 and thing.endswith("к") and (done + " ").translate(_ROOT_SOUNDS).startswith(thing[:-1].translate(_ROOT_SOUNDS)):
            return True
    if len(short) > len(long):
        short, long = long, short
    # У пары «предмет — действие» хватает четырёх букв, двум предметам нужно пять:
    # иначе «карта» оказалась бы роднёй «картины», а «полка» — «полковника».
    return long.startswith(short) and len(short) >= (4 if verbs == 1 else 5)


_ROOT_SOUNDS = str.maketrans("гкх", "жчш")
RELATED = 0.8       # однокоренное слово — ещё не то же самое: «мечта» и «мечтает»


def likeness(first: str, second: str):
    """1 — одно слово, RELATED — однокоренные, 0 — разные, None — словарь не может решить.

    «деньги» и «день», «марка» и «Марек» похожи по буквам, но это разные слова: без
    такой проверки Сим уверенно отвечал не о том.
    """
    first = str(first or "").lower().replace("ё", "е")
    second = str(second or "").lower().replace("ё", "е")
    if first == second:
        return 1.0
    a, b = lemmas(first), lemmas(second)
    if a and b:
        return 1.0 if a & b else RELATED if _same_root(first, second) else 0.0
    if (a or b) and first[:5] != second[:5]:
        return 0.0      # одно слово словарю известно, другое нет, и начало у них разное
    return None


def compare(first: str, second: str):
    """True — одно слово или однокоренные, False — разные, None — словарь не может решить."""
    score = likeness(first, second)
    return None if score is None else score > 0


@lru_cache(maxsize=4096)
def verb_kind(word: str):
    """past — «сорвал», action — «открыть», «открой», "" — не то и не другое, None — словаря нет."""
    analyzer = _analyzer()
    if analyzer is None:
        return None
    tag = analyzer.parse(str(word).lower())[0].tag
    if "past" in tag and str(tag.POS) in ("VERB", "PRTS"):
        return "past"
    return "action" if str(tag.POS) == "INFN" or "impr" in tag else ""


COUNT_WORDS = frozenset({"сто", "тысяча", "миллион", "сотня", "десяток", "половина", "пара", "раз", "ноль"})


@lru_cache(maxsize=4096)
def is_count(word: str):
    """Слово называет количество: «пять», «сорок третий», «тысяч». None — словаря нет."""
    analyzer = _analyzer()
    if analyzer is None:
        return None
    parse = analyzer.parse(str(word).lower())[0]
    return str(parse.tag.POS) == "NUMR" or "Anum" in parse.tag or parse.normal_form in COUNT_WORDS


@lru_cache(maxsize=4096)
def weight(word: str) -> float:
    """Сколько слово значит в вопросе: предмет — 1, действие — половина, местоимение — 0.

    «Где лежит паспорт?»: запись, где просто что-то «лежит», — не ответ про паспорт.
    """
    analyzer = _analyzer()
    if analyzer is None or not _RUSSIAN_WORD.fullmatch(str(word or "").lower()):
        return 1.0
    tag = analyzer.parse(str(word).lower())[0].tag
    pos = str(tag.POS)
    if pos in ("NPRO", "PREP", "CONJ", "PRCL", "INTJ") or "Apro" in tag:
        return 0.0      # «я», «до», «и», «какого», «этот»
    return 0.5 if pos in ("VERB", "INFN", "ADVB", "PRED", "PRTF", "PRTS", "GRND") else 1.0


# ------------------------------------------------------------------ разбор для смысла и «кто есть кто»

# Служебное, что словарь считает обычными словами. Местоимения отсеивает weight().
GENERIC = frozenset({
    "быть", "мочь", "надо", "нужно", "можно", "нельзя", "один", "что", "кто", "где", "когда", "куда",
    "откуда", "почему", "отчего", "зачем", "сколько", "как", "это", "уже", "еще", "очень", "там", "тут",
})


@lru_cache(maxsize=8192)
def lemma(word: str) -> str:
    """Начальная форма («ё» как «е»); без словаря — само слово."""
    word = str(word or "").lower()
    analyzer = _analyzer()
    form = analyzer.parse(word)[0].normal_form if analyzer is not None else word
    return form.replace("ё", "е")


@lru_cache(maxsize=4096)
def content_terms(text: str) -> tuple:
    """((слово, начальная форма, вес), …) — без служебных слов."""
    terms = []
    for word in re.findall(r"[а-яёa-z]+", str(text or "").lower()):
        base, value = lemma(word), weight(word)
        if value > 0 and base not in GENERIC and len(word) > 1:
            terms.append((word, base, value))
    return tuple(terms)


@lru_cache(maxsize=8192)
def best_tag(word):
    analyzer = _analyzer()
    return analyzer.parse(str(word).lower())[0].tag if analyzer is not None else None


def is_noun(word: str) -> bool:
    tag = best_tag(word)
    return tag is not None and str(tag.POS) == "NOUN"


def is_person(word: str) -> bool:
    """Одушевлённое существительное: «жена», «кот», «мастер»."""
    tag = best_tag(word)
    return tag is not None and str(tag.POS) == "NOUN" and "anim" in tag


def can_be(word: str, case: str) -> bool:
    """Одушевлённое или незнакомое существительное, которое может стоять в этом падеже."""
    analyzer = _analyzer()
    return analyzer is not None and any(
        str(parse.tag.POS) == "NOUN" and str(parse.tag.case) == case
        and ("anim" in parse.tag or "Name" in parse.tag)
        for parse in analyzer.parse(str(word).lower()) if parse.score >= MIN_PARSE_SCORE)


def is_name(word: str) -> bool:
    return any("Name" in parse.tag for parse in _parses(str(word).lower()) if parse.score >= MIN_PARSE_SCORE)


def is_place_name(word: str) -> bool:
    """Название города, страны, улицы: «в Рыбинске», «на Лесной»; незнакомое словарю слово тоже может им быть."""
    analyzer, word = _analyzer(), str(word).lower()
    if analyzer is None:
        return True
    tag = best_tag(word)
    return any("Geox" in parse.tag for parse in _parses(word)) or not analyzer.word_is_known(word) or str(tag.POS) == "ADJF"


def may_be_name(word: str) -> bool:
    """Такое имя бывает, хотя чаще слово значит другое: «я Света», «я Слава», «я Роман»."""
    analyzer = _analyzer()
    return analyzer is not None and any("Name" in parse.tag and str(parse.tag.case) == "nomn"
                                        for parse in analyzer.parse(str(word).lower()))


@lru_cache(maxsize=8192)
def name_lemma(word: str) -> str:
    """Имя в начальной форме: «Свете» — это Света, хотя чаще такое слово значит «свет»."""
    analyzer = _analyzer()
    named = [] if analyzer is None else [parse for parse in analyzer.parse(str(word).lower()) if "Name" in parse.tag]
    return named[0].normal_form.replace("ё", "е") if named else lemma(word)


@lru_cache(maxsize=4096)
def name_itself(word: str) -> str:
    """Имя, названное в именительном падеже: «зовут Эля» — «эля», а не «эль», «зовут Ника» — «ника», а не «ник»."""
    analyzer = _analyzer()
    word = str(word).lower().replace("ё", "е")
    known = analyzer is not None and any("Name" in parse.tag and str(parse.tag.case) == "nomn" for parse in analyzer.parse(word))
    return word if known else lemma(word)


@lru_cache(maxsize=4096)
def cases(word: str) -> frozenset:
    """Падежи, в которых может стоять эта форма: «стол» — именительный и винительный."""
    analyzer = _analyzer()
    if analyzer is None:
        return frozenset()
    return frozenset(str(parse.tag.case) for parse in analyzer.parse(str(word).lower())
                     if parse.score >= MIN_PARSE_SCORE and parse.tag.case)


def inflect(word: str, case: str, gender: str = "") -> str:
    """Слово в нужном падеже: («Ольга», «gent») — «Ольги». Не умеем — как было. gender — какого оно рода, если известно."""
    # «Эля» — имя целиком, а не «чей? Эля»; «она» и «Нике» — Ника, а не ник.
    likely = lambda parse: (gender in ("masc", "femn", "neut") and str(parse.tag.gender) != gender, parse.normal_form != str(word).lower())
    for parse in sorted(_parses(str(word)), key=likely):
        if str(parse.tag.POS) in ("NOUN", "NPRO") and parse.tag.case:
            made = parse.inflect({case})
            if made is not None:
                return made.word.capitalize() if str(word)[:1].isupper() else made.word
    return str(word)


def agreement(word: str) -> frozenset:
    """{(род или «мн», одушевлённое ли)} — с чем это слово может согласоваться. «Ника» — имя, а не «чего? ника»."""
    nouns = [parse for parse in _parses(str(word)) if str(parse.tag.POS) == "NOUN"]
    return frozenset(("мн" if str(parse.tag.number) == "plur" else str(parse.tag.gender), "anim" in parse.tag or "Name" in parse.tag)
                     for parse in [parse for parse in nouns if "Name" in parse.tag] or nouns)


def agrees(adjective: str, noun: str) -> bool:
    """«Первая машина» — да, «машина не завелась с первого раза» — нет: род, число и падеж должны сойтись."""
    def forms(word, kinds):
        return {(str(parse.tag.case), str(parse.tag.number), str(parse.tag.gender) if str(parse.tag.number) == "sing" else "")
                for parse in _parses(str(word)) if str(parse.tag.POS) in kinds and parse.tag.case}
    one, other = forms(adjective, ("ADJF", "PRTF", "NUMR")), forms(noun, ("NOUN",))
    return not one or not other or bool(one & other)


def same_case(first: str, second: str) -> bool:
    """Слова могут стоять в одном падеже: «жена Ольга» — да, «мама Соне» — нет."""
    return bool(cases(first) & cases(second))


def same_form(first: str, second: str) -> bool:
    """Одна форма: «Ольга» и «жена», «Ольге» и «жене». «Ольги» и «жена» — уже о разном: «подруга Ольги».

    О вещах число не важно: «топливо кончилось» — то же, что «дрова кончились»."""
    one, other = ({(str(parse.tag.case), str(parse.tag.number)) for parse in _parses(str(word).lower())
                   if parse.score >= MIN_PARSE_SCORE and parse.tag.case} for word in (first, second))
    if is_person(first) or is_name(first):
        return bool(one & other)
    return bool({case for case, _ in one} & {case for case, _ in other})


def names_it(role: str, name: str) -> bool:
    """«Жена Ольга», «жене Ольге» — так её зовут. «Жена Степана», «друг Эли» — чья жена и чей друг."""
    analyzer = _analyzer()
    if analyzer is None:
        return False
    best = {}
    for parse in analyzer.parse(str(name).lower()):
        if "Name" in parse.tag and str(parse.tag.number) == "sing":
            best[str(parse.tag.case)] = max(best.get(str(parse.tag.case), 0.0), parse.score)
    in_case = {str(parse.tag.case) for parse in analyzer.parse(str(role).lower())
               if parse.score >= MIN_PARSE_SCORE and str(parse.tag.number) == "sing"}
    return any(score > best.get("gent", 0.0) for case, score in best.items() if case in in_case)


# ------------------------------------------------------------------ русский латиницей: «nasos opyat gudit»

# Первой стоит обычная буква, за ней те, что пишут так же: «kazetsya» — «кажется», «ekran» — «экран».
_LATIN = {sounds: letters.split() for sounds, letters in (pair.split(":") for pair in (
    "shch:щ|sch:щ сч|tsya:тся ться|sh:ш щ|ch:ч|zh:ж|kh:х|ts:ц тс|yo:е йо|yu:ю|ju:жу ю|ya:я|ja:жа я|ye:е ье|je:же е|jo:жо е|a:а|b:б|c:ц к|d:д|"
    "e:е э|f:ф|g:г|h:х|i:и ы й|j:ж й|k:к|l:л|m:м|n:н|o:о|p:п|q:к|r:р|s:с|t:т|u:у|v:в|w:в|x:х кс|y:ы й|z:з ж|':ь ъ|`:ь ъ").split("|"))}
_LATIN_ENDS = {"iy": ("ый", "ий"), "im": ("ым", "им"), "ix": ("ых", "их"), "ih": ("ых", "их"), "imi": ("ыми", "ими")}
_VOWELS, _CONSONANTS = "аеиоуыэюя", "бвгджзклмнпрстфхцчшщ"
# Кого предпочесть, если по буквам выходит и другое слово: «den» — «день», а не «ден».
_LIKELY = frozenset("""это этом этого этим этот эта эту эти этих этой мы ты вы бы был была было были быть бывает бывал бывать быстро
    опять день весь очень часть пять шесть семь пусть хоть ведь суть жаль роль целью чаще пища путь огонь кровь боль грудь гость тень вещь
    вещи ложь кость цепь мазь тетрадь ливень уголь коньки сеть сын мать теща тещи теще тещу тещей сим летний ученый пуш
    рынок рынка рынке рынку рынком воды цены смены зимы силы пары вопросы годы жены фермы тесты цветы следы горы трубы разы заводы газы
    грозы сады погоды весы целы мышцы мышь мыло пыль пыли дым дыма дыры дырка сыр сыра сыром лыжи опыт выводы запасы полеты
    жить дать брать снять занять забыть забыл забыла забыли мыть мыл мыла мыли пить бить лить выпил выдал выдали выдает выдать
    пытаюсь пытаться пытался пыталась пытались пытается простыл простыла простыли съел съела съели объели въезд въезде
    возьму возьмем возьмет возьмут возьмешь возьмемся семья семьи семье семью семьей платье белье пьет бьет жилье третье третьей статьи зеленью матерью прибыл""".split())


# «Esli …, to proverit» — «проверить»: после этих слов говорят, что сделать.
_TO_DO = re.compile(r"\b(то|надо|нужно|можно|нельзя|пора|хочу|хотел\w*|могу|можешь|буду|будем|должен|должна|чтобы)\s+([а-я]+[иеаяыу]т|(?:с|съ)?ест)\b", re.IGNORECASE)


# «Кот не ест», но «у меня есть», «то есть», «есть хлеб?».
_THERE_IS = re.compile(r"(^\W*ест|\b(?:у\s+[а-я]+|то|там|тут|здесь|уже)\s+ест)\b", re.IGNORECASE)
_FOREIGN = re.compile(r"\b(?:hi|yes|exit|the|is|are|was|not|file|error|and|of|in|for|with|you|how|hello|this|that|from|have|can|run|get|set|test|found|command|memory"
                      r"|open|close|start|stop|new|my|your|what|where|when|who|why|please|\w*(?:dz|rz|cz|sz)\w*)\b|://", re.IGNORECASE)


def _readings(word: str) -> list:
    """[(сколько отступлений, слово)]: сначала по обычным буквам, дальше — с одним и двумя отступлениями."""
    line, out = [(0, 0, "")], []
    while line and len(out) < 300:
        far, at, done = heapq.heappop(line)
        at = -at
        if at == len(word):
            out.append((far, done))
            continue
        if done[-1:] in _CONSONANTS and done and word[at:] in _LATIN_ENDS:      # «stariy» — «старый», «siniy» — «синий»
            for more, letters in enumerate(_LATIN_ENDS[word[at:]]):
                heapq.heappush(line, (far + more, -len(word), done + letters))
        sounds = next((word[at:at + size] for size in (4, 3, 2, 1) if word[at:at + size] in _LATIN), word[at])
        size, letters = len(sounds), _LATIN.get(sounds, [sounds])
        if sounds == "y" and done[-1:] in _VOWELS and done:                      # «chay» — «чай», «zabyt» — «забыт»
            letters = letters[::-1]
        for more, letter in enumerate(letters):
            # Мягкий и твёрдый знаки пишут редко: «opyat», «obyavil».
            signs = ("", "ь", "ъ") if word[at + size:at + size + 1] in ("e", "y", "j") else ("", "ь")
            for sign in signs if letter[-1] in _CONSONANTS else ("",):
                if far + bool(more) + bool(sign) <= 2:
                    heapq.heappush(line, (far + bool(more) + bool(sign), -at - size, done + letter + sign))
    return out


@lru_cache(maxsize=8192)
def _word_from_latin(word: str, name: bool = False) -> tuple:
    """(русское слово, есть ли оно в словаре). Берём то, что есть в словаре, и поближе к написанному. name — с большой буквы."""
    readings, analyzer = _readings(word), _analyzer()
    known = [(far, form) for far, form in readings if analyzer is not None and analyzer.word_is_known(form)]
    nearest = max(1, known[0][0]) if known else 2
    found = ([form for far, form in known if name and far <= nearest and is_name(form)]
             or [form for far, form in readings if far <= nearest and form in _LIKELY] or [form for _, form in known])
    english = not found and re.search(r"[wq]|ck|ph|th|oo|ou|ee", word)          # «cloud», «iphone»
    return word if english else (found or [readings[0][1]])[0], bool(found)


def from_latin(text: str) -> str:
    """Русские слова, записанные латиницей, — русскими буквами; другой текст возвращается как есть."""
    text = str(text or "")
    if len(text) > 2000 or not re.search(r"[a-z]", text, re.IGNORECASE) or re.search(r"[^\W\d_a-zA-Z]", text):
        return text                 # есть и другие буквы; длинное латиницей — журнал или программа, а не разговор
    words = re.findall(r"[a-z'`]+", text.lower())
    known = [word for word in words if _word_from_latin(word)[1]]
    # «Stiralka techet»: хватит и половины слов. «Error: file not found», «dobry dzien» — не по-русски.
    if available() and sum(map(len, known)) <= 0.5 * sum(map(len, words)) and (
            2 * len(known) < len(words) != 1 or _FOREIGN.search(text)):
        return text

    def russian(match):
        word = _word_from_latin(match[0].lower(), match.start() > 0 and match[0][0].isupper())[0]
        return word.capitalize() if match[0][0].isupper() else word
    heard = re.sub(r"[a-z'`]+", russian, text, flags=re.IGNORECASE)
    heard = _TO_DO.sub(lambda match: match[0] + ("ь" if lemmas(match[2].lower() + "ь") and str(best_tag(match[2] + "ь").POS) == "INFN" else ""),
                       _THERE_IS.sub(r"\1ь", heard))
    # «Весь день», но «вес коробки».
    return re.sub(r"\b(вес)ь\s+([а-я]+)", lambda match: match[0] if not is_noun(match[2]) or ("masc" in {kind for kind, _ in agreement(match[2])}
                  and {"nomn", "accs"} & cases(match[2])) else f"{match[1]} {match[2]}", heard, flags=re.IGNORECASE)
