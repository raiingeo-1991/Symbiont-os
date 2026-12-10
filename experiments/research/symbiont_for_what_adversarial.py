from symbiont_for_what_benchmark import evaluate

tests = [
    {
        "name": "Другой объект в вопросе",
        "target": "модуль",
        "memories": ["Симбионт предназначен для сохранения непрерывности личности."],
        "expected": "UNKNOWN",
    },
    {
        "name": "Переформулированное назначение",
        "target": "симбионт",
        "memories": ["Симбионт нужен для сохранения непрерывности личности."],
        "expected": "DIRECT",
    },
    {
        "name": "Прямое утверждение и отрицание назначения",
        "target": "симбионт",
        "memories": [
            "Симбионт предназначен для сохранения непрерывности личности.",
            "Симбионт не предназначен для сохранения непрерывности личности.",
        ],
        "expected": "CONFLICT",
    },
    {
        "name": "Переформулированные последствия",
        "target": "симбионт",
        "memories": [
            "После перезапуска система возвращает прежнее состояние.",
            "Работу можно продолжить с сохранённого места.",
        ],
        "expected": "INFERRED",
    },
]

print("=== ADVERSARIAL TEST ===")
passed = 0

for test in tests:
    actual = evaluate(test)
    ok = actual == test["expected"]
    passed += int(ok)
    print(f"\n{test['name']}")
    print("Ожидалось:", test["expected"])
    print("Получено: ", actual)
    print("Результат:", "PASS" if ok else "FAIL")

print(f"\nИТОГ: {passed}/{len(tests)}")
