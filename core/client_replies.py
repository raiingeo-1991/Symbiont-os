"""Ответы клиентам сервиса (Закон, статья 18: мандат client_replies).

Только факты из утверждённых правил сервиса: цена, языки, как платить, сроки.
Без языковой модели и без обещаний сверх правил. Вопрос, которого здесь нет, —
не ответ «от себя», а подсказка, как оформить заказ (решает владелец).
"""

from __future__ import annotations

import re

INTENTS = {
    "price": ("цен", "стоим", "сколько стоит", "стоит", "price", "cost", "how much", "cena", "ile kosztuje",
              "koszt", "fiyat", "ücret", "qiymət", "neçəyə", "ფას", "რა ღირს"),
    "languages": ("язык", "language", "język", "jezyk", "dil", "ენ"),
    "payment": ("оплат", "платить", "заплат", "payment", "pay", "płat", "zapłac", "przelew", "blik",
                "ödeme", "ödəniş", "გადახდ"),
    "timing": ("срок", "как долго", "сколько времени", "когда будет", "how long", "when", "ile czasu",
               "kiedy", "ne zaman", "nə vaxt", "როდის"),
}
PL_HINT = re.compile(r"\b(ile|cena|kiedy|jak|płat|zapłac|języ|przelew|czy)\b|[ąęłńśźż]", re.IGNORECASE)
EN_HINT = re.compile(r"\b(how|what|price|when|pay|language|the|is|do)\b", re.IGNORECASE)
NUMBER = re.compile(r"(\d[\d\s]{0,8})")


def intents(text):
    low = str(text or "").lower()
    return [name for name, words in INTENTS.items() if any(w in low for w in words)]


def language(text):
    t = str(text or "")
    if PL_HINT.search(t):
        return "pl"
    if EN_HINT.search(t) and not re.search(r"[а-яё]", t, re.IGNORECASE):
        return "en"
    return "ru"


def _chars_asked(text):
    match = NUMBER.search(str(text or ""))
    if not match:
        return None
    try:
        n = int(re.sub(r"\s", "", match.group(1)))
    except ValueError:
        return None
    return n if 1 <= n <= 1_000_000 else None


T = {
    "ru": {
        "rates": "Цена: {per} за 1000 символов, минимум {min}. Короткие тексты до {auto} символов "
                 "переводятся машиной со скидкой {disc}% ({machine_notice}).",
        "quote": "{n} символов: {checked} с проверкой человеком.",
        "quote_machine": " Машинный перевод без проверки: {machine}.",
        "too_long": "{n} символов — больше предела {max}; разделите текст на части.",
        "languages": "Языки: {langs}. Заказ: первая строка — пара языков, например «ka pl», дальше текст.",
        "payment": "Как оплатить: {how}\nПосле оплаты отправьте: /paid <номер заказа> <номер платежа>. "
                   "Оплату проверяет владелец, после этого придёт перевод.",
        "timing": "Короткие тексты до {auto} символов готовы сразу. Длинные проверяет человек — срок "
                  "зависит от объёма. Перевод приходит после подтверждения оплаты.",
        "help": "Чтобы заказать перевод, напишите пару языков и текст, например:\nka pl\nგამარჯობა…\n"
                "Можно спросить о цене, языках, оплате и сроках.",
    },
    "pl": {
        "rates": "Cena: {per} za 1000 znaków, minimum {min}. Krótkie teksty do {auto} znaków tłumaczy "
                 "maszyna ze zniżką {disc}% ({machine_notice}).",
        "quote": "{n} znaków: {checked} ze sprawdzeniem przez człowieka.",
        "quote_machine": " Tłumaczenie maszynowe bez sprawdzenia: {machine}.",
        "too_long": "{n} znaków — więcej niż limit {max}; proszę podzielić tekst.",
        "languages": "Języki: {langs}. Zamówienie: w pierwszej linii para języków, np. «ka pl», dalej tekst.",
        "payment": "Jak zapłacić: {how}\nPo zapłacie wyślij: /paid <numer zamówienia> <numer płatności>. "
                   "Płatność sprawdza właściciel, potem przyjdzie tłumaczenie.",
        "timing": "Krótkie teksty do {auto} znaków są gotowe od razu. Dłuższe sprawdza człowiek — czas "
                  "zależy od objętości. Tłumaczenie przychodzi po potwierdzeniu płatności.",
        "help": "Aby zamówić tłumaczenie, napisz parę języków i tekst, np.:\nka pl\nგამარჯობა…\n"
                "Możesz zapytać o cenę, języki, płatność i terminy.",
    },
    "en": {
        "rates": "Price: {per} per 1000 characters, minimum {min}. Short texts up to {auto} characters are "
                 "machine-translated with a {disc}% discount ({machine_notice}).",
        "quote": "{n} characters: {checked} with human review.",
        "quote_machine": " Machine translation without review: {machine}.",
        "too_long": "{n} characters is over the {max} limit; please split the text.",
        "languages": "Languages: {langs}. To order: first line is the language pair, e.g. \"ka pl\", then the text.",
        "payment": "How to pay: {how}\nAfter paying send: /paid <order number> <payment number>. "
                   "The owner checks the payment, then the translation arrives.",
        "timing": "Short texts up to {auto} characters are ready at once. Longer ones are reviewed by a person — "
                  "time depends on length. The translation arrives after the payment is confirmed.",
        "help": "To order a translation, send the language pair and the text, e.g.:\nka pl\nგამარჯობა…\n"
                "You can ask about price, languages, payment and timing.",
    },
}


def help_text(text=""):
    return T[language(text)]["help"]


def answer(text, rules_obj, fmt_amount):
    """Ответ из правил или None, если вопрос не о цене, языках, оплате, сроках."""
    found = intents(text)
    if not found:
        return None
    rules = rules_obj.get()
    t = T[language(text)]
    lines = []
    auto = rules["autonomous_max_chars"] if rules.get("autonomous") else 0
    if "price" in found:
        n = _chars_asked(text)
        if n is not None and n > rules["max_order_chars"]:
            lines.append(t["too_long"].format(n=n, max=rules["max_order_chars"]))
        elif n is not None:
            line = t["quote"].format(n=n, checked=fmt_amount(rules_obj.price_cents(n, machine=False),
                                                              rules["currency"]))
            if auto and n <= auto:
                line += t["quote_machine"].format(machine=fmt_amount(rules_obj.price_cents(n, machine=True),
                                                                     rules["currency"]))
            lines.append(line)
        else:
            lines.append(t["rates"].format(
                per=fmt_amount(rules["price_per_1000_chars_cents"], rules["currency"]),
                min=fmt_amount(rules["price_min_cents"], rules["currency"]),
                auto=auto, disc=rules["machine_discount_percent"],
                machine_notice=rules["machine_notice"]))
    if "languages" in found:
        lines.append(t["languages"].format(langs=", ".join(rules["languages"])))
    if "payment" in found:
        lines.append(t["payment"].format(how=rules["payment_instructions"]))
    if "timing" in found:
        lines.append(t["timing"].format(auto=auto))
    return "\n\n".join(lines)
