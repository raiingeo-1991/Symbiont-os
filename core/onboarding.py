"""Знакомство Сима с владельцем — разговор, а не анкета.

Сим задаёт вопрос, коротко откликается на ответ, любой вопрос можно
пропустить. В конце показывает, что понял, и сохраняет только после «да».
Ввод и вывод передаются снаружи (ask/say), поэтому разговор проверяется
тестами без терминала.
"""

import re

from core import empathy
from core.owner_profile import (
    ADULT_AGE, FIELD_LABELS, LENGTH_LABELS, TONE_LABELS,
)

SKIP_WORDS = {"", "пропустить", "пропуск", "дальше", "-", "skip"}
STOP_WORDS = {"стоп", "хватит", "выход", "позже", "stop"}
YES_WORDS = {"да", "верно", "всё верно", "все верно", "сохранить", "ок", "ok", "yes", "д"}
NO_WORDS = {"нет", "не сохранять", "no", "н"}
MAX_ANSWER = 400


def extract_name(text):
    """«меня зовут Алекс» → «Алекс»: в профиль идёт имя, а не вся фраза."""
    value = _clean(text).strip(" .,!?")
    match = re.match(r"^(?:привет[,!]?\s+)?(?:меня\s+)?(?:зовут|завут|звать|зовите)\s+(?:меня\s+)?(.+)$",
                     value, re.IGNORECASE)
    if match:
        value = match.group(1)
    else:
        match = re.match(r"^я\s*[—-]?\s+(.+)$", value, re.IGNORECASE)
        if match:
            value = match.group(1)
    value = value.strip(" .,!?")
    words = value.split()
    if 1 <= len(words) <= 3:
        return " ".join(word[:1].upper() + word[1:] for word in words)
    return value


class Stop(Exception):
    """Владелец решил закончить знакомство сейчас."""


class Emergency(Exception):
    """CD-09, Закон ст. 11: в ответе беда — знакомство подождёт."""


def _clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _first_words(text, limit=60):
    text = _clean(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class Onboarding:
    """Один проход знакомства. run() возвращает итог для журнала и тестов."""

    def __init__(self, owner, ask, say, sim_name="Сим", apply_style=None):
        self.owner = owner
        self.ask_raw = ask
        self.say = say
        self.sim_name = sim_name or "Сим"
        self.apply_style = apply_style
        self.answers = {}
        self.skipped = []

    # ------------------------------------------------------------ helpers

    def _current(self, key):
        """Текущий ответ: данный в этом разговоре, иначе сохранённый раньше."""
        if not key:
            return None
        if key in self.answers:
            value = self.answers[key]
            if key == "answer_length":
                return LENGTH_LABELS.get(value, str(value))
            if key == "tone":
                return TONE_LABELS.get(value, str(value))
            return str(value)
        return self.owner.display(key)

    def _ask(self, question, key=None):
        current = self._current(key)
        hint = f" (сейчас: {_first_words(current, 40)}; Enter — оставить)" if current else ""
        raw = _clean(self.ask_raw(question + hint))
        low = raw.lower()
        kind = empathy.detect_emergency(raw)
        if kind:
            self.say(empathy.emergency_reply(kind))
            raise Emergency(kind)
        if low in STOP_WORDS:
            raise Stop()
        if low in SKIP_WORDS:
            return None
        return raw[:MAX_ANSWER]

    def _choice(self, question, options, key):
        """options: {"1": value, ...}; принимает номер или слово."""
        for _ in range(2):
            raw = self._ask(question, key)
            if raw is None:
                return None
            low = raw.lower()
            if low in options:
                return options[low]
            for value, words in self._choice_words(key).items():
                if any(word in low for word in words):
                    return value
            self.say("Не понял ответ. Напиши номер варианта или пропусти.")
        return None

    @staticmethod
    def _choice_words(key):
        if key == "answer_length":
            return {"short": ("корот", "кратк"), "detailed": ("подроб", "развёрн", "развернут"),
                    "any": ("ситуац", "по-раз", "как пойдёт", "как пойдет")}
        if key == "tone":
            return {"warm": ("тепл", "дружес", "мягк"), "business": ("делов", "строг", "сух")}
        return {}

    def _remember(self, key, value):
        if value is None:
            if self.owner.get(key) is None and key not in self.answers and key not in self.skipped:
                self.skipped.append(key)
            return
        self.answers[key] = value

    # ------------------------------------------------------------ questions

    def _q_name(self):
        name = self._ask("Как тебя зовут?", "name")
        if name:
            name = extract_name(name) or name
        self._remember("name", name)
        known = name or self.owner.get("name")
        self.say(f"Приятно познакомиться, {known}." if known else "Хорошо, имя можно сказать потом.")

    def _q_address(self):
        value = self._ask("Как мне к тебе обращаться? Например: по имени, на «ты», на «вы» — "
                          "или как тебе удобно.", "address")
        self._remember("address", value)
        if value:
            low = value.lower().replace("«", "").replace("»", "")
            if re.search(r"\bна\s+ты\b", low):
                self.say("Хорошо, будем на «ты».")
            elif re.search(r"\bна\s+вы\b", low):
                self.say("Хорошо, буду обращаться на «вы».")
            else:
                self.say(f"Хорошо, буду обращаться так: {value}.")

    def _q_age(self):
        question = ("Сколько тебе лет? Спрашиваю не из любопытства: по Закону (статья 10) "
                    "от возраста зависят права и защита.")
        for _ in range(2):
            raw = self._ask(question, "age")
            if raw is None:
                self._remember("age", None)
                return
            match = re.search(r"\d{1,3}", raw)
            if match and 1 <= int(match.group()) <= 120:
                age = int(match.group())
                self._remember("age", age)
                if age < ADULT_AGE:
                    self.say("Спасибо. По Закону для владельца младше 18 лет нужен опекун — "
                             "мама или папа. Такой режим ещё не готов, поэтому попроси "
                             "взрослого из семьи помочь с настройкой.")
                else:
                    self.say("Спасибо.")
                return
            self.say("Напиши возраст числом, например 35, или пропусти.")
        self._remember("age", None)

    def _q_open(self, key, question, reply):
        value = self._ask(question, key)
        self._remember(key, value)
        if value:
            self.say(reply.format(short=_first_words(value)))

    def _q_style(self):
        length = self._choice("Как мне отвечать: 1 — коротко, 2 — подробно, 3 — по ситуации?",
                              {"1": "short", "2": "detailed", "3": "any"}, "answer_length")
        self._remember("answer_length", length)
        tone = self._choice("И каким тоном: 1 — тепло, 2 — по-деловому?",
                            {"1": "warm", "2": "business"}, "tone")
        self._remember("tone", tone)
        parts = [LENGTH_LABELS.get(length), TONE_LABELS.get(tone)]
        parts = [p for p in parts if p]
        if parts:
            self.say("Понял: " + ", ".join(parts) + ".")

    # ------------------------------------------------------------ flow

    QUESTIONS = (
        ("occupation", "Чем ты занимаешься? Работа, учёба, своё дело — расскажи, как считаешь нужным.",
         "Понял: {short}."),
        ("routine", "Какой у тебя обычно распорядок? Когда работаешь, когда отдыхаешь?",
         "Учту, когда буду что-то предлагать."),
        ("help_with", "С чем мне помогать в первую очередь?",
         "Хорошо, это будет главным."),
    )
    LATER_QUESTIONS = (
        ("disturb", "Когда тебе можно писать первым, а когда лучше не беспокоить?",
         "Запомнил. Сам первым я пишу, только если ты включишь проактивность."),
        ("values", "Что для тебя важно — в жизни или в работе? Чтобы я понимал, на что опираться.",
         "Спасибо, что сказал."),
        ("forbidden", "Есть ли что-то, чего мне делать нельзя — никогда?",
         "Понял. Это для меня граница."),
        ("about", "Хочешь рассказать о себе что-то ещё?",
         "Спасибо, запомню."),
    )

    def _all_steps(self):
        steps = [("name", self._q_name), ("address", self._q_address), ("age", self._q_age)]
        for key, question, reply in self.QUESTIONS:
            steps.append((key, lambda k=key, q=question, r=reply: self._q_open(k, q, r)))
        steps.append(("answer_length", self._q_style))
        for key, question, reply in self.LATER_QUESTIONS:
            steps.append((key, lambda k=key, q=question, r=reply: self._q_open(k, q, r)))
        return steps

    def _summary(self):
        merged = dict(self.owner.fields())
        merged.update(self.answers)
        lines = []
        for key in FIELD_LABELS:
            if key in merged and merged[key] not in (None, ""):
                value = merged[key]
                if key == "answer_length":
                    value = LENGTH_LABELS.get(value, value)
                elif key == "tone":
                    value = TONE_LABELS.get(value, value)
                lines.append((key, FIELD_LABELS[key], value))
        return lines

    def run(self):
        returning = self.owner.is_onboarded()
        if returning:
            self.say("Давай обновим, что я о тебе знаю. Enter оставляет прежний ответ, "
                     "«стоп» — закончить без сохранения.")
        else:
            self.say(f"Привет! Я {self.sim_name}. Давай познакомимся — так я буду лучше тебя "
                     f"понимать. Это минуты три. Любой вопрос можно пропустить: нажми Enter "
                     f"или напиши «пропустить». Закончить в любой момент — «стоп».")
        steps = self._all_steps()
        step_for = dict(steps)
        step_for["tone"] = self._q_style
        try:
            for _, step in steps:
                step()
            while True:
                lines = self._summary()
                if not lines:
                    self.say("Ты ничего не рассказал — и это нормально. Познакомимся, когда "
                             "захочешь: команда «знакомство».")
                    return {"saved": False, "reason": "empty", "skipped": self.skipped}
                self.say("Вот что я понял:")
                for number, (_, label, value) in enumerate(lines, 1):
                    self.say(f"  {number}. {label}: {value}")
                raw = _clean(self.ask_raw("Всё верно? «да» — сохранить, номер — исправить пункт, "
                                          "«нет» — ничего не сохранять.")).lower()
                if raw in YES_WORDS:
                    break
                if raw in NO_WORDS or raw in STOP_WORDS:
                    raise Stop()
                if raw.isdecimal() and 1 <= int(raw) <= len(lines):
                    key = lines[int(raw) - 1][0]
                    step_for[key]()
                    continue
                self.say("Напиши «да», номер пункта или «нет».")
        except Stop:
            self.say("Хорошо, продолжим в другой раз. Я ничего не сохранил.")
            return {"saved": False, "reason": "stopped", "skipped": self.skipped}
        except Emergency:
            self.say("Знакомство подождёт. Я ничего не сохранил — вернёмся к нему, когда захочешь.")
            return {"saved": False, "reason": "emergency", "skipped": self.skipped}

        changed = self.owner.update(self.answers, source="owner_onboarding", complete=True)
        if self.apply_style is not None:
            try:
                self.apply_style(self.owner.get("answer_length"), self.owner.get("tone"))
            except Exception:
                pass
        name = self.owner.get("name")
        thanks = f"Спасибо, {name}." if name else "Спасибо."
        self.say(f"{thanks} Я запомнил. Посмотреть или поправить — «обо мне», "
                 f"пройти знакомство заново — «знакомство».")
        return {"saved": True, "changed": changed, "skipped": self.skipped}


def style_for(answer_length, tone):
    """Перевести ответы владельца в стиль профиля Сима (AgentProfile.STYLES)."""
    if answer_length == "short":
        return "short"
    if tone == "business":
        return "direct"
    if tone == "warm" or answer_length in ("detailed", "any"):
        return "warm"
    return None
