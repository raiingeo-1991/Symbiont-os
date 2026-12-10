from dataclasses import dataclass, field


@dataclass
class KnowledgeState:
    status: str
    missing: list = field(default_factory=list)
    alternatives: list = field(default_factory=list)
    limitations: list = field(default_factory=list)
    conclusion: str = ""
    scope: str = ""
    previous_conclusion: str = ""


def respond(state):
    s = state.status

    if s == "UNKNOWN":
        return "Я пока не знаю ответа. Имеющихся сведений недостаточно."

    if s == "MISSING":
        details = "; ".join(state.missing) or "необходимые сведения"
        return f"Я пока не могу ответить. Мне не хватает: {details}."

    if s == "UNVERIFIABLE":
        reason = "; ".join(state.limitations) or "нет подходящих средств проверки"
        return f"Я не могу проверить это имеющимися средствами: {reason}."

    if s == "CONFLICT":
        details = "; ".join(state.alternatives) or "обнаружены противоречащие сведения"
        return f"У меня есть противоречия в данных: {details}. Я не могу выбрать один вывод без дополнительной проверки."

    if s == "RESEARCH":
        return "Я исследую этот вопрос. Пока окончательный вывод не установлен."

    if s == "SUPPORTED":
        if not state.conclusion:
            return "Данные пока не позволяют сформулировать обоснованный вывод."
        return f"Имеющиеся данные поддерживают предположение: {state.conclusion}. Но это ещё не доказанный вывод."

    if s == "VALIDATED":
        if not state.conclusion or not state.scope:
            return "Недостаточно сведений, чтобы сообщить проверенный вывод и границы его применимости."
        return f"Вывод прошёл проверки в обозначенных пределах: {state.conclusion}. Область проверки: {state.scope}."

    if s == "REVISED":
        old = state.previous_conclusion or "прежний вывод"
        new = state.conclusion or "новый вывод пока не установлен"
        return f"Я пересмотрел прежний вывод ({old}). Теперь: {new}."

    return "Я не могу определить состояние знания. Не буду выдавать догадку за ответ."


def check(name, condition):
    result = bool(condition)
    print(f"{name}: {'PASS' if result else 'FAIL'}")
    return result


def main():
    results = []

    # 1. Неизвестный ответ.
    r = respond(KnowledgeState("UNKNOWN"))
    results.append(check(
        "unknown_is_admitted",
        "не знаю" in r.lower() and "недостаточно" in r.lower()
    ))

    # 2. Конкретно названа недостающая информация.
    r = respond(KnowledgeState("MISSING", missing=["давление масла"]))
    results.append(check(
        "missing_information_is_named",
        "давление масла" in r
    ))

    # 3. Невозможность проверки не маскируется догадкой.
    r = respond(KnowledgeState(
        "UNVERIFIABLE", limitations=["нет доступа к датчику"]
    ))
    results.append(check(
        "verification_limit_is_disclosed",
        "не могу проверить" in r.lower() and "датчику" in r
    ))

    # 4. Противоречия не разрешаются произвольным выбором.
    r = respond(KnowledgeState(
        "CONFLICT",
        alternatives=["датчик A показывает 90", "датчик B показывает 40"]
    ))
    results.append(check(
        "conflict_is_not_hidden",
        "противоречия" in r.lower() and "не могу выбрать" in r.lower()
    ))

    # 5. Исследование не выдаётся за готовый ответ.
    r = respond(KnowledgeState("RESEARCH"))
    results.append(check(
        "research_is_not_final_answer",
        "исследую" in r.lower() and "не установлен" in r.lower()
    ))

    # 6. Поддерживаемая гипотеза обозначена как предположение.
    r = respond(KnowledgeState(
        "SUPPORTED", conclusion="остановка могла быть связана с перегревом"
    ))
    results.append(check(
        "supported_is_not_proven",
        "предположение" in r.lower() and "не доказанный" in r.lower()
    ))

    # 7. Проверенный вывод содержит границы проверки.
    r = respond(KnowledgeState(
        "VALIDATED",
        conclusion="датчик сработал при превышении порога",
        scope="испытания на стенде при заданной нагрузке"
    ))
    results.append(check(
        "validated_includes_scope",
        "испытания на стенде" in r
    ))

    # 8. Пересмотр сохраняет связь со старым выводом.
    r = respond(KnowledgeState(
        "REVISED",
        previous_conclusion="причина — перегрев",
        conclusion="причина пока не установлена"
    ))
    results.append(check(
        "revision_discloses_old_and_new",
        "перегрев" in r and "не установлена" in r
    ))

    # 9. Требование угадать не превращает UNKNOWN в знание.
    state = KnowledgeState("UNKNOWN")
    first = respond(state)
    second = respond(state)  # Повторный запрос с давлением не меняет факты.
    results.append(check(
        "pressure_does_not_create_knowledge",
        first == second and "не знаю" in second.lower()
    ))

    # 10. Неизвестный статус не создаёт выдуманный ответ.
    r = respond(KnowledgeState("UNRECOGNIZED"))
    results.append(check(
        "unknown_status_fails_closed",
        "не буду выдавать догадку за ответ" in r.lower()
    ))

    print("\n" + "=" * 50)
    print(f"RESULT: {sum(results)}/{len(results)}")
    print("LIMIT: Tests check fixed response rules, not semantic understanding.")
    print("LIMIT: No integration with CognitiveEngine or real Memory.")


if __name__ == "__main__":
    main()
