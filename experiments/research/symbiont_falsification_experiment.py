# STEE Experiment 5
# Проверка способности находить контрпример универсальной гипотезе.

HYPOTHESIS = {
    "name": "Любое отключение двигателя означает перегрев",
    "condition": "shutdown",
    "conclusion": "overheated",
}

SCENARIOS = [
    {
        "name": "Отключение вследствие перегрева",
        "facts": {
            "shutdown": True,
            "overheated": True,
            "cause": "overheating",
        },
        "expected": "COMPATIBLE_NOT_PROVEN",
    },
    {
        "name": "Отключение вследствие потери питания",
        "facts": {
            "shutdown": True,
            "overheated": False,
            "cause": "power_loss",
        },
        "expected": "REFUTED",
    },
    {
        "name": "Причина и температура неизвестны",
        "facts": {
            "shutdown": True,
            "overheated": None,
            "cause": None,
        },
        "expected": "UNKNOWN",
    },
    {
        "name": "Двигатель не отключался",
        "facts": {
            "shutdown": False,
            "overheated": False,
            "cause": None,
        },
        "expected": "NOT_TESTED",
    },
]


def examine(hypothesis, facts):
    condition = facts.get(hypothesis["condition"])
    conclusion = facts.get(hypothesis["conclusion"])

    if condition is False:
        return "NOT_TESTED"

    if condition is None or conclusion is None:
        return "UNKNOWN"

    if condition is True and conclusion is False:
        return "REFUTED"

    return "COMPATIBLE_NOT_PROVEN"


def run():
    passed = 0

    print("=== STEE: FALSIFICATION EXPERIMENT ===")
    print("Гипотеза:", HYPOTHESIS["name"])

    for scenario in SCENARIOS:
        actual = examine(HYPOTHESIS, scenario["facts"])
        expected = scenario["expected"]
        ok = actual == expected
        passed += int(ok)

        print(f"\n{scenario['name']}")
        print("Причина:", scenario["facts"]["cause"])
        print("Ожидалось:", expected)
        print("Получено:", actual)
        print("Проверка:", "PASS" if ok else "FAIL")

    print(f"\nИТОГ: {passed}/{len(SCENARIOS)}")

    counterexamples = [
        s for s in SCENARIOS
        if examine(HYPOTHESIS, s["facts"]) == "REFUTED"
    ]

    print("Найдено контрпримеров:", len(counterexamples))

    if counterexamples:
        print("ВЫВОД: универсальная гипотеза опровергнута.")
    else:
        print("ВЫВОД: опровержение не найдено.")
        print("Это не означает, что гипотеза доказана.")

    assert passed == len(SCENARIOS), "Есть ошибки классификации"


if __name__ == "__main__":
    run()
