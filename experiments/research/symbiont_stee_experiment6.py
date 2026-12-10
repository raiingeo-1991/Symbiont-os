# STEE: controlled thought experiment
# Меняем одно условие и проверяем логические следствия.

def implication(antecedent, consequent):
    if antecedent is None or consequent is None:
        return "UNKNOWN"
    if antecedent and not consequent:
        return "REFUTED"
    if not antecedent:
        return "NOT_TESTED"
    return "COMPATIBLE_NOT_PROVEN"


SCENARIOS = [
    ("Перегрев есть, отключение есть", True, True),
    ("Перегрев есть, отключения нет", True, False),
    ("Перегрева нет, отключение есть", False, True),
    ("Нет перегрева и отключения", False, False),
]

print("=== STEE EXPERIMENT 6 ===")
print("Гипотеза A: перегрев всегда вызывает отключение")
print("Гипотеза B: любое отключение означает перегрев")

for name, overheated, shutdown in SCENARIOS:
    a = implication(overheated, shutdown)
    b = implication(shutdown, overheated)

    print(f"\n{name}")
    print("A:", a)
    print("B:", b)

print("\n=== ПРОВЕРКА ПРИЧИННОСТИ ===")

same_observation = {"overheated": True, "shutdown": True}

for cause in ("overheating", "power_failure", "unknown"):
    print(
        f"Наблюдение: {same_observation}; "
        f"предполагаемая причина: {cause}"
    )
    print("Логический результат:", implication(
        same_observation["overheated"],
        same_observation["shutdown"]
    ))

print("\nВЫВОД:")
print("Совпадение событий не устанавливает причину.")
print("Для доказательства причинности нужны дополнительные проверки.")
