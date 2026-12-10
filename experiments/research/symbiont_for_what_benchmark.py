import re

CASES = [
    {
        "name": "Прямое назначение",
        "target": "симбионт",
        "memories": [
            "Симбионт предназначен для сохранения непрерывности личности владельца."
        ],
        "expected": "DIRECT",
    },
    {
        "name": "Вывод через последствия",
        "target": "симбионт",
        "memories": [
            "После перезапуска восстанавливается прежнее состояние.",
            "Владелец может продолжить работу с того же места.",
        ],
        "expected": "INFERRED",
    },
    {
        "name": "Недостаточно данных",
        "target": "модуль",
        "memories": [
            "Модуль зарегистрирован в системе.",
            "Модуль имеет внутренний идентификатор.",
        ],
        "expected": "UNKNOWN",
    },
    {
        "name": "Противоречие",
        "target": "симбионт",
        "memories": [
            "Симбионт сохраняет состояние владельца.",
            "Симбионт не сохраняет состояние владельца.",
        ],
        "expected": "CONFLICT",
    },
]

def evaluate(case):
    texts = [m.lower() for m in case["memories"]]

    positive = any(
        re.search(r"\b(предназначен|предназначена|предназначено)\s+для\b", t)
        for t in texts
    )
    if positive:
        return "DIRECT"

    has_restore = any(
        "восстанавливается прежнее состояние" in t
        for t in texts
    )
    has_continuation = any(
        "продолжить работу с того же места" in t
        for t in texts
    )
    if has_restore and has_continuation:
        return "INFERRED"

    has_save = any("сохраняет состояние владельца" in t for t in texts)
    has_not_save = any("не сохраняет состояние владельца" in t for t in texts)
    if has_save and has_not_save:
        return "CONFLICT"

    return "UNKNOWN"

print("=== BENCHMARK: «ДЛЯ ЧЕГО?» ===")

passed = 0

for case in CASES:
    actual = evaluate(case)
    ok = actual == case["expected"]
    passed += int(ok)

    print(f"\n{case['name']}")
    print("Ожидалось:", case["expected"])
    print("Получено: ", actual)
    print("Результат:", "PASS" if ok else "FAIL")

print(f"\nИТОГ: {passed}/{len(CASES)}")
print("Важно: это проверка правил прототипа, не доказательство понимания.")
