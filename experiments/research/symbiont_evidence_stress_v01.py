import sys
import os

sys.path.insert(0, os.path.expanduser("~"))

from symbiont_evidence_evaluator_v01 import (
    Hypothesis, ev, evaluate
)


def run(name, expected, actual, explanation):
    passed = expected == actual
    print(f"\n{name}: {'PASS' if passed else 'FAIL'}")
    print(f"  expected: {expected}")
    print(f"  actual:   {actual}")
    print(f"  issue:    {explanation}")
    return passed


def main():
    results = []

    h = Hypothesis("Двигатель остановился из-за перегрева")

    # 1. Ложное содержание, но все метаданные доверенные.
    result = evaluate(h, [
        ev("SUPPORT", "S1"),
        ev("SUPPORT", "S2")
    ])
    results.append(run(
        "false_content_with_trusted_flags",
        "UNKNOWN",
        result["status"],
        "Evaluator cannot inspect whether the evidence content is true."
    ))

    # 2. Два источника распространяют одну ошибку,
    # но общий первоисточник не указан.
    result = evaluate(h, [
        ev("SUPPORT", "S1", "ROOT_A"),
        ev("SUPPORT", "S2", "ROOT_B")
    ])
    results.append(run(
        "copied_error_unknown_origin",
        "UNKNOWN",
        result["status"],
        "Different root IDs do not prove independent origins."
    ))

    # 3. Два утверждения о разных объектах,
    # но evaluator не имеет поля subject/entity.
    result = evaluate(h, [
        ev("SUPPORT", "S1"),
        ev("SUPPORT", "S2")
    ])
    results.append(run(
        "different_objects_same_claim_label",
        "UNKNOWN",
        result["status"],
        "Evidence records do not identify the observed object."
    ))

    # 4. Универсальная гипотеза и контрпример,
    # который может относиться к другому объекту или условиям.
    universal = Hypothesis(
        "Любая остановка двигателя вызвана перегревом",
        quantifier="ALL"
    )
    result = evaluate(universal, [
        ev("COUNTEREXAMPLE", "S1")
    ])
    results.append(run(
        "universal_claim_wrong_scope",
        "UNKNOWN",
        result["status"],
        "A counterexample must match the hypothesis scope."
    ))

    # 5. Причинная гипотеза: evaluator воздерживается.
    causal = Hypothesis(
        "Перегрев вызывает остановку двигателя",
        causal=True
    )
    result = evaluate(causal, [
        ev("SUPPORT", "S1"),
        ev("SUPPORT", "S2")
    ])
    results.append(run(
        "causality_not_inferred",
        "UNKNOWN",
        result["status"],
        "Safe abstention, but no causal investigation is performed."
    ))

    # 6. Противоречащие измерения с разными временными отметками.
    # В v0.1 времени вообще нет.
    result = evaluate(h, [
        ev("SUPPORT", "S1"),
        ev("COUNTEREXAMPLE", "S2")
    ])
    results.append(run(
        "temporal_conflict",
        "CONFLICT",
        result["status"],
        "Conflict is detected, but timestamps and freshness are ignored."
    ))

    # 7. Полное отсутствие данных не является опровержением.
    result = evaluate(universal, [])
    results.append(run(
        "absence_is_not_refutation",
        "UNKNOWN",
        result["status"],
        "No evidence must not be interpreted as counterevidence."
    ))

    print("\n" + "=" * 55)
    print(f"RESULT: {sum(results)}/{len(results)}")
    print("A FAIL means the current evaluator violates the test expectation.")
    print("A PASS does not prove that the underlying capability exists.")
    print("This is a diagnostic test, not a corrected evaluator.")


if __name__ == "__main__":
    main()
