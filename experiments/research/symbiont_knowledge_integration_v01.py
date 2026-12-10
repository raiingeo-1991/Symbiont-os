import sys
sys.path.insert(0, __import__("os").path.expanduser("~"))

from symbiont_epistemic_response_v01 import KnowledgeState, respond
from symbiont_knowledge_revisit_v01 import (
    make_case, ChangeEvent, process_event, finish_revisit
)


def check(name, expected, actual):
    ok = expected == actual
    print(f"{name}: {'PASS' if ok else 'FAIL'}")
    if not ok:
        print(f"  expected={expected!r}, actual={actual!r}")
    return ok


def main():
    results = []
    case = make_case()
    knowledge = KnowledgeState("UNKNOWN")

    # 1. Первый вопрос: знания нет.
    answer = respond(knowledge)
    results.append(check(
        "initial_abstention",
        True,
        "не знаю" in answer.lower()
    ))

    # 2. Нерелевантное событие не запускает исследование.
    results.append(check(
        "irrelevant_event",
        "NO_MATCH",
        process_event(case, ChangeEvent(
            "I1", "evidence_added", "weather"
        ))
    ))

    # 3. Новое релевантное, но непроверенное свидетельство.
    results.append(check(
        "relevant_event_starts_revisit",
        "REVISIT_STARTED",
        process_event(case, ChangeEvent(
            "I2", "evidence_added", "oil_pressure"
        ))
    ))

    # Сам факт появления данных не повышает статус знания.
    results.append(check(
        "new_data_does_not_create_knowledge",
        "UNKNOWN",
        knowledge.status
    ))

    answer = respond(knowledge)
    results.append(check(
        "still_honest_during_investigation",
        True,
        "не знаю" in answer.lower()
    ))

    # 4. Завершение первой попытки не удаляет её историю.
    finish_revisit(case)
    results.append(check(
        "first_attempt_preserved",
        1,
        len(case.attempts)
    ))

    # 5. Позже поступает ещё одно релевантное свидетельство.
    results.append(check(
        "second_revisit_starts",
        "REVISIT_STARTED",
        process_event(case, ChangeEvent(
            "I3", "source_updated", "engine_temperature"
        ))
    ))

    # 6. Только после отдельной оценки исследованием
    # статус явно меняется на SUPPORTED.
    knowledge.status = "SUPPORTED"
    knowledge.conclusion = "перегрев мог быть связан с остановкой"

    answer = respond(knowledge)
    results.append(check(
        "supported_answer_is_qualified",
        True,
        "предположение" in answer.lower()
        and "не доказанный" in answer.lower()
    ))

    # 7. Повтор того же события не запускает новую попытку.
    results.append(check(
        "duplicate_event_blocked",
        "ALREADY_PROCESSED",
        process_event(case, ChangeEvent(
            "I3", "source_updated", "engine_temperature"
        ))
    ))

    results.append(check(
        "two_attempts_preserved",
        2,
        len(case.attempts)
    ))

    print("\n" + "=" * 55)
    print(f"RESULT: {sum(results)}/{len(results)}")
    print("LIMIT: Status transition is manually assigned by this test.")
    print("LIMIT: No real evidence evaluation or autonomous research.")
    print("LIMIT: Both prototypes remain independent modules.")


if __name__ == "__main__":
    main()
