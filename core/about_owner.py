"""Что владелец говорит о себе: имя, возраст, где живёт, кем работает, кто у него есть.

Знакомятся не анкетой, а между делом: «привет, я Марина», «мне 41», «живу в Гданьске, работаю дома».
Здесь узнаётся, о чём такая фраза, и о чём спрашивают: «сколько мне лет?», «кем я работаю?», «что ты
обо мне знаешь?». Сами фразы лежат на полке «о себе» (core/shelves.py): новая о том же сменяет прежнюю.

Чужое сюда не попадает: «напарник живёт в Клину», «у Вадима жена Лариса».
"""
from __future__ import annotations

import re

from core import talk, word_forms
from core.asking import one_slip


def _words(text):
    return frozenset(text.split())


NAME, ADDRESS, WHO, AGE, BIRTHDAY, HOME, ORIGIN, WITH_WHOM, WORK, WORKED, STUDY, FAMILY, HEALTH, HABIT, HAS = ORDER = (
    "имя", "обращение", "кто", "возраст", "день рождения", "дом", "родом", "с кем", "работа", "прежняя работа",
    "учёба", "семья", "здоровье", "занятие", "есть")     # в этом порядке Сим и рассказывает, что запомнил

# Это модель видит всегда. Родные, здоровье и прочее — только когда о них спросили.
BASICS = (NAME, ADDRESS, WHO, AGE, HOME, WORK)

# Записи без этих корней разбирать незачем: так вся память читается быстро.
HINT = re.compile(r"\b(?:я|мне|меня|мы|нас|нам|сам|сама|родом|просто|имя|лет|года?|ем|едим|пь[юеё]м?|по[юеё]м?|шь[юеё]м?|др|(?:"
                  r"мо[яеёий]|наш|жив|прожив|обита|снима|аренд|работа|служ|подрабат|тру[дж]|уч[уи]|боле|страда|кур[юи]|занима|"
                  r"увлека|игра|изуча|бега|рису|танцу|вяж|коллекц|собира|пиш|программ|плава|кача|держ|езж|езди|хож|ходи|вож|"
                  r"води|трениру|медит|мол[юи]|ката|путешеств|рыбач|охо[чт]|фотограф|выращив|разво[жд]|препода|такс|торгу|"
                  r"фермер|сторож|стри[гж]|перее|перебра|приех|посел|осел|обоснов|род|рожд|вырос|исполн|стукну|мину|назва|устрои|"
                  r"увол|отработ|проработ|женат|замуж|холост|развед|профес|специальн|удал|фриланс|днюх|"
                  r"жен|муж|супруг|сын|доч|дет|брат|сестр|мам|мат|пап|отц|отец|бабуш|дед|внук|внуч|племян|девуш|парн|парен|"
                  r"невест|жених|т[её]щ|свекр|тест|кот|кош|соба|п[её]с|щен|попуг|хомяк|черепа|крол|рыб|лошад|коров|коз)\w*)\b"
                  # «По вторникам», «каждое утро» — примета любого занятия.
                  r"|\bпо\s+\w+(?:ам|ям)\b|\bкажд|\bвсегда\b|\bобычно\b|\bчасто\b|\bиногда\b|\bдавно\b|\bс\s+детства\b", re.IGNORECASE)

KIN = _words("""жена муж сын дочь дочка брат сестра мама мать папа отец ребенок бабушка дедушка дед внук внучка племянник
    племянница девушка парень невеста жених теща свекровь тесть супруг супруга""")
PETS = _words("кот кошка собака пес щенок котенок попугай хомяк черепаха кролик рыбка лошадь корова коза")
# «Мать» и «мама» — один человек, «пёс» и «собака» — один зверь.
SAME_KIN = {"мать": "мама", "отец": "папа", "дочка": "дочь", "супруга": "жена", "супруг": "муж", "дед": "дедушка",
            "пес": "собака", "кошка": "кот", "котенок": "кот", "щенок": "собака"}
CHILDREN = _words("ребенок сын дочь")

LIVE = _words("жить проживать обитать")
RENT = _words("снимать арендовать")
DWELLING = _words("квартира комната дом жилье угол студия однушка двушка")
MOVED = _words("переехать перебраться приехать")
SETTLED = _words("поселиться осесть обосноваться")
TOWN = _words("""город село деревня поселок район пригород центр станица хутор столица область край север юг
    восток запад""")
JOB = _words("работать служить подрабатывать трудиться")
DID_JOB = _words("работать проработать трудиться служить отработать")
HIRED, FIRED = _words("устроиться"), _words("уволиться")
TRADE = _words("профессия специальность образование должность")
# Само действие — уже занятие, за которое платят.
EARNS = _words("таксовать преподавать торговать фермерствовать сторожить стричь программировать")
BORN, RAISED, NAMED = _words("родиться"), _words("родиться вырасти"), _words("звать")
CALL, CALLED = _words("называть звать"), _words("назвать")
TURNED = _words("исполниться стукнуть минуть")
SOON = _words("скоро завтра почти будет было через когда около тогда был была осталось")
PASTIME = _words("""заниматься увлекаться играть учить изучать бегать рисовать петь танцевать вязать шить коллекционировать
    собирать писать программировать плавать качаться держать ездить ходить водить тренировать тренироваться медитировать
    молиться кататься путешествовать рыбачить охотиться фотографировать выращивать разводить преподавать таксовать
    торговать""")
ALONE = _words("бегать рисовать петь танцевать вязать шить плавать качаться рыбачить охотиться путешествовать таксовать")
INTAKE = _words("есть пить курить")
_VERBISH = re.compile(r"(?:л[аио]?|[её]т|[иу]т|[яа]т|ть)(?:ся|сь)?$")
NOW_ONLY = _words("сейчас щас сегодня завтра пока вчера скоро опять снова еще")
OFTEN = re.compile(r"\bпо\s+\w+(?:ам|ям)\b|\bкажд\w+|\bвсегда\b|\bобычно\b|\bчасто\b|\bиногда\b|\bраз\w*\s+в\b|\bс\s+детства\b|\bдавно\b")
REMOTE = re.compile(r"\bна\s+(?:удал[её]нке|фрилансе|заказ)\b|\bудал[её]нно\b")
CHRONIC = _words("""аллергия непереносимость астма диабет гипертония эпилепсия псориаз порок инвалидность мигрень
    диабетик астматик гипертоник аллергик""")
MARITAL = _words("женат женатый замужем холост холостой разведен разведена разведенный холостяк")
# «Я дурак» — не занятие, «я человек простой» — не ответ на «кто я?».
NOT_WHO = _words("""человек дурак дура молодец умница идиот болван лентяй трус герой балбес неудачник счастливчик друг
    хозяин владелец гость один""")
NOT_JOB = _words("""левша правша вегетарианец веган сова жаворонок оптимист пессимист пенсионер пенсионерка женщина мужчина
    студент студентка школьник школьница диабетик астматик гипертоник аллергик""")
# Названный так — кто-то другой: «сосед бывший лётчик».
RELATION = _words("""сосед соседка коллега друг подруга приятель приятельница начальник начальница шеф директор босс напарник
    напарница бригадир тимлид завуч клиент клиентка знакомый знакомая одноклассник одноклассница однокурсник кум кума
    хозяин хозяйка гость мужик парень девушка""")
LEARNER = _words("студент студентка школьник школьница аспирант аспирантка курсант ученик ученица")
VAGUE = _words("""идея вопрос время план минута предложение шанс возможность дело просьба сомнение мысль новость проблема
    секрет желание мечта цель повод причина право чувство ощущение час день сила""")
THINGS = _words("""машина мотоцикл велосипед самокат лодка дача квартира гараж огород участок ферма бизнес магазин канал сайт
    проект телефон ноутбук компьютер""")
MINE = _words("я мой моя мое мои мою моего моей моему моем меня мне нас нам наш наша наше наши")
THEIRS = _words("он она они ты вы его ее их ему ей им тебя тебе вас вам твой твоя твое твои ваш ваша ваше ваши")
BY_THE_WAY = _words("я это просто же а и кстати вообще вообще-то то по паспорту привет здравствуй здравствуйте знакомы будем")

ONE_AT_A_TIME = frozenset({NAME, ADDRESS, AGE, HOME, ORIGIN, STUDY, BIRTHDAY, WITH_WHOM})
# Братьев и котов может быть несколько, а жена и мама — одна.
SINGLE_KIN = _words("жена муж мама папа теща свекровь тесть невеста жених девушка парень")


def replaces(kind, detail, older):
    """Новая фраза о том же вместо прежней. Имя и город одни, а родных, вещей и занятий много."""
    if kind in ONE_AT_A_TIME:
        return True
    if kind == WORK:            # «работаю сварщиком» и «работаю на стройке» дополняют друг друга
        return set(older.split()) <= set(detail.split())
    if kind == FAMILY and " имя " in detail and " имя " in older:
        return detail.split()[0] == older.split()[0] in SINGLE_KIN
    return detail == older


def repeats(kind, detail, older):
    """«Жене Свете подарил серьги» после «жену зовут Света»: имя уже известно, первая фраза яснее."""
    return kind == FAMILY and " имя " in detail and detail == older


def read(phrase, text, close=False):
    """[(вид, подробность)] — что фраза говорит о владельце. phrase — change.Phrase(text).

    close — перед этим он уже говорил о себе: тогда понятны и обрывки «двое детей», «инженер на заводе».
    """
    out = []
    for part in sorted(set(phrase.part)):
        places = [i for i, number in enumerate(phrase.part) if number == part]
        if out and out[-1][0] == FAMILY and _goes_on(phrase, places, out):
            continue
        for item in _read_part(phrase, places, text, close or bool(out)):
            if item not in out:
                out.append(item)
    if _birthday(phrase):
        out.append((BIRTHDAY, ""))
    return out


def _goes_on(phrase, places, out):
    """«Ещё есть собака, её зовут Джек», «две дочки, Вера и Надя», «девушка Мане, она врач»."""
    words = [phrase.words[i] for i in places]
    who = out[-1][1].split()[0]
    names = [word for word in words if _like_a_name(word)]
    if names and ({"зовут", "звать"} & set(words) or set(words) <= {*names, "и", "а", "это"}):
        out.extend((FAMILY, f"{who} имя {word_forms.name_lemma(name)}") for name in names)
        return True
    if words[0] in ("он", "она") and _trade(phrase, places, "nomn"):
        out.append((FAMILY, f"{who} работа"))
        return True
    return False


def ended(phrase):
    """Вид, который эта фраза закончила: «уволился с завода» — работы больше нет."""
    return [WORK] if any(phrase.verb_in(i, FIRED) and _did(phrase, i) for i in range(len(phrase.words))) else []


def _read_part(phrase, places, text, close):
    has = {phrase.words[i] for i in places}
    foreign = bool(THEIRS & has and not MINE & has or _at_others(phrase, places))
    verbs = [i for i in places if phrase.pos[i] in ("VERB", "INFN", "PRED", "GRND")]
    out = _kin_named(phrase, places, text)
    if foreign:
        return []
    name = _name_in(phrase, places, text)
    if name:
        out.append(name)
    if _age_in(phrase, places, verbs, close):
        out.append((AGE, ""))
    for i in verbs:
        if "1per" in str(phrase.tags[i]):
            out.extend(_does(phrase, places, i, has))
        elif _did(phrase, i):
            out.extend(_happened(phrase, places, i))
    if not verbs or all(phrase.words[i] == "есть" or phrase.verb_in(i, NAMED) for i in verbs):
        out.extend(item for item in _state(phrase, places, has, close) if item not in out)
    return out


# ------------------------------------------------------------------ о ком речь

def _at_others(phrase, places):
    """«У Вадима жена Лариса», «у соседа корова»."""
    return any(phrase.words[i] == "у" and i + 1 in places and phrase.words[i + 1] not in ("меня", "нас") for i in places)


def _did(phrase, i):
    """Прошедшее время, и никто другой не назван: «переехал», но не «брат переехал»."""
    if "past" not in str(phrase.tags[i]) or phrase.pos[i] != "VERB" or phrase.denied(i):
        return False
    here = [j for j in range(len(phrase.words)) if phrase.part[j] == phrase.part[i] and j != i]
    if {"я", "мы"} & {phrase.words[j] for j in here}:
        return True
    # «Свояк ушёл из аптеки, устроился в депо»: кто устроился, сказано раньше. А незнакомое слово перед
    # действием может оказаться именем с опечаткой.
    return not any(phrase.words[j] in ("он", "она", "они", "ты", "вы")
                   or j in phrase.unknown and j < i and len(phrase.words[j]) > 3
                   or phrase.pos[j] == "NOUN" and not phrase.preposition(j) and phrase.can_be(j, "nomn")
                   and (word_forms.is_person(phrase.words[j]) or word_forms.is_name(phrase.words[j]))
                   for j in (*here, *range(i)))


def _kin(lemmas):
    """«Жена», «мама», «собака» — кто это владельцу; пусто, если речь не о родных."""
    found = sorted(lemmas & (KIN | PETS) | ({"ребенок"} if "дети" in lemmas else set()))
    return SAME_KIN.get(found[0], found[0]) if found else ""


def _kin_at(phrase, i):
    # «Супругу Светой зовут»: словарь ставит «супруга» и «супругу» под одно слово, различает их род.
    who = _kin(phrase.lemmas[i] | {word_forms.lemma(phrase.words[i])})
    return "жена" if who == "муж" and "супруг" in phrase.lemmas[i] and "femn" in str(phrase.tags[i]) else who


def _belongs_to(phrase, i, near):
    """Второе слово — чей: «жена Вадима», но не «жене Свете» и не «муж Олег»."""
    tag, whose = phrase.tags[i], phrase.tags[near]
    return phrase.pos[near] == "NOUN" and "gent" in word_forms.cases(phrase.words[near]) and str(whose.case) != "nomn" and (
        str(tag.case) not in ("gent", "accs") or tag.gender != whose.gender)


def _like_a_name(word):
    """Имя из словаря или слово, которого в нём нет: «Марго». Только там, где ждут именно имя."""
    return len(word) >= 3 and word.isalpha() and (word_forms.is_name(word) or not word_forms.lemmas(word))


def _named(phrase, places, i, after, text):
    """Как зовут того, кто назван словом i, или пусто."""
    words = [phrase.words[j] for j in places]
    called = any(word in ("зовут", "звать", "кличка") or one_slip(word, "зовут") for word in words) or any(
        phrase.verb_in(j, CALLED) for j in places)
    near = phrase.words[after] if after in places else ""
    # С заглавной среди фразы пишут имена: «кот Персик».
    if near and (word_forms.is_name(near) and word_forms.lemmas(near) or len(near) > 2 and re.search(
            rf"(?i:\b{re.escape(phrase.words[after - 1])}\s+){near[:1].upper()}{re.escape(near[1:])}\b", text)):
        return near
    if called:
        others = [phrase.words[j] for j in places if j != i and not one_slip(phrase.words[j], "зовут")]
        return next((word for word in others if word_forms.is_name(word)), "") or next(
            (word for word in reversed(others) if _like_a_name(word)), "")
    # «У меня кот барсик», «жена гузель»: таких в словаре нет. Но «кот опяьт мяукал» и «мама звонида» — опечатки.
    if near and (_kin_at(phrase, i) in PETS or word_forms.is_name(near)) and _like_a_name(near) and len(places) <= 4 and not any(
            phrase.pos[j] == "VERB" for j in places) and not _VERBISH.search(near):
        return near
    return ""


def _kin_named(phrase, places, text):
    """«Муж Олег», «жену зовут Алина», «кошку Муськой назвала»: родные без уточнения — свои."""
    out = []
    has = {phrase.words[i] for i in places}
    if _at_others(phrase, places) or THEIRS & has and not MINE & has:
        return out
    for i in places:
        who = _kin_at(phrase, i)
        if not who:
            continue
        near = i + 1 if i + 1 in places else None
        # «Жена Вадима», «сестра жены Лена» — чужие родные.
        if near and _belongs_to(phrase, i, near) or i - 1 in places and _kin_at(phrase, i - 1) and _belongs_to(phrase, i - 1, i):
            continue
        after = near
        while after in places and phrase.words[after] in ("у", "меня", "нас", "мой", "моя", "наш", "наша"):
            after += 1              # «кот у меня Мурзик»
        named = _named(phrase, places, i, after, text)
        if named:
            out.append((FAMILY, f"{who} имя {word_forms.name_lemma(named)}"))
        verbs = [j for j in places if phrase.pos[j] == "VERB"]
        if "nomn" in word_forms.cases(phrase.words[i]) and (
                _trade(phrase, places, "nomn") and not verbs or any(phrase.verb_in(j, EARNS) for j in verbs)):
            out.append((FAMILY, f"{who} работа"))
    return out


# ------------------------------------------------------------------ как зовут и сколько лет

def _name_in(phrase, places, text):
    """(вид, как зовут) или None: «меня Рустам зовут», «моё имя Марина», «я Оля», «можно просто Марго»."""
    words = [phrase.words[i] for i in places]
    verb = next((i for i in places if phrase.verb_in(i, CALL)), None)
    # «Меня зовут на день рождения», «меня зовут гулять» — это приглашение.
    if verb is not None and "меня" in words and not phrase.denied(verb) and not any(
            phrase.pos[i] == "INFN" and i != verb or phrase.pos[i] == "PREP" for i in places):
        asked = "impr" in str(phrase.tags[verb]) or phrase.words[verb] in ("называй", "называйте", "зови", "зовите")
        if not asked and phrase.words[verb] not in ("зовут", "звать"):
            return None
        near = _names(phrase, [i for i in places if i != verb], text)
        return (ADDRESS if asked else NAME, near) if near else None
    if any(phrase.pos[i] in ("VERB", "INFN") for i in places):
        # «Я Марат работаю электриком» — без запятой. «Я роман читаю» — не имя: на «я» смотрим строже.
        i = places[0] + 1
        named = words[0] == "я" and i + 1 in places and word_forms.is_name(phrase.words[i]) and phrase.can_be(
            i, "nomn") and "1per" in str(phrase.tags[i + 1])
        return (NAME, _spelled([i], phrase, text)) if named else None
    if "имя" in words and {"мое", "моё"} & set(words):
        near = _names(phrase, places, text)
        return (NAME, near) if near else None
    if words[0] == "можно" or words[0] == "просто":
        near = [i for i in places if _like_a_name(phrase.words[i]) and phrase.words[i] not in ("можно", "просто")]
        rest = set(words) - {phrase.words[i] for i in near} - {"можно", "просто", "и", "меня"}
        return (ADDRESS, _spelled(near, phrase, text)) if near and not rest else None
    if "я" in words:
        # «Я Олег из Самары, а ты?»: дальше уже не имя.
        stop = next((i for i in places if phrase.words[i] in ("из", "с", "со") or phrase.words[i] == "а" and i > places[0]), None)
        places = [i for i in places if stop is None or i < stop]
        near = [i for i in places if word_forms.is_name(phrase.words[i]) and phrase.can_be(i, "nomn")
                or phrase.words[i - 1:i] == ["я"] and word_forms.may_be_name(phrase.words[i])]
        if near and all(i in near or phrase.words[i] in BY_THE_WAY for i in places):
            return NAME, _spelled(near, phrase, text)
    return None


def _names(phrase, places, text):
    good = [i for i in places if phrase.words[i] not in _words(
        "меня все просто обычно лучше имя мое моё можно друзья дома будем знакомы кстати вообще")]
    sure = [i for i in good if word_forms.is_name(phrase.words[i]) or word_forms.may_be_name(phrase.words[i])
            or not word_forms.lemmas(phrase.words[i])
            and phrase.words[i].isalpha() and len(phrase.words[i]) > 2]
    if not sure:
        sure = [i for i in good if phrase.pos[i] == "NOUN" and (
            word_forms.is_person(phrase.words[i]) or re.search(rf"\s{phrase.words[i][:1].upper()}{re.escape(phrase.words[i][1:])}\b", text))]
    return _spelled(sure, phrase, text) if sure else ""


def _spelled(places, phrase, text):
    """Имя так, как его зовут: «Аней» → «Аня»; «тимур» → «Тимур»."""
    out = []
    for i in places[:2]:
        word = phrase.words[i]
        # «Аней» — это Аня, а «Света» — уже имя, хотя словарь чаще видит в нём «свет».
        if word_forms.lemmas(word) and str(phrase.tags[i].case) not in ("nomn", "None") and (
                word_forms.is_name(word) or not word_forms.may_be_name(word)):
            word = word_forms.lemma(word)
        else:
            exact = re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE)
            word = exact[0] if exact else word
        out.append(word[:1].upper() + word[1:])
    return " ".join(out)


def _age_in(phrase, places, verbs, close):
    """«Мне 41», «сорок четыре стукнуло в ноябре», но не «мне 5 лет не звонили» и не «мне было 20»."""
    words = [phrase.words[i] for i in places]
    turned = any(phrase.verb_in(i, TURNED) for i in verbs)
    if not ({"мне", "возраст"} & set(words) or turned or close and {"лет", "год", "года"} & set(words) and len(words) <= 4):
        return False
    if SOON & set(words) or any(not phrase.verb_in(i, TURNED) for i in verbs):
        return False
    numbers = [i for i in places if phrase.is_count(i)]
    if not numbers or any(phrase.pos[i] == "NOUN" and i not in numbers and word_forms.lemma(phrase.words[i]) not in
                          {"год", "возраст"} | talk.MONTHS for i in places):
        return False
    digits = [int(phrase.words[i]) for i in numbers if phrase.words[i].isdigit()]
    return not digits or 3 <= digits[0] <= 120


# ------------------------------------------------------------------ что делает и что с ним было

def _where(phrase, places, *prepositions):
    near = talk._places([phrase.words[i] for i in places], lambda word: False)
    return [places[k] for k in near if not prepositions or phrase.preposition(places[k]) in prepositions]


def _is_town(phrase, i):
    return "Geox" in str(phrase.tags[i]) or bool(phrase.lemmas[i] & TOWN) or not word_forms.lemmas(phrase.words[i])


def _trade(phrase, places, case):
    return [i for i in places if phrase.pos[i] == "NOUN" and word_forms.is_person(phrase.words[i])
            and phrase.can_be(i, case) and not phrase.preposition(i) and not word_forms.is_name(phrase.words[i])
            and not phrase.lemmas[i] & (KIN | PETS)]


def _job(phrase, places):
    """«кем», «где» или то и другое: «работаю сварщиком на стройке»."""
    known = ["кем"] if _trade(phrase, places, "ablt") else []
    return " ".join(known + (["где"] if _where(phrase, places, "в", "на", "у", "из") else []))


def _objects(phrase, places):
    return sorted({word_forms.lemma(phrase.words[i]) for i in places if i in phrase.nouns or i in phrase.signs}
                  - {"вечер", "утро", "выходной", "ночь", "день"})[:2]


def _does(phrase, places, i, has):
    """Действие в первом лице: «живу в Уфе», «таксую по ночам», «не ем глютен»."""
    denied, out = phrase.denied(i), []
    said = " ".join(phrase.words[j] for j in places)
    if phrase.verb_in(i, LIVE) and not denied:
        if _where(phrase, places, "в", "на", "под", "за", "у", "возле", "около", "рядом"):
            out.append((HOME, ""))
        if {"один", "одна"} & has or any(phrase.preposition(j) == "с" and word_forms.is_person(phrase.words[j]) for j in places):
            out.append((WITH_WHOM, ""))
    elif phrase.verb_in(i, RENT) and not denied and any(phrase.lemmas[j] & DWELLING for j in places):
        if any(_is_town(phrase, j) for j in _where(phrase, places, "в", "на", "под")):
            out.append((HOME, ""))
    elif phrase.verb_in(i, JOB) and not denied:
        detail = "" if NOW_ONLY & has - {"сейчас"} else _job(phrase, places)
        if detail:
            out.append((WORK, detail))
    elif phrase.verb_in(i, _words("учиться")) and not denied:
        out.append((STUDY, ""))
    elif phrase.verb_in(i, _words("болеть страдать")) and any(phrase.lemmas[j] & CHRONIC for j in places):
        out.append((HEALTH, _objects(phrase, places)[0]))
    elif phrase.verb_in(i, INTAKE) and (denied or phrase.words[i] == "курю") and not {"сегодня", "завтра"} & has:
        out.append((HABIT, " ".join([word_forms.lemma(phrase.words[i]), *_objects(phrase, places)])))
    elif not denied and not NOW_ONLY & has and "futr" not in str(phrase.tags[i]) and (
            phrase.verb_in(i, PASTIME | EARNS) or OFTEN.search(said) or REMOTE.search(said)):
        about = _objects(phrase, places)
        paid = phrase.verb_in(i, EARNS) or REMOTE.search(said)
        if paid:
            out.append((WORK, " ".join(["кем"] + ["где"] * bool(_where(phrase, places, "в", "на")))))
        elif about or phrase.verb_in(i, ALONE):
            out.append((HABIT, " ".join([word_forms.lemma(phrase.words[i]), *about])))
    return out


def _happened(phrase, places, i):
    """Прошедшее о себе: «переехал в Калугу», «родилась в Вологде», «всю жизнь токарем проработал»."""
    if phrase.verb_in(i, MOVED | SETTLED):
        out = []
        if any(_is_town(phrase, j) for j in _where(phrase, places, "в", "на", "под", "к")):
            out.append((HOME, ""))
        if any(_is_town(phrase, j) and phrase.preposition(j) in ("из", "с") for j in places if phrase.pos[j] == "NOUN"):
            out.append((ORIGIN, ""))
        return out
    if phrase.verb_in(i, RAISED) and _where(phrase, places, "в", "на", "под"):
        return [(ORIGIN, "")]
    if phrase.verb_in(i, HIRED):
        return [(WORK, _job(phrase, places) or "где")]
    if phrase.verb_in(i, DID_JOB) and _job(phrase, places) and not NOW_ONLY & {phrase.words[j] for j in places}:
        return [(WORKED, "")]
    return []


# ------------------------------------------------------------------ фразы без действия

def _state(phrase, places, has, close):
    """«Я программист», «сам я с Урала», «у меня двое детей», «женат», а в разговоре о себе и просто «инженер»."""
    out = []
    mine = bool(MINE & has)
    nouns = [i for i in places if phrase.pos[i] == "NOUN"]
    lemmas = {word_forms.lemma(phrase.words[i]) for i in nouns}
    if any(phrase.preposition(i) in ("из", "с") and _is_town(phrase, i) for i in nouns) and (
            {"родом", "я", "сам", "сама"} & has or close and len(nouns) == 1 and len(places) <= 3):
        out.append((ORIGIN, ""))
    trade = _trade(phrase, places, "nomn")
    if TRADE & lemmas and trade or "работа" in lemmas and mine and trade:
        out.append((WORK, "кем"))
    elif trade and "не" not in has and ("я" in has or close and _bare_trade(phrase, places, trade[0])):
        who = [i for i in trade if not phrase.lemmas[i] & NOT_WHO]
        if who:
            out.append((WHO, ""))
            if any(phrase.lemmas[i] & LEARNER for i in who):
                out.append((STUDY, ""))
            elif any(not phrase.lemmas[i] & NOT_JOB for i in who):
                out.append((WORK, " ".join(["кем"] + ["где"] * bool(_where(phrase, places, "в", "на")))))
    if "город" in lemmas and mine and len(places) <= 6:
        out.append((HOME, ""))
    if any(phrase.lemmas[i] & MARITAL or phrase.words[i] in MARITAL for i in places) and not any(
            i in nouns and phrase.can_be(i, "nomn") and not phrase.preposition(i) for i in places):
        out.append((FAMILY, "брак"))
        close = True
    owned = "у" in has and {"меня", "нас"} & has or "есть" in has or close
    for i in nouns:
        base = phrase.lemmas[i]
        who = _kin_at(phrase, i)
        if who and i + 1 in places and _belongs_to(phrase, i, i + 1):
            continue
        if who and (owned or mine):
            if who in CHILDREN and any(phrase.is_count(j) for j in places):
                out.append((FAMILY, "дети"))
            out.append((FAMILY, who))
        elif base & CHRONIC and (owned or mine):
            out.append((HEALTH, sorted(base & CHRONIC)[0]))
        elif "у" in has and mine and phrase.can_be(i, "nomn") and not phrase.preposition(i) and (
                "есть" in has and not base & VAGUE or base & THINGS):
            out.append((HAS, word_forms.lemma(phrase.words[i])))
    return out


def _bare_trade(phrase, places, first):
    """В разговоре о себе «инженер на нефтезаводе», «водитель автобуса» — тоже о себе. «Сантехник в пять» — нет."""
    if first != places[0] or phrase.lemmas[first] & RELATION or any(
            word_forms.is_name(phrase.words[i]) or phrase.is_count(i) for i in places):
        return False
    known = {first, *_where(phrase, places, "в", "на")}
    return all(i in known or phrase.pos[i] == "PREP" and i + 1 in known or phrase.pos[i] == "NOUN" and i - 1 in known
               and phrase.can_be(i, "gent") for i in places)


def _birthday(phrase):
    """«У меня день рождения 3 мая», «родилась 12 октября», но не «у Ильи день рождения»."""
    lemmas = [word_forms.lemma(word) for word in phrase.words]
    if not any(phrase.lemmas[i] & talk.MONTHS or base in talk.MONTHS for i, base in enumerate(lemmas)):
        return False
    everything = range(len(lemmas))
    born = next((i for i in everything if phrase.verb_in(i, BORN)), None)
    if born is not None:
        return _did(phrase, born)
    if not {"рождение", "днюха"} & set(lemmas) and "др" not in phrase.words:
        return False
    first = any("1per" in str(phrase.tags[i]) for i in everything)
    return (bool(MINE & set(phrase.words)) or first) and not _at_others(phrase, list(everything))


# ------------------------------------------------------------------ о чём спрашивают

_ME = r"(?:обо\s+мне|про\s+меня|о\s+мне)"
_KNOW = r"(?:знаешь|помнишь|запомнил|известно|расскажи|скажешь|вспомни)"
_LIVE = r"(?:сейчас\s+|теперь\s+)?жив(?:у|[её]м)"
EVERYTHING = re.compile(
    rf"\b{_KNOW}\b.*\b{_ME}\b|\b{_ME}\b.*\b{_KNOW}\b"
    # «Расскажи о себе» — это просьба к Симу, а «что я рассказывал о себе» — о владельце.
    r"|\bя\b.*\b(?:рассказывал|говорил|рассказал|сказал)а?\b.*\b(?:о\s+себе|про\s+себя)\b"
    r"|\b(?:о\s+себе|про\s+себя)\b.*\b(?:рассказывал|говорил|рассказал|сказал)а?\b"
    r"|\bкто\s+я(?:\s+так(?:ой|ая))?(?:\s+для\s+тебя)?$")
ASKS = tuple((kinds, re.compile("|".join(patterns))) for kinds, patterns in (
    ((ADDRESS, NAME), (r"\bкак\s+(?:мне\s+)?(?:тебе\s+)?(?:меня\s+)?(?:лучше\s+)?(?:называть|обращаться)\b(?!\s+к\s+тебе)",)),
    ((NAME, ADDRESS), (r"\bкак\s+(?:же\s+)?меня\s+(?:зовут|звать)\b", r"\bмо[её]\s+имя\b", r"\bимя\s+мо[её]\b",
                       r"\bкакое\s+у\s+меня\s+имя\b")),
    ((AGE,), (r"\bсколько\s+(?:же\s+)?мне\s+(?:сейчас\s+|уже\s+)?(?:лет|годиков)\b", r"\bмой\s+возраст\b",
              r"\bкакой\s+у\s+меня\s+возраст\b", r"\bсколько\s+лет\s+мне\b")),
    ((BIRTHDAY,), (r"\bкогда\s+(?:у\s+меня|мой|мо[её])\s+(?:день\s+рождени[яе]|днюха|др)\b", r"\bкогда\s+я\s+родил(?:ся|ась)\b",
                   r"\b(?:в\s+какой\s+день|какого\s+числа|в\s+каком\s+(?:месяце|году))\s+(?:я\s+родил(?:ся|ась)|у\s+меня\s+день\s+рождени[яе])\b",
                   r"\bмой\s+день\s+рождени[яе]\s+когда\b")),
    ((HOME,), (rf"\bгде\s+(?:же\s+)?(?:я|мы)\s+{_LIVE}\b", rf"\bв\s+как(?:ом|ой)\s+(?:городе|стране|селе|деревне|районе)\s+(?:я|мы)\s+{_LIVE}\b",
               r"\b(?:какой|как\s+называется)\s+(?:у\s+меня\s+|у\s+нас\s+)?(?:мой\s+|наш\s+)?город\b", r"\bиз\s+какого\s+я\s+города\b",
               r"\bгде\s+жив(?:у|[её]м)\s+(?:я|мы)\b")),
    ((ORIGIN,), (r"\bоткуда\s+я(?:\s+(?:родом|сам|сама))?$", r"\bгде\s+я\s+(?:родил(?:ся|ась)|вырос(?:ла)?)\b",
                 r"\bоткуда\s+(?:родом\s+я|я\s+родом)\b")),
    ((WITH_WHOM,), (rf"\bс\s+кем\s+(?:я|мы)\s+{_LIVE}\b",)),
    ((WORKED, WORK), (r"\b(?:кем|где)\s+я\s+(?:раньше\s+)?работал\w?\b",)),
    ((WORK, WHO, WORKED), (r"\b(?:кем|где)\s+(?:я|мне)\s+(?:сейчас\s+|теперь\s+)?работа(?:ю|ть)\b", r"\bчем\s+я\s+зарабатываю\b",
                           r"\bкто\s+я\s+по\s+(?:профессии|специальности|образованию)\b", r"\bчем\s+я\s+занимаюсь\b.*\bработе\b",
                           r"\bкакая\s+у\s+меня\s+(?:работа|профессия|специальность|должность)\b",
                           r"\bмоя\s+(?:работа|профессия|должность)\b", r"\bпро\s+мою\s+работу\b", r"\bо\s+моей\s+работе\b")),
    ((HABIT, WORK), (r"\bчем\s+я\s+(?:занимаюсь|увлекаюсь)\b", r"\bкакой\s+язык\s+я\s+(?:учу|изучаю)\b", r"\bкак(?:ое|ие)\s+у\s+меня\s+(?:хобби|увлечени[ея]|заняти[ея])\b",
                     r"\bмо[иеё]\s+(?:хобби|увлечени[ея])\b")),
    ((HEALTH,), (r"\bчем\s+я\s+болею\b", r"\bу\s+меня\s+со\s+здоровьем\b", r"\bмо[ейё]\s+здоровье?\b", r"\bкакие\s+у\s+меня\s+болезни\b")),
    ((STUDY,), (r"\bгде\s+я\s+учусь\b", r"\bна\s+кого\s+я\s+учусь\b")),
    ((FAMILY,), (r"\b(?:о|про)\s+мо(?:ей|ю)\s+семь(?:е|ю)\b", r"\bмоя\s+семья\b", r"\bкто\s+у\s+меня\s+есть\b",
                 r"\b(?:о|про)\s+моих\s+(?:близких|родных)\b")),
))
_MARRIED = re.compile(r"\bя\s+(?:ли\s+)?(?:замужем|женат\w?|холост\w*|разведен\w?)\b|\b(?:замужем|женат)\s+ли\s+я\b")
_THEIR_JOB = re.compile(r"\bкем\s+работа(?:ет|ют)\b|\bкто\b.*\bпо\s+профессии\b|\bчем\s+занима(?:ет|ют)ся\b")
_CHILDREN = re.compile(r"\bсколько\s+у\s+(?:меня|нас)\s+(?:всего\s+)?(?:дет(?:ей|ишек)|сынов(?:ей|ья)|доч(?:ерей|ек|ек))\b")


def asked_family(question):
    """О ком из своих спрашивают: «как зовут моего мужа?» → «муж имя », «я женат?» → «брак»; не о своих — пусто."""
    words = talk.words_of(question)
    low = " ".join(words)
    if _MARRIED.search(low):
        return "брак"
    if _CHILDREN.search(low):
        return "дети"
    what = "имя " if talk.wanted(question)[0] == "имя" else "работа" if _THEIR_JOB.search(low) else ""
    if not what or any(word_forms.is_name(word) for word in words):
        return ""
    found = {_kin(word_forms.lemmas(word) | {word_forms.lemma(word)}) for word in words} - {""}
    return f"{found.pop()} {what}" if len(found) == 1 else ""


# Слова самого вопроса о занятиях; остальные сужают список: «чем я занимаюсь по вторникам?».
FRAME = _words("""чем я заниматься увлекаться какой у меня хобби увлечение занятие мой вообще сейчас обычно по в на и сам ты
    помнить знать сказать учить изучать язык""")


def narrowed(question):
    """Начальные формы слов, которые сужают вопрос; «какой язык я учу» — это про «учу»."""
    words = talk.words_of(question)
    extra = {word_forms.lemma(word) for word in words} - FRAME
    return extra | ({"учить", "изучать"} if "язык" in words else set())


def asked(question):
    """Виды, о которых спрашивают; () — обо всём сразу; None — вопрос не об этом."""
    low = " ".join(talk.words_of(question))
    for kinds, pattern in ASKS:
        if pattern.search(low):
            return kinds
    return () if EVERYTHING.search(low) else None
