def evaluate_claim(evidence):
    valid = [
        e for e in evidence
        if e.get("calibrated") is True and e.get("fresh") is True
        and e.get("value") in (True, False)
        and e.get("quality") in ("HIGH", "MEDIUM", "LOW")
        and e.get("upstream_id")
    ]

    if not valid:
        return "INVALID_ONLY" if evidence else "INSUFFICIENT_DATA"

    # Повторные записи от одного первичного источника
    # не считаются независимыми подтверждениями.
    roots = {}
    for item in valid:
        roots.setdefault(item["upstream_id"], set()).add(item["value"])

    if any(len(values) > 1 for values in roots.values()):
        return "INTERNAL_SOURCE_CONFLICT"

    independent = [
        (root, next(iter(values)))
        for root, values in roots.items()
    ]

    high = [
        (root, value) for root, value in independent
        if any(
            e["upstream_id"] == root and e["quality"] == "HIGH"
            for e in valid
        )
    ]

    high_values = {value for _, value in high}

    if len(high_values) > 1:
        return "CONFLICT"

    if len(high) >= 2:
        high_value = next(iter(high_values))
        lower_values = {
            value for root, value in independent
            if root not in {r for r, _ in high}
        }
        if any(value != high_value for value in lower_values):
            return "REVIEW_MIXED_QUALITY"
        return "SUPPORTED_NOT_PROVEN" if high_value else "REFUTED_NOT_PROVEN"

    if len(high) == 1:
        high_value = high[0][1]
        other_values = {
            value for root, value in independent
            if root != high[0][0]
        }
        if any(value != high_value for value in other_values):
            return "REVIEW_MIXED_QUALITY"
        return "INSUFFICIENT_INDEPENDENCE"

    return "INSUFFICIENT_HIGH_QUALITY_EVIDENCE"


def sensor(source, upstream, value, quality="HIGH",
           calibrated=True, fresh=True):
    return {
        "source_id": source,
        "upstream_id": upstream,
        "value": value,
        "quality": quality,
        "calibrated": calibrated,
        "fresh": fresh,
    }


cases = [
    (
        "A: два независимых качественных подтверждения",
        [sensor("s1", "root1", True), sensor("s2", "root2", True)],
        "SUPPORTED_NOT_PROVEN",
    ),
    (
        "B: две записи от одного первичного источника",
        [sensor("s1", "root1", True), sensor("s2", "root1", True)],
        "INSUFFICIENT_INDEPENDENCE",
    ),
    (
        "C: два независимых качественных источника противоречат",
        [sensor("s1", "root1", True), sensor("s2", "root2", False)],
        "CONFLICT",
    ),
    (
        "D: единственный датчик неисправен",
        [sensor("s1", "root1", True, calibrated=False)],
        "INVALID_ONLY",
    ),
    (
        "E: качественный источник и слабый источник противоречат",
        [sensor("s1", "root1", True),
         sensor("s2", "root2", False, quality="LOW")],
        "REVIEW_MIXED_QUALITY",
    ),
    (
        "F: данных нет",
        [],
        "INSUFFICIENT_DATA",
    ),
    (
        "G: данные устарели",
        [sensor("s1", "root1", True, fresh=False)],
        "INVALID_ONLY",
    ),
]

passed = 0

for name, evidence, expected in cases:
    actual = evaluate_claim(evidence)
    ok = actual == expected
    passed += int(ok)
    print(f"{'PASS' if ok else 'FAIL'} | {name}")
    print(f"  ожидалось: {expected} | получено: {actual}")

print(f"\nИТОГ: {passed}/{len(cases)}")
print("Оценка: проверка правил качества и независимости источников.")
print("Это не доказательство реальной точности или понимания.")
