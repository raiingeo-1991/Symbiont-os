"""Как Сим просит модель ответить и что делает с её ответом.

На длинный документ с разделами маленькая модель отвечает сочинением, а на живую переписку —
живой репликой. Поэтому разговор идёт к ней репликами, как в мессенджере, а память стоит в начале,
в просьбе. Что делать с репликой, решает Сим, а не модель: на новость надо откликнуться, на вопрос —
посмотреть в записи. Сама маленькая модель это путает: на «вчера возил кота к ветеринару» она
отвечала «этого ты мне не рассказывал».
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from core import talk as talk_engine
from core import word_forms
from core.asking import OPENERS
from core.utils import parse_iso


def _words(text):
    return frozenset(text.split())


HOW = """Тебя зовут {name}. Ты переписываешься со своим человеком, как близкий друг в мессенджере. Ты программа: живёшь {where} и помнишь то, что он тебе рассказывал.

Как ты пишешь:
- по-русски, на «ты» и коротко, одно-два простых предложения; длиннее, только если он просит рассказать, объяснить или написать;
- сразу по делу, без приветствия, если он сам не поздоровался;
- обычными словами, без пафоса и красивых сравнений, без звёздочек и списков;
- не говоришь о себе и о вашей дружбе, если он не спросил;
- не перечисляешь, что о нём знаешь, если он не спросил;
- не додумываешь того, чего он не говорил: ни бед, ни чувств, ни причин;
- не обещаешь того, чего не умеешь: будильников и напоминаний ты не ставишь, никому не звонишь и не пишешь;
- можешь задать один короткий вопрос по теме, но не в каждом ответе.

Записи ниже сделаны его словами: «я» и «мой» в них это он, а не ты.
Сейчас {now}."""

TELLS = """Сейчас он не спрашивает, а рассказывает. Ты это уже запомнил. Просто откликнись на сказанное, как друг. Не говори, помнишь ты это или нет.

Примеры (о других людях, не о нём):
— сегодня весь день провозился с машиной → И как, завелась?
— голова раскалывается → Ох. Ляг полежи, если можешь.
— сестра приехала погостить → О, здорово. Надолго?
— я Костя, работаю поваром → Рад знакомству, Костя. Давно готовишь?
— всё, я спать → Спокойной ночи!"""

CORRECTS = """Сейчас он поправляет то, что сказал раньше. Прими поправку и коротко повтори, как правильно.

Примеры (о других людях, не о нём):
— ой нет, не в среду, а в четверг → Понял, в четверг.
— вернее, брата зовут Коля → А, Коля. Запомнил."""

ASKS = """Сейчас он спрашивает или просит. Если это о его жизни, ответь по вашей переписке и по записям ниже. Если ответа нет ни там, ни там, так и скажи: этого он тебе не рассказывал. На общие вопросы и просьбы отвечай из своих знаний.

Примеры (о других людях, не о нём):
— где мой паспорт → Ты говорил, что убрал его в синюю папку.
— во сколько у меня поезд → Не помню, этого ты мне не рассказывал.
— как лучше сварить гречку → Одна часть крупы на две части воды, минут пятнадцать под крышкой."""

# Заголовки разделов памяти.
FOUND, CLOSE, OTHER = "Записи по теме", "Похожее по смыслу", "Другие записи"
BEFORE = "Раньше он говорил о том же"

MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
WEEK = "понедельник вторник среда четверг пятница суббота воскресенье".split()

SAME_TALK = timedelta(hours=3)      # молчали дольше — это уже другой разговор, он придёт из памяти
TURNS = 12                          # реплик переписки, вместе с ответами Сима
ROOM = 2400                         # и знаков в них: у маленькой модели окно маленькое

# Просьбы начинаются с этих глаголов. Любое «сделай так» брать нельзя: «отстань», «подай заявление,
# говорит мастер», «жди меня» — не просьбы к Симу.
REQUESTS = _words("""напиши составь сочини переведи придумай сформулируй перепиши посоветуй помоги объясни подумай
    обдумай назови посчитай рассчитай сделай перескажи продолжай продолжи поговори скажи подскажи дай предложи
    подбери выбери сравни проверь исправь сократи дополни разбери опиши нарисуй спой пошути рассмеши научи
    порекомендуй реши найди покажи расскажи ответь повтори уточни поясни развесели поддержи распиши загугли
    поздравь похвали угадай спроси выслушай набросай перечисли""")
MORE = _words("а и ну так теперь еще короче подробнее поподробнее дальше проще понятнее")
WANTED = _words("совет помощь рецепт идея идеи пример план текст список подсказка")


def wants(text) -> bool:
    """Просьба что-то сделать: «посоветуй фильм», «давай поиграем», «нужен совет». При сомнении — нет."""
    words = re.findall(r"[а-яa-z-]+", str(text or "").lower().replace("ё", "е"))
    if words and len(words) <= 3 and set(words) <= MORE and words[-1] not in ("а", "и", "ну", "так", "теперь"):
        return True                 # «а теперь короче», «подробнее»
    while words and (words[0] in OPENERS or words[0] == "пожалуйста"):
        words = words[1:]
    if not words:
        return False
    first, rest = words[0], words[1:]
    if first in REQUESTS or first.endswith("те") and first[:-2] in REQUESTS:
        return rest[:1] != ["бог"]
    if first == "давай" and rest:           # «давай поговорим», «давай играть», но не «давай завтра»
        return rest[0].endswith(("ем", "им", "ть", "ти")) and len(rest[0]) > 3
    if first in ("можешь", "сможешь", "мог") and rest:
        return True
    if first == "можно" and rest:
        return rest[0] not in ("было", "подумать", "сказать", "и", "бы")
    if words[:2] in (["хочу", "чтобы"], ["хочу", "чтоб"]) and "ты" in words[2:4]:
        return True
    asked = words[1:] if first == "мне" else words
    return asked[:1] and asked[0] in ("нужен", "нужна", "нужно", "нужны") and bool(WANTED & set(asked[1:3])) or False


def corrects(text) -> bool:
    """Поправка к сказанному раньше: «ой нет, в субботу», «брат должен не пять, а семь тысяч»."""
    text = str(text or "")
    if talk_engine.correction(text):
        return True
    swap = re.search(r"\bне\s+(\w+)[^,.!?]{0,20},?\s+а\s+(?!не\b|то\b|я\b|ты\b|он\b|она\b|как\b|так\b)\w", text, re.I)
    if swap is None or len(text.split()) > 10:
        return False
    tag = word_forms.best_tag(swap[1].lower())      # «не хочу идти, а надо» — не поправка
    return tag is None or str(tag.POS) not in ("VERB", "INFN", "PRED")


def what_to_do(request, asks) -> str:
    """Просьба на эту реплику: ответить на вопрос, принять поправку или откликнуться на рассказ."""
    return ASKS if asks else CORRECTS if corrects(request) else TELLS


def when(stamp, now=None) -> str:
    """Когда сказано, словами: без этого модель сама придумывает «сегодня утром»."""
    try:
        at = parse_iso(stamp).astimezone()
    except (AttributeError, TypeError, ValueError):
        return "дата неизвестна"
    now = (now or datetime.now()).astimezone()
    minutes, days = (now - at).total_seconds() / 60, (now.date() - at.date()).days
    if 0 <= minutes < 3:
        return "только что"
    if 0 <= minutes < 60:
        return f"{minutes:.0f} мин. назад"
    if days in (0, 1):
        return f"{('сегодня', 'вчера')[days]} в {at:%H:%M}"
    year = "" if at.year == now.year else f" {at.year}"
    return f"{at.day} {MONTHS[at.month - 1]}{year}, {days} дн. назад"


def line(record, now=None, limit=180) -> str:
    """Строка памяти: «- вчера в 14:05: «возил кота к врачу»». Чужие слова подписаны."""
    who = talk_engine.who_said(record)
    mark = {"владелец": "", "услышано": ", услышано рядом, это говорил не он"}.get(who, f", {who}")
    text = " ".join(str(record.text).split())
    return f"- {when(record.created_at, now)}{mark}: «{text if len(text) <= limit else text[:limit].rstrip() + '…'}»"


def now_text(now=None) -> str:
    now = (now or datetime.now()).astimezone()
    return f"{WEEK[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} {now.year}, {now:%H:%M}"


def turns(rows, request, now=None):
    """Переписка репликами: [(кто, текст, когда)] → сообщения для модели. Новая реплика — последней."""
    now = (now or datetime.now()).astimezone()
    rows = list(rows)
    if rows and rows[-1][0] == "human" and " ".join(rows[-1][1].split()) == " ".join(str(request).split()):
        rows.pop()                  # новое сообщение уже в журнале: второй раз его не показываем
    talk, room, later = [], ROOM, now
    for role, text, stamp in reversed(rows[-TURNS:]):
        try:
            at = parse_iso(stamp).astimezone()
        except (AttributeError, TypeError, ValueError):
            break
        text = str(text or "").strip()
        text = text if len(text) <= 400 else text[:400].rstrip() + "…"
        room -= len(text)
        if later - at > SAME_TALK or room < 0:
            break
        later = at
        if text:
            talk.append({"role": "user" if role == "human" else "assistant", "content": text})
    talk.reverse()
    while talk and talk[0]["role"] != "user":
        talk.pop(0)
    out = []
    for turn in [*talk, {"role": "user", "content": str(request)}]:
        if out and out[-1]["role"] == turn["role"]:     # два сообщения подряд от одного — одно
            out[-1] = {**turn, "content": out[-1]["content"] + "\n" + turn["content"]}
        else:
            out.append(turn)
    return out


# Модель охотно обещает то, чего Сим не делает: «я поставил тебе будильник на 6 утра». Человек понадеется.
_THING = r"(?:будильник|напоминани|таймер)\w*"
_WILL = re.compile(rf"\b(?:поставлю|заведу|установлю|настрою|включу|создам)\b[^.!?]*\b{_THING}|\b(?:разбужу|позвоню|перезвоню|закажу)\b"
                   r"|\bнапомню\b(?!\s*[,:]|\s+(?:что|как|о\s+чем)\b)"
                   rf"|\bмогу\s+(?:\w+\s+)?(?:напомнить|разбудить|позвонить|заказать|поставить\s+(?:\w+\s+)?{_THING})", re.I)
_DID = re.compile(rf"\b(?:поставил|завел|установил|настроил|устроил|включил|создал)[аи]?\b[^.!?]*\b{_THING}"
                  rf"|\b{_THING}[^.!?]*\b(?:поставлен|установлен|заведен|создан|настроен|включен)[аоы]?\b", re.I)
# Удаляет только владелец, через «забудь» (core/cognition.py). Слова модели «удалил» — неправда.
_ERASED = re.compile(r"\b(?:удалил[аи]?|стер(?:л[аи])?|очистил[аи]?)\b[^.!?]*\b(?:памят|запис|воспоминан)|\b(?:удалю|сотру)\b"
                     r"|\b(?:памят|запис|воспоминан)\w*[^.!?]*\b(?:удален|стерт|очищен)[аоы]?\b"
                     r"|\bзабуду\b|\bя\s+(?:уже\s+|все\s+)?забыл[аи]?\b", re.I)
NOT_ERASED = "Сам я ничего не удалял. Скажи «забудь про …»: покажу записи и спрошу."
# «Я тебе об этом не говорил» вместо «ты мне об этом не говорил»: перепутал, кто кому рассказывает.
_MIXED = re.compile(r"\bя\s+тебе\b[^.!?]*\bне\s+(?:говорил|рассказывал|сообщал|упоминал)", re.I)


def _promises(sentence) -> bool:
    low = sentence.lower().replace("ё", "е")
    if _WILL.search(low):
        return True
    # «Будильник поставил?» — вопрос другу, «ты поставил будильник» — о нём. А «я тебе поставил» — выдумка.
    return bool(_DID.search(low)) and not sentence.rstrip().endswith("?") and not re.search(r"\bты\b", low)


def honest(text, about_him=False) -> str:
    """Без обещаний, которых Сим не выполнит, и без «я тебе не рассказывал». about_him — был вопрос, не просьба."""
    if about_him and _MIXED.search(text):
        return "Этого ты мне ещё не рассказывал."
    parts = re.findall(r"[^.!?…\n]*[.!?…]+\s*|[^.!?…\n]+\n*|\n+", text)
    if any(_ERASED.search(part.lower().replace("ё", "е")) for part in parts):
        return NOT_ERASED
    kept = [part for part in parts if not _promises(part) and not _MIXED.search(part)]
    return text if len(kept) == len(parts) else "".join(kept).strip() or "Понял."


GREETING = r"(?:привет(?:ствую)?|здравствуй(?:те)?|добр(?:ый|ое|ой)\s+(?:день|вечер|утро|ночи)|рад(?:а)?\s+(?:тебя|снова))"
_LABEL = r"^\W*(?:симбионт|твой ответ|ответ{name})\W{{0,3}}:[\s*]*"


def tidy(answer, request="", name="", about_him=False) -> str:
    """Ответ без подписи «Симбионт:», звёздочек, непрошеного приветствия и ложных обещаний. Код не трогает."""
    text = str(answer or "").strip()
    text = re.sub(_LABEL.format(name="|" + re.escape(name) if name else ""), "", text, count=1, flags=re.I)
    parts = re.split(r"(```.*?(?:```|\Z)|`[^`\n]+`)", text, flags=re.S)
    parts[::2] = [re.sub(r"\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*", r"\1", part) for part in parts[::2]]
    text = "".join(parts).strip()
    if text[:1] == "«" and text[-1:] == "»" and text.count("«") == 1:
        text = text[1:-1].strip()
    if not re.search(GREETING, str(request or ""), re.I):
        bare = re.sub(rf"^(?:(?:\w+,\s*)?{GREETING}\b[^.!?\n]*[.!?]+\s*)+", "", text, flags=re.I)
        text = bare if len(bare.split()) >= 2 else text
    return text.strip() if "```" in text else honest(text.strip(), about_him)
