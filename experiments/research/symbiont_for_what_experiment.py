import re

memories = [
    "После перезапуска Симбионт восстанавливает прежнее состояние и продолжает взаимодействие с владельцем.",
    "Симбионт сохраняет историю событий, чтобы не терять контекст.",
    "Тело обеспечивает взаимодействие Симбионта с физическим миром.",
    "Память помогает восстановить ход предыдущей работы.",
]

subjects = {
    "симбионт": r"\bсимбионт\b",
    "тело": r"\bтело\b",
    "память": r"\bпамять\b",
}

def find_purpose(target, records):
    pattern = subjects.get(target)

    if pattern is None:
        return None

    matches = []

    for sentence in records:
        # Ищем название объекта в именительном падеже,
        # за которым следует слово-действие.
        match = re.search(pattern + r"\s+([а-яё]+)", sentence.lower())

        if match:
            matches.append(sentence)

    return matches

tests = [
    ("Симбионт", "симбионт", 2),
    ("Тело", "тело", 1),
    ("Память", "память", 1),
    ("Неизвестный модуль", "неизвестный", 0),
]

for label, target, expected in tests:
    result = find_purpose(target, memories)
    count = len(result or [])

    print(f"\nОбъект: {label}")
    print(f"Найдено: {count} | Ожидалось: {expected}")

    for item in result or []:
        print("•", item)

    print("ТЕСТ:", "PASS" if count == expected else "FAIL")
