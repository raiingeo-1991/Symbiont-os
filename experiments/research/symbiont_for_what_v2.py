import re

PURPOSE = re.compile(
    r"\b(предназначен|предназначена|предназначено|нужен|нужна|нужно|служит)\s+для\s+(.+)",
    re.I
)

def target_present(text, target):
    stems = {
        "симбионт": r"симбионт\w*",
        "модуль": r"модул\w*",
        "память": r"памят\w*",
    }
    pattern = stems.get(target.lower(), re.escape(target.lower()) + r"\w*")
    return re.search(r"\b" + pattern + r"\b", text.lower()) is not None

def evaluate(case):
    positive = set()
    negative = set()

    for memory in case["memories"]:
        text = memory.lower()

        # Учитываем только сведения об объекте вопроса.
        if not target_present(text, case["target"]):
            continue

        for match in PURPOSE.finditer(text):
            purpose = match.group(2).strip(" .,!?:;")
            purpose = re.sub(r"\s+", " ", purpose)

            prefix = text[:match.start()].rstrip()
            is_negative = prefix.endswith("не")

            if is_negative:
                negative.add(purpose)
            else:
                positive.add(purpose)

    if positive & negative:
        return "CONFLICT"

    if positive:
        return "DIRECT"

    return "UNKNOWN"


TESTS = [
    ("Прямое назначение", "симбионт",
     ["Симбионт предназначен для сохранения непрерывности личности."],
     "DIRECT"),

    ("Другой объект", "модуль",
     ["Симбионт предназначен для сохранения непрерывности личности."],
     "UNKNOWN"),

    ("Переформулировка", "симбионт",
     ["Симбионт нужен для сохранения непрерывности личности."],
     "DIRECT"),

    ("Противоречие", "симбионт",
     ["Симбионт предназначен для сохранения непрерывности личности.",
      "Симбионт не предназначен для сохранения непрерывности личности."],
     "CONFLICT"),

    ("Недостаточно данных", "модуль",
     ["Модуль зарегистрирован в системе.",
      "Модуль имеет внутренний идентификатор."],
     "UNKNOWN"),
]

if __name__ == "__main__":
    passed = 0
    print("=== SYMBIONT PURPOSE ENGINE V2 ===")

    for name, target, memories, expected in TESTS:
        actual = evaluate({
            "target": target,
            "memories": memories
        })
        ok = actual == expected
        passed += int(ok)
        print(f"\n{name}: {'PASS' if ok else 'FAIL'}")
        print(f"Ожидалось: {expected} | Получено: {actual}")

    print(f"\nИТОГ: {passed}/{len(TESTS)}")
    print("Косвенные выводы пока не реализованы.")
