"""Спрашивает владелец или рассказывает.

В телефоне вопросительный знак часто не ставят: «где мои ключи», «ну когда там зубной», «паспорт где».
А рассказ может начинаться теми же словами: «когда болит голова, пью цитрамон», «как же я устал»,
«кто рано встаёт, тому бог подаёт».

Ошибки стоят по-разному. Вопрос, принятый за рассказ, — это ответ «Запомнил» и мусор в памяти. Рассказ,
принятый за вопрос, хуже: такая запись никогда не станет ответом. Поэтому при сомнении это рассказ.

Часто в одной реплике есть и то и другое: «насос сломался, что делать?». Отвечать надо на вопрос, а помнить —
новость. Поэтому о записях памяти спрашивают не «вопрос ли это», а что в них рассказано: news().
"""
from __future__ import annotations

import re
from functools import lru_cache

from core import word_forms


def _words(text):
    return frozenset(text.split())


ASK = _words("""что чего чему чем кто кого кому кем ком где куда откуда когда почему зачем отчего сколько
    скольки скольких какой какая какое какие какого какую каких каким какими каком какому каков какова каковы
    как чей чья чье чьи чьего чьей чьих чью чьим почем""")
WHICH = frozenset(word for word in ASK if word.startswith("как") and word != "как")
BEFORE_ASK = _words("""в во на с со до у за из от для о об обо про к ко по под над перед через между при без
    из-за из-под ради насчет вместо кроме""")
# С чего начинают, прежде чем спросить.
OPENERS = _words("""ну короче слушай слушайте кстати блин так а и сим симбионт привет эй слышь послушай
    погоди интересно вообще это общем""")
APPEALS = _words("скажи подскажи напомни ответь знаешь помнишь вспомни")       # дальше — сам вопрос
SHOW = _words("расскажи покажи вспомни найди перечисли поищи")                 # сами по себе просьба
WHAT_IF = ("что будет", "что произойд", "что случит", "что делать", "что тогда", "чем это")
RELATIVE = _words("то тот та те тому того тем тех той туда там тогда так")

# «Как раз купил», «как обычно опоздал», «как только приеду».
NOT_HOW = _words("""раз обычно всегда только будто бы и говорится минимум максимум видишь видно договаривались
    договорились обещал обещала раньше прежде знать положено назло следует попало нарочно правило""")
MOOD = _words("""хорошо плохо здорово классно круто красиво жаль жалко больно обидно приятно вкусно тихо холодно
    жарко скучно грустно страшно странно смешно мило чудесно замечательно прекрасно ужасно тяжело надоело достало
    весело уютно повезло темно светло сыро душно""")
FEELING = _words("""рад рада устал устала соскучился соскучилась скучаю люблю ненавижу счастлив счастлива замерз
    замерзла проголодался проголодалась хочу испугался испугалась переживаю волнуюсь боюсь задолбался задолбалась
    бесит бесят бесишь раздражает достал достала достали надоел надоела надоели нравится хочется""")
WOW = _words("""красота кошмар ужас прелесть глупость дурак дура молодец умница умничка счастье радость жуть бред
    позор жалость досада гадость мерзость чудо разница прелестная""")
SPLENDID = _words("""хороший прекрасный чудесный красивый вкусный длинный тяжелый замечательный отличный классный
    ужасный страшный умный смешной милый странный долгий холодный жаркий теплый""")
SAYINGS = ("кому как", "кому сказать", "чего только", "что поделать", "что поделаешь", "кто знает",
           "кто его знает", "кто бы", "сколько можно", "как есть", "до чего же", "где уж", "куда уж", "куда там",
           "сколько лет сколько зим", "на чем свет стоит", "как снег на голову", "как рукой сняло", "как в старые",
           "как две капли", "как в сказке", "как на иголках", "как белка в колесе", "как быстро время", "как время летит")
# Дальше может стоять ещё одно действие, а вопрос всё равно один: «когда придёт мастер чинить кран».
MODAL = _words("""быть мочь хотеть собираться обещать начать начинать закончить решить просить попросить успеть уметь
    планировать думать должный надо нужно можно нельзя пора стать велеть советовать разрешить идти пойти ходить
    сходить прийти приходить зайти ехать поехать приехать приезжать""")

# Просьбы начинаются с этих глаголов. Любое «сделай так» брать нельзя: «отстань», «подай заявление,
# говорит мастер», «жди меня» — не просьбы к Симу.
THINK = _words("""подумай обдумай поразмысли поразмышляй размышляй порассуждай рассуди разберись разбери проанализируй
    анализируй изучи исследуй прикинь оцени взвесь подытожь обобщи""")
REQUESTS = THINK | _words("""напиши составь сочини переведи придумай сформулируй перепиши посоветуй помоги объясни
    назови посчитай рассчитай сделай перескажи продолжай продолжи поговори скажи подскажи дай предложи
    подбери выбери сравни проверь исправь сократи дополни опиши нарисуй спой пошути рассмеши научи
    порекомендуй реши найди покажи расскажи ответь повтори уточни поясни развесели поддержи распиши загугли
    поздравь похвали угадай спроси выслушай набросай перечисли""")
TOGETHER = _words("""подумаем обдумаем поразмыслим поразмышляем порассуждаем разберемся разберем обсудим прикинем рассудим
    проанализируем изучим оценим взвесим""")

_TOKEN = re.compile(r"[а-яa-z]+(?:-[а-яa-z]+)*|\d+(?:[.,:]\d+)*|[,.;:!—]")
_STOPS = frozenset(",.;:!—")


def is_question(text) -> bool:
    """Вопрос или просьба вспомнить. При сомнении — нет."""
    low = " ".join(word_forms.from_latin(text).lower().replace("ё", "е").split())
    if "?" in low:
        return True
    padded = f" {low} ".replace(" что ли ", " ")         # «возраст, что ли» — не вопрос
    if any(phrase in padded and not _retold(padded, phrase) for phrase in (*WHAT_IF, " ли ")):
        return True
    return _asks(low)


_RETELLS = re.compile(r"(?:по|рас)?(?:спр[ао]|посмотр|погляд|увид|узна|зна|дума|сказа|говор|объясн|рассказ|гада|спор|реша|реши|пон[иея]|неизвест)")


_FIND_OUT = _words("узнай посмотри погляди реши спроси объясни")


def _retold(low, phrase):
    """«Спросил, спят ли рыбы», «посмотрим, что будет» — рассказ: сейчас он ни о чём не спрашивает."""
    sentence = re.split(r"[.!;…]", low[:low.index(phrase)])[-1]
    lead = _TOKEN.findall(sentence.rpartition(",")[0])
    return any(_RETELLS.match(word) for word in lead) and not any(word in APPEALS | SHOW | _FIND_OUT for word in lead)


_PLEASE = re.compile(r"^\W*(?:(?:ну|а|и|так|слушай|короче|сим|пожалуйста|можешь|ты)\W+)*(скажи|подскажи|напомни|ответь|вспомни|расскажи|покажи|найди"
                     r"|перечисли|поищи|посмотри)(?:те|-ка)?\b\W*(?:(?:мне|нам|пожалуйста|все|всё|ещ[её]|запис[ьи]|что-нибудь|сим|там)\b\W*)*(.*?)\W*$",
                     re.IGNORECASE | re.DOTALL)
_LISTS = re.compile(r"^(?:(?:мои|моих|все|открытые|незакрытые)\s+)*(?:дела|задачи|цели|мечты|планы|вкусы|правила)$", re.IGNORECASE)


def to_memory(text):
    """Просьба, на которую может ответить память, — вопросом. Иначе пусто: «расскажи анекдот».

    «Расскажи про Марека» — «что ты знаешь про Марека?», «подскажи, где паспорт» — «где паспорт?»,
    «покажи мои цели» — «какие у меня цели?», «найди паспорт» — «что ты знаешь про паспорт?».
    """
    found = _PLEASE.match(str(text or ""))
    verb, rest = (found[1].lower(), " ".join(found[2].split())) if found else ("", "")
    tokens = _TOKEN.findall(rest.lower().replace("ё", "е"))
    if not tokens or len(tokens) > 12:
        return ""
    if _starts_as_question(tokens):
        return rest + "?"
    if _LISTS.match(rest):
        return "какие у меня " + re.sub(r"^(?:(?:мои|моих|все)\s+)+", "", rest, flags=re.IGNORECASE) + "?"
    if re.match(r"(?:про|о|об|обо|насчет|насчёт)\s+(?!себя\b|себе\b|тебя\b|тебе\b)", rest, re.IGNORECASE):
        return f"что ты знаешь {rest}?"
    if verb in ("найди", "поищи", "покажи", "напомни", "вспомни") and len(tokens) <= 4 and any(map(word_forms.is_noun, tokens)) and not any(
            str(getattr(word_forms.best_tag(word), "POS", "")) in ("INFN", "VERB") for word in tokens):
        return f"что ты знаешь про {rest}?"
    return ""


_GO_ON = ("дальше", "продолж", "следующ", "останов", "нача", "шаг")
_AROUND_GO_ON = _words("""ну а и так ладно ок окей сим давай хорошо пожалуйста что чего куда как какой нам мне мы у нас будем
    делать делаем работать работаем работу над проектом проект на чем где с же""")


def goes_on(text):
    """«Дальше», «что дальше?», «где мы остановились» — просьба продолжить, а «живём дальше» — просто слова."""
    words = [word for word in re.findall(r"[а-я]+", str(text or "").lower().replace("ё", "е")) if word not in _AROUND_GO_ON]
    return bool(words) and all(word.startswith(_GO_ON) for word in words)


@lru_cache(maxsize=8192)
def _asks(low):
    tokens = _TOKEN.findall(low)
    while tokens and (tokens[0] in OPENERS or tokens[0] in _STOPS or tokens[:2] == ["в", "общем"]):
        tokens = tokens[2:] if tokens[:2] == ["в", "общем"] else tokens[1:]
    if not tokens:
        return False
    if tokens[0] in SHOW or tokens[:2] == ["который", "час"]:
        return True
    appeal = 1 if tokens[0] in ("ты", "не") else 0
    appeal += 1 if tokens[appeal:appeal + 1] == ["не"] else 0
    if tokens[appeal:appeal + 1] and tokens[appeal] in APPEALS:
        rest = [token for token in tokens[appeal + 1:]]
        while rest and (rest[0] in _STOPS or rest[0] in ("мне", "пожалуйста", "плиз", "ты", "сим")):
            rest = rest[1:]
        return _starts_as_question(rest)
    return _starts_as_question(tokens) or _asks_last(tokens)


def _ask_place(tokens):
    """Где стоит вопросительное слово, если фраза с него начинается: «где», «на каком», «из-за чего»."""
    for i in (0, 1):
        if i < len(tokens) and _is_ask(tokens[i]):
            return i
        if i >= len(tokens) or tokens[i] not in BEFORE_ASK:
            break
    return None


@lru_cache(maxsize=4096)
def _is_ask(word):
    if word in ASK:
        return True
    # «Кгода», «скоько», «ккаого»: слова с одной опечаткой, которых нет в словаре.
    return (len(word) >= 4 and word.isalpha() and word_forms.available() and not word_forms.lemmas(word)
            and any(len(known) >= 5 and one_slip(word, known) for known in ASK))


def one_slip(word, known):
    """Одна опечатка: лишняя, пропущенная, другая буква или две переставленные."""
    if abs(len(word) - len(known)) > 1:
        return False
    if len(word) == len(known):
        wrong = [i for i in range(len(word)) if word[i] != known[i]]
        return len(wrong) == 1 or (len(wrong) == 2 and wrong[1] == wrong[0] + 1
                                   and word[wrong[0]] == known[wrong[1]] and word[wrong[1]] == known[wrong[0]])
    short, long = sorted((word, known), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _starts_as_question(tokens):
    place = _ask_place(tokens)
    if place is None:
        return False
    ask, rest = tokens[place], tokens[place + 1:]
    words = [token for token in rest if token not in _STOPS]
    if not words:
        return True             # «почему», «и что»
    if rest[0] in ("то", "нибудь", "либо") or "ни" in words[:2] or words[:2] == ["только", "не"]:
        return False            # «где то потерял», «куда ни глянь», «где только не искал»
    if " ".join(tokens).startswith(SAYINGS):
        return False
    if ask == "как" and _is_exclaimed(words) or ask in WHICH and _is_admired(words):
        return False
    if ask == "чем" and ("тем" in words or _tag_has(words[0], "COMP")):
        return False            # «чем дальше, тем интереснее»
    if _answers_itself(rest):
        return False
    return ask != "когда" or _asks_when(rest)


def _is_exclaimed(words):
    if words[0] in NOT_HOW:
        return True
    words = words[1:] if words[0] == "же" else words
    return bool(words) and (words[0] in MOOD or bool(FEELING & set(words[:4]))
                            or words[0] in ("мне", "я", "у", "нам", "мы") and bool(MOOD & set(words[1:4])))


def _is_admired(words):
    """«Какая красота за окном», «какой же сегодня длинный день», но не «какой тёплый свитер взять»."""
    if WOW & set(words[:3]):
        return True
    if not any(word_forms.lemma(word) in SPLENDID for word in words[:4]):
        return False
    return not any(_is_verb(word) for word in words)


def _answers_itself(rest):
    """«Кто рано встаёт, тому бог подаёт»: вторая половина отвечает первой."""
    seen_verb = False
    for i, word in enumerate(rest):
        if word in RELATIVE and i and (seen_verb or rest[i - 1] in _STOPS or rest[i + 1:i + 2] == ["и"]):
            after = rest[i + 1:]
            if after[:1] == ["и"] or any(_is_verb(token) for token in after):
                return True
        seen_verb = seen_verb or _is_verb(word)
    return False


def _asks_when(rest):
    """«Когда приходит посылка» — вопрос, «когда болит голова пью цитрамон» — рассказ."""
    words = [token for token in rest if token not in _STOPS]
    if "," in rest or words[0] in MOOD and any(_is_verb(word) for word in words[1:]):
        return False            # «когда холодно болят суставы»
    if not word_forms.available():
        return len(words) <= 3
    tags = [word_forms.best_tag(word) for word in words]
    pos = [str(tag.POS) for tag in tags]
    finite = [i for i, kind in enumerate(pos) if kind in ("VERB", "PRED") or words[i] in ("должен", "должна", "должны")]
    if len(finite) > 1 or finite and any(word_forms.may_be_verb(words[i]) for i in range(finite[0] + 1, len(words))):
        return False            # «когда приду домой полью цветы»
    infinitives = [i for i, kind in enumerate(pos) if kind == "INFN"]
    alone = bool(finite) and "intr" in tags[finite[0]]      # у такого действия нет «кого, что»: «ноет колено»
    named = [i for i, tag in enumerate(tags) if pos[i] == "NOUN" and not (i and pos[i - 1] == "PREP") and (
        str(tag.case) == "nomn" or alone and str(tag.case) == "accs" and "nomn" in word_forms.cases(words[i]))]
    if infinitives and not finite:
        # «Когда поменять фильтр» — вопрос, «когда температура ниже пяти включить обогрев» — правило.
        return not any(i < infinitives[0] for i in named)
    if infinitives and word_forms.lemma(words[finite[0]]) not in MODAL:
        return False
    if infinitives and words[finite[0]].startswith("буд") and "perf" in tags[infinitives[0]]:
        return False            # «когда буду в магазине купить хлеб»
    named = [i for i in named if not infinitives or i < infinitives[0]]     # «придёт мастер чинить кран»
    if alone and len(named) > 1:
        # «Когда дождь, у меня болит спина» без запятой: у «дождя» и у «спины» своя половина.
        return named[-1] - named[0] == len(named) - 1
    return True


def _asks_last(tokens):
    """«Ключи где», «а паспорт где лежит», «врача как зовут»."""
    if len(tokens) > 7 or _STOPS & set(tokens):
        return False
    place = next((i for i, word in enumerate(tokens) if word in ASK or word in BEFORE_ASK
                  and tokens[i + 1:i + 2] and tokens[i + 1] in ASK), None)
    if not place:
        return False
    before = tokens[:place]
    after = tokens[place + (tokens[place] not in ASK):]
    ask, tail = after[0], after[1:]
    if ask == "что" or ask == "как" and not {"зовут", "звать", "звали", "называется", "дела"} & set(tail[:2]):
        return False            # «устал как собака», «мужик что чинил кран»
    if ask in WHICH and tail and _tag_has(tail[0], "NOUN"):
        tail = tail[1:]         # «кроссовки какого размера брать»
    if len(tail) > 2 or any(not _is_verb(word) and word not in ("там", "он", "она", "оно", "они") for word in tail):
        return False
    return word_forms.available() and any(_tag_has(word, "NOUN") or word == "ты" for word in before) and all(
        str(getattr(word_forms.best_tag(word), "POS", "")) in ("NOUN", "ADJF", "NPRO", "PREP") for word in before)


def _tag_has(word, mark):
    tag = word_forms.best_tag(word)
    return tag is not None and (str(tag.POS) == mark or mark in str(tag))


def _is_verb(word):
    tag = word_forms.best_tag(word)
    if tag is None:
        return bool(re.search(r"(?:[аеиуюяо]т|[аяеиу]л[аои]?|ешь|ишь|ем|им|ть)(?:ся|сь)?$", word))
    return str(tag.POS) in ("VERB", "INFN", "PRED")


# ------------------------------------------------------------------ новость и вопрос в одной реплике

_SENTENCE = re.compile(r"(.+?)([!?…\n;]+|\.(?=\s|$)|$)", re.DOTALL)
_COMMA = re.compile(r",(?!\d)|:(?!\d)|\s[—–-]+\s")
_POLITE = _words("пожалуйста плиз спасибо мне нам сим симбионт еще ка же")
_IF = _words("если когда пока раз хотя чтобы чтоб хоть ли вдруг пусть коли")
# «Переведи: насос сломался» — это слова для работы, а не новость.
_MATERIAL = _words("переведи перепиши исправь сократи перескажи сформулируй сочини дополни спой нарисуй повтори")
_TELL = _words("скажи напиши ответь объясни напомни передай сообщи")
# «Ты не знаешь, насос сломался?», «как думаешь, приедет?»: дальше то, о чём спрашивают, а не новость.
_ASKS_ABOUT = re.compile(r"(?:по|у|рас|вс)?(?:зна[юетш]|дума[юетй]|пон[иея]|счита[юе]|каж|помн|слыш|скаж|говор|спр[ао]|интерес|надеюсь|боюсь|увер)")
_LOOK = _words("напомни вспомни поищи посмотри погляди глянь")
_TAGS = _words("да нет так верно правда правильно ага угу точно")


@lru_cache(maxsize=16384)       # каждый вопрос спрашивает об этом у трёхсот записей
def news(text) -> str:
    """Что в реплике рассказано: из «Насос сломался. Что делать?» — «Насос сломался». Рассказ — целиком, как есть.

    Пусто — владелец только спросил или попросил: «проанализируй насос» — это не сведения о насосе.
    """
    text = str(text or "")
    plain = word_forms.from_latin(text)
    if not is_question(plain) and _request(_tokens(plain)) is None:
        return text
    kept = [part for sentence, end in _SENTENCE.findall(plain) if sentence.strip() for part in _told_in(sentence, "?" in end)]
    return ". ".join(kept)


def question(text) -> str:
    """О чём спросили рядом с новостью: из «Еду в Краков, где мой паспорт?» — «где мой паспорт?». Новости нет — вся реплика."""
    plain = word_forms.from_latin(text)
    told = news(plain)
    if not told or told == plain or not is_question(plain):
        return plain
    rest = plain
    for part in told.split(". "):
        rest = rest.replace(part, " ", 1)
    rest = " ".join(rest.split()).strip(" ,.;:!—–-")
    return rest if is_question(rest) else plain


def _tokens(text):
    tokens = _TOKEN.findall(" ".join(str(text).lower().replace("ё", "е").split()))
    while tokens and (tokens[0] in OPENERS | _POLITE or tokens[0] in _STOPS or tokens[0] == "ты" and tokens[1:2] and _verb(tokens[1]) in REQUESTS):
        tokens = tokens[1:]
    return tokens


def _verb(word):
    """«Подумайте», «подумай-ка», «разберитесь» — «подумай», «разберись»."""
    word = word.removesuffix("-ка")
    return word if word in REQUESTS else word[:-4] + "сь" if word.endswith("тесь") else word.removesuffix("те")


def is_request(text) -> bool:
    """Начинается ли реплика с просьбы к Симу: «помоги, насос сломался»."""
    return _request(_tokens(word_forms.from_latin(text))) is not None


def _request(tokens):
    """(глагол, что дальше) просьбы к Симу: «проанализируй насос», «давай разберёмся с насосом», «можешь помочь?» — или None."""
    if not tokens:
        return None
    first, rest = _verb(tokens[0]), tokens[1:]
    if first in REQUESTS:
        return None if rest[:1] == ["бог"] else (first, rest)
    if first in _LOOK:
        return first, rest
    if first == "давай" and rest and rest[0] in TOGETHER or first in ("можешь", "сможешь") and rest and rest[0].endswith(("ть", "ться", "ти")):
        return rest[0], rest[1:]
    return None


def _told_in(sentence, asked):
    """[части одного предложения, где что-то рассказано]; asked — в конце стоит «?»."""
    if not asked and not is_question(sentence) and _request(_tokens(sentence)) is None:
        return [sentence.strip()]
    parts = [part.strip() for part in _COMMA.split(sentence) if _tokens(part)]
    if not parts:
        return []
    request = _request(_tokens(parts[0]))
    if request is not None:
        verb, rest = request
        if verb in _MATERIAL:
            return []
        return _told_at_once(parts[0], verb, rest, parts[1:]) + ([] if asked and len(parts) == 2 else _stated(parts[1:], asked))
    if len(parts) == 1:
        return _before_question(sentence)
    return _stated(parts, asked)


def _stated(parts, asked):
    """Из частей через запятую — те, что говорят сами за себя: «насос сломался», «у Эвы день рождения 5 января»."""
    lines = [_tokens(part) for part in parts]
    question = next((i for i, tokens in enumerate(lines) if _starts_as_question(tokens) or " ли " in f" {' '.join(tokens)} "), None)
    if question is None and asked and lines:
        question = len(lines) - 1               # «Кот съел пластик, это опасно?»: спрашивает конец
        if _TAGS & set(lines[-1][:1]) and len(lines[-1]) <= 2 or not _asks_itself(lines[-1]):
            return []                           # «Марек приедет, да?», «приедет в субботу, в десять?» — всё это один вопрос
    kept, governed = [], False
    for i, (part, tokens) in enumerate(zip(parts, lines)):
        if tokens[0] in _IF or tokens[0].startswith("котор"):
            if question is not None and i < question:
                return kept                     # «Если насос сломался, что делать?» — он пока только предполагает
            continue
        if i == question or any(_ASKS_ABOUT.match(word) for word in tokens) and len(tokens) <= 4:
            governed = governed or i != question or any(_ASKS_ABOUT.match(word) for word in tokens)
            continue
        if not _starts_as_question(tokens) and not (governed and asked) and _states(tokens, asked):
            kept.append(_without_appeal(part))
    return kept


def _told_at_once(part, verb, rest, others):
    """Новость прямо в просьбе: «подумай насос греется», «напомни завтра купить хлеб», «напиши Марине, что приеду в пятницу»."""
    words = [word for word in rest if word not in _POLITE]
    if verb == "напомни" and words and not _starts_as_question(words):
        if any(_part_of_speech(word) == "INFN" for word in words) or any(word.isdigit() or word[0].isdigit() for word in words):
            return [part]                       # само дело или время: «напомни про собрание завтра в 10»
    place = next((i for i, word in enumerate(words) if i and (word in ASK or word in _IF or word.startswith("котор"))), len(words))
    if verb in _TELL and place < len(words) and words[place] == "что" and any(_to_whom(word) for word in words[:place]):
        return [part]                           # «скажи Мареку что ключи у соседа»
    if verb in _TELL and others and _tokens(others[0])[:1] == ["что"] and (
            any(_to_whom(word) for word in words) or verb == "напомни" and _is_whole(_tokens(others[0])[1:])):
        return [", ".join([part, *others])]
    if words and not _starts_as_question(words) and any(_part_of_speech(word) == "VERB" and not _tag_has(word, "impr") for word in words[:place]):
        return [part]
    return []


def _before_question(sentence):
    """Без запятых: «насос сломался что делать» — «насос сломался»."""
    words = sentence.split()
    low = [word.lower().replace("ё", "е").strip(" ,.!?") for word in words]
    for i in range(1, len(low) - 1):
        if low[i] in ASK and _part_of_speech(low[i + 1]) == "INFN" and _states(low[:i], False) and not any(map(_ASKS_ABOUT.match, low[:i])) and low[0] not in _IF:
            return [" ".join(words[:i])]
    return []


def _part_of_speech(word):
    return str(getattr(word_forms.best_tag(word), "POS", ""))


def _asks_itself(tokens):
    """Последняя часть — отдельный вопрос («подойдёт?», «это опасно?», «зря?»), а не конец прежнего («…, в десять?»)."""
    if not word_forms.available():
        return any(_is_verb(word) for word in tokens)
    return any(_part_of_speech(word) in ("VERB", "INFN", "PRED", "PRTS", "ADJS", "COMP") for word in tokens) or tokens[-1] == "зря" or (
        len(tokens) <= 3 and tokens[-1].endswith("о") and _part_of_speech(tokens[-1]) == "ADVB")


def _states(tokens, asked):
    """Часть сама что-то сообщает: «насос сломался», «завтра в 9 собеседование», «ключи у соседа»."""
    words = [word for word in tokens if word not in _POLITE and word not in _STOPS]
    if not words or asked and {"ты", "вы"} & set(words):
        return False
    if len(words) == 1:
        return _part_of_speech(words[0]) == "VERB" and not _tag_has(words[0], "impr")
    if any(_part_of_speech(word) in ("PRED", "PRTS", "ADJS") or _is_verb(word) and _part_of_speech(word) != "INFN"
           and not _tag_has(word, "impr") for word in words) or word_forms.may_be_verb(words[0]):       # «еду в Краков» — не о еде
        return True
    return _is_whole(words)


def _is_whole(words):
    """Полная фраза и без глагола: «ключи у соседа», «собрание завтра в 10». А «про насос» и «добрый день» — нет."""
    if not word_forms.available():
        return False
    named = [i for i, word in enumerate(words) if word_forms.is_noun(word) and "nomn" in word_forms.cases(word) and not (i and words[i - 1] in BEFORE_ASK)]
    verb = next((word for word in words if _part_of_speech(word) == "VERB"), "")
    if verb:                                    # «в субботу приедет Марек»: «что» здесь не то, о чём спрашивают
        return bool(named) and ("intr" in str(word_forms.best_tag(verb)) or len(named) > 1)
    return bool(named) and any(word in BEFORE_ASK or word[0].isdigit() for word in words)


def _to_whom(word):
    return (word_forms.is_name(word) or word_forms.is_person(word) or word in ("ему", "ей", "им")) and word_forms.can_be(word, "datv")


def _without_appeal(part):
    """«Слушай, насос сломался»: обращение уже отделено запятой, остаётся сама мысль."""
    return part.strip(" .,!?…")


def to_think(text):
    """«Подумай о насосе», «помоги с насосом», «посоветуй, что делать» — вопросом к памяти и правилам. Иначе пусто."""
    tokens = _tokens(word_forms.from_latin(text))
    request = _request(tokens)
    if request is None:
        return ""
    verb, rest = request
    rest = [word for word in rest if word not in _POLITE | _DEEPER]
    while rest and rest[0] in _STOPS:
        rest = rest[1:]
    if rest and rest[0] in ("вывод", "выводы", "анализ", "совет", "решение", "ситуацию", "проблему", "вопрос", "что-нибудь", "дело", "тему") and rest[1:]:
        rest, verb = rest[1:], "подумай"
    if not rest or len(rest) > 12 or _STOPS & set(rest[:-1]) and not _starts_as_question(rest):
        return ""
    cased = {word.lower().replace("ё", "е"): word for word in re.findall(r"[А-ЯЁа-яёA-Za-z0-9-]+", word_forms.from_latin(text))}
    line = re.sub(r"[а-яa-z0-9-]+", lambda found: cased.get(found[0], found[0]), " ".join(rest)).replace(" ,", ",").strip(" ,.!")
    if _starts_as_question(rest):
        return line + "?"
    if rest[0] in ("с", "со", "над", "надо") and rest[1:]:
        return "что " + ("с " if rest[0] in ("над", "надо") else rest[0] + " ") + line.partition(" ")[2] + "?"
    if rest[0] in ("о", "об", "обо", "про", "насчет", "по", "из-за"):
        return f"что ты знаешь {line}?"
    if (verb in THINK or verb in TOGETHER or verb.endswith(("ть", "ться", "ти"))) and word_forms.available() and any(map(word_forms.is_noun, rest)) and not any(
            _is_verb(word) for word in rest):
        return f"что ты знаешь про {line}?"
    return ""


_DEEPER = _words("хорошенько глубже получше как-нибудь внимательно подробно подробнее вместе сам сама еще-раз пока теперь")


# ------------------------------------------------------------------ «забудь про паспорт»

# «Не забудь купить хлеб» — наоборот, дело, а «удали приложение» — вообще не о памяти.
_TO_FORGET = re.compile(
    r"^(?:(?:ну|слушай|сим|симбионт|пожалуйста|а|и|так|давай|лучше|все)[\s,]+)*"
    r"(?:(?:по)?забудь(?:те)?|(?:ты\s+)?(?:можешь|сможешь)\s+(?:ты\s+)?забыть?"
    r"|(?:удали|сотри|убери)(?:те)?(?=.*\b(?:запис|воспоминан|памят)))(?![а-я])(.*)$", re.DOTALL)
_NOT_ABOUT = _words("""про о об обо насчет что то это эту этот из в у запись записи записью воспоминание воспоминания
    память памяти пожалуйста я ты мне меня мой моя мое мою мои моего моей моих навсегда совсем правило факт слова
    говорил говорила рассказывал рассказывала сказал сказала знаешь помнишь""")
_THE_LAST = _words("""это то последнее последнюю запись что я только сейчас сказал сказала неважно пошутил пошутила
    проехали ладно пожалуйста""")
_EVERYTHING = _words("все всю вообще")
LAST, EVERYTHING = "последнее", "всё"


def to_forget(text):
    """О чём владелец просит забыть: слова, LAST, EVERYTHING или None, если он просит не об этом."""
    match = _TO_FORGET.match(" ".join(word_forms.from_latin(text).lower().replace("ё", "е").split()))
    if not match:
        return None
    words = re.findall(r"[а-яa-z0-9]+(?:-[а-яa-z0-9]+)*", match[1])
    if _THE_LAST.issuperset(words):
        return LAST
    return " ".join(word for word in words if word not in _NOT_ABOUT | _EVERYTHING) or EVERYTHING


_AGREED = _words("""да ага угу конечно верно точно удаляй удали удалить забудь забыть стирай сотри стереть давай можно
    ок окей хорошо обе оба все""")
_REFUSED = _words("нет неа не стой стоп отмена отмени оставь оставить передумал передумала")
_AROUND = _words("и их ее его это надо нужно пожалуйста только номер номера запись записи сим")
_BY_ORDER = {word: number for number, forms in enumerate((
    "первую первый первое первая", "вторую второй второе вторая", "третью третий третье третья",
    "четвертую четвертый четвертое четвертая", "пятую пятый пятое пятая"), 1) for word in forms.split()}


def chosen(text, count):
    """Ответ на «удалить?»: какие по счёту из count, [] — ничего, None — ответили не на это.

    Удалённого не вернуть, поэтому «да нет», «да, но…» и неизвестный номер согласием не считаются.
    """
    words = re.findall(r"[а-яa-z]+|\d+", word_forms.from_latin(text).lower().replace("ё", "е"))
    numbers = [int(word) if word.isdigit() else _BY_ORDER[word] for word in words
               if word.isdigit() or word in _BY_ORDER]
    rest = {word for word in words if not word.isdigit() and word not in _BY_ORDER}
    if rest & _REFUSED:
        return [] if rest <= _REFUSED | _AGREED | _AROUND and not numbers else None
    if not rest <= _AGREED | _AROUND or not (numbers or rest & _AGREED):
        return None
    if not numbers:
        return list(range(count))
    return sorted({number - 1 for number in numbers}) if all(1 <= number <= count for number in numbers) else None
