def evaluate_provenance(evidence):
    if not evidence:
        return "INSUFFICIENT_DATA"

    required = ("source_id", "upstream_id", "value", "quality",
                "calibrated", "fresh")

    for e in evidence:
        if any(k not in e for k in required):
            return "MALFORMED_EVIDENCE"
        if not e["source_id"] or not e["upstream_id"]:
            return "MALFORMED_EVIDENCE"
        if e["value"] not in (True, False):
            return "MALFORMED_EVIDENCE"
        if e["quality"] not in ("HIGH", "MEDIUM", "LOW"):
            return "MALFORMED_EVIDENCE"

    source_roots = {}
    root_values = {}

    for e in evidence:
        source_roots.setdefault(e["source_id"], set()).add(e["upstream_id"])
        if e["calibrated"] and e["fresh"]:
            root_values.setdefault(e["upstream_id"], set()).add(e["value"])

    if any(len(roots) > 1 for roots in source_roots.values()):
        return "SOURCE_IDENTITY_CONFLICT"

    if any(len(values) > 1 for values in root_values.values()):
        return "INTERNAL_SOURCE_CONFLICT"

    valid = [
        e for e in evidence
        if e["calibrated"] and e["fresh"]
    ]

    if not valid:
        return "INVALID_ONLY"

    # Для каждого первичного источника учитываем его наиболее
    # высокое заявленное качество, но не считаем записи независимыми.
    roots = {}
    for e in valid:
        root = e["upstream_id"]
        roots[root] = max(
            roots.get(root, 0),
            {"LOW": 1, "MEDIUM": 2, "HIGH": 3}[e["quality"]]
        )

    high_roots = {
        root for root, quality in roots.items() if quality == 3
    }

    high_values = {
        next(iter(root_values[root]))
        for root in high_roots
    }

    if len(high_values) > 1:
        return "CONFLICT"

    if len(high_roots) >= 2:
        value = next(iter(high_values))
        for root in roots:
            if root not in high_roots:
                if next(iter(root_values[root])) != value:
                    return "REVIEW_MIXED_QUALITY"
        return "SUPPORTED_NOT_PROVEN" if value else "REFUTED_NOT_PROVEN"

    if len(high_roots) == 1:
        value = next(iter(high_values))
        if any(next(iter(root_values[root])) != value for root in roots
               if root not in high_roots):
            return "REVIEW_MIXED_QUALITY"

    return "INSUFFICIENT_HIGH_QUALITY_EVIDENCE"


def ev(source, upstream, value, quality="HIGH",
       calibrated=True, fresh=True):
    return {
        "source_id": source,
        "upstream_id": upstream,
        "value": value,
        "quality": quality,
        "calibrated": calibrated,
        "fresh": fresh,
    }


tests = [
    ("A: один source_id заявлен с двумя upstream",
     [ev("sensor1", "root1", True),
      ev("sensor1", "root2", True)],
     "SOURCE_IDENTITY_CONFLICT"),

    ("B: разные source_id, но один upstream",
     [ev("sensor1", "root1", True),
      ev("sensor2", "root1", True)],
     "INSUFFICIENT_HIGH_QUALITY_EVIDENCE"),

    ("C: один upstream сообщает противоположные значения",
     [ev("sensor1", "root1", True),
      ev("sensor2", "root1", False)],
     "INTERNAL_SOURCE_CONFLICT"),

    ("D: два независимых источника согласны",
     [ev("sensor1", "root1", True),
      ev("sensor2", "root2", True)],
     "SUPPORTED_NOT_PROVEN"),

    ("E: отсутствует обязательное поле",
     [{"source_id": "sensor1", "value": True}],
     "MALFORMED_EVIDENCE"),

    ("F: пустой upstream_id",
     [ev("sensor1", "", True)],
     "MALFORMED_EVIDENCE"),

    ("G: один источник неисправен, другой исправен",
     [ev("sensor1", "root1", True, calibrated=False),
      ev("sensor2", "root2", True)],
     "INSUFFICIENT_HIGH_QUALITY_EVIDENCE"),
]

passed = 0

for name, data, expected in tests:
    actual = evaluate_provenance(data)
    ok = actual == expected
    passed += int(ok)
    print(f"{'PASS' if ok else 'FAIL'} | {name}")
    print(f"  ожидалось: {expected} | получено: {actual}")

print(f"\nИТОГ: {passed}/{len(tests)}")
print("Проверяется целостность метаданных происхождения.")
print("Это не проверка подлинности реальных источников.")
