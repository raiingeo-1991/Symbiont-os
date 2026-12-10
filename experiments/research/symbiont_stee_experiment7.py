# STEE Experiment 7
# Корреляция, скрытый фактор и контролируемое сравнение.

def rate(events, total):
    return events / total if total else 0

def pct(value):
    return f"{value * 100:.1f}%"

def analyze(name, data):
    print(f"\n=== {name} ===")

    exposed = data["exposed"]
    control = data["control"]

    r1 = rate(exposed["shutdown"], exposed["total"])
    r0 = rate(control["shutdown"], control["total"])

    print("Отключения при перегреве:", pct(r1))
    print("Отключения без перегрева:", pct(r0))
    print("Общая разница:", pct(r1 - r0))

    differences = []

    for load in ("high", "low"):
        a = exposed[load]
        b = control[load]

        ra = rate(a["shutdown"], a["total"])
        rb = rate(b["shutdown"], b["total"])
        differences.append(ra - rb)

        print(f"\nНагрузка: {load}")
        print("Перегрев:", pct(ra))
        print("Контроль:", pct(rb))
        print("Разница:", pct(ra - rb))

    if all(abs(x) < 0.000001 for x in differences):
        print("\nВЫВОД: связь объясняется нагрузкой.")
        print("Причинный эффект перегрева не обнаружен.")
    elif all(x > 0 for x in differences):
        print("\nВЫВОД: эффект сохраняется внутри обеих групп нагрузки.")
        print("Это поддерживает причинную гипотезу в данном эксперименте.")
    else:
        print("\nВЫВОД: результат неоднозначен.")

# Синтетические данные, созданные для проверки метода.
# Это не реальные измерения двигателя.

confounded = {
    "exposed": {
        "total": 100, "shutdown": 50,
        "high": {"total": 80, "shutdown": 48},
        "low": {"total": 20, "shutdown": 2},
    },
    "control": {
        "total": 100, "shutdown": 20,
        "high": {"total": 20, "shutdown": 12},
        "low": {"total": 80, "shutdown": 8},
    },
}

controlled = {
    "exposed": {
        "total": 100, "shutdown": 50,
        "high": {"total": 50, "shutdown": 40},
        "low": {"total": 50, "shutdown": 10},
    },
    "control": {
        "total": 100, "shutdown": 30,
        "high": {"total": 50, "shutdown": 30},
        "low": {"total": 50, "shutdown": 0},
    },
}

analyze("Ситуация A: скрытая нагрузка", confounded)
analyze("Ситуация B: сопоставимые группы", controlled)

print("\nОГРАНИЧЕНИЕ:")
print("Синтетический тест проверяет логику анализа,")
print("но сам по себе не доказывает физическую причинность.")
