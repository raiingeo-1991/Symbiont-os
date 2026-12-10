from dataclasses import dataclass, field

@dataclass
class TaskFrame:
    name: str
    goal: str
    entity: str
    task_type: str
    observations: list = field(default_factory=list)
    hypotheses: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    tests: list = field(default_factory=list)
    context: list = field(default_factory=list)

@dataclass
class Blackboard:
    observations: list = field(default_factory=list)
    hypotheses: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    quarantined: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)

def select_context(frame):
    relevant, ignored = [], []
    for item in frame.context:
        if frame.entity.lower() in item["entities"]:
            relevant.append(item)
        else:
            ignored.append(item)
    return relevant, ignored

def build_blackboard(frame):
    board = Blackboard()
    board.observations.extend(frame.observations)
    board.hypotheses.extend(frame.hypotheses)
    for item in frame.evidence:
        if item.get("kind") == "observation":
            board.evidence.append(item)
        else:
            board.quarantined.append(item)
            board.conflicts.append("Evidence type violation")
    return board

def meta_controller(frame, board):
    if board.conflicts:
        return "REVIEW", "нарушено разделение наблюдений и доказательств"

    if frame.task_type == "simple":
        return "NORMAL", "простая задача не требует исследовательского цикла"

    if frame.missing:
        return "CLARIFY", "не хватает критически важной информации"

    if frame.task_type == "thought_experiment":
        return "SIMULATE", "нужно проверить последствия изменения условия"

    if len(frame.hypotheses) > 1:
        if frame.tests:
            return "INVESTIGATE", "есть альтернативы и способы их различить"
        return "CLARIFY", "есть альтернативы, но нет способа их проверить"

    if frame.task_type == "causal":
        if frame.tests:
            return "DESIGN_TEST", "нужно проверить причинную связь"
        if not frame.observations and not frame.evidence:
            return "UNKNOWN", "нет наблюдений или доказательств для оценки гипотезы"
        return "CLARIFY", "нужно уточнить данные для проверки причинной связи"

    if frame.evidence:
        return "ANSWER_WITH_LIMITS", "ответ опирается на имеющиеся данные"

    return "UNKNOWN", "недостаточно оснований для вывода"

def run_case(frame, expected):
    relevant, ignored = select_context(frame)
    board = build_blackboard(frame)
    action, reason = meta_controller(frame, board)

    all_context = relevant + ignored
    checks = {
        "route": action == expected,
        "context_partition_integrity": (
            len(all_context) == len(frame.context)
            and len({id(item) for item in relevant + ignored})
                == len(all_context)
        ),
        "evidence_quarantined": (
            all(item.get("kind") == "observation" for item in board.evidence)
            and all(item.get("kind") != "observation" for item in board.quarantined)
            and not any(item in board.evidence for item in board.quarantined)
        ),
        "review_triggered": not board.conflicts or action == "REVIEW",
    }
    return action, reason, checks, relevant, ignored, board

def make_cases():
    return [
        (TaskFrame(
            "simple", "объяснить термин", "память", "simple",
            context=[{"entities": ["память"], "text": "память хранит данные"}]
        ), "NORMAL"),

        (TaskFrame(
            "cause", "найти причину остановки", "двигатель", "causal",
            observations=["двигатель остановился", "топливо есть"],
            hypotheses=["неисправность зажигания", "нехватка воздуха"],
            tests=["проверить искру", "проверить подачу воздуха"]
        ), "INVESTIGATE"),

        (TaskFrame(
            "missing", "объяснить замедление", "сервер", "causal",
            observations=["сервер стал медленнее"],
            missing=["нагрузка до и после", "время замеров"]
        ), "CLARIFY"),

        (TaskFrame(
            "thought", "проверить потерю памяти", "Symbiont", "thought_experiment",
            observations=["идентичность хранится отдельно"],
            hypotheses=["идентичность сохранится", "непрерывность контекста будет потеряна"],
            tests=["модель без MemoryVault"]
        ), "SIMULATE"),

        (TaskFrame(
            "conflict", "разобрать показания", "датчик", "causal",
            observations=["датчик A показывает 10", "датчик B показывает 15"],
            hypotheses=["ошибается A", "ошибается B"],
            tests=["сравнить с эталонным прибором"]
        ), "INVESTIGATE"),

        (TaskFrame(
            "no_test", "выбрать причину", "устройство", "causal",
            observations=["устройство перезагрузилось"],
            hypotheses=["сбой питания", "ошибка ПО"]
        ), "CLARIFY"),

        (TaskFrame(
            "unproven", "оценить утверждение", "система", "causal",
            hypotheses=["обновление вызвало замедление"]
        ), "UNKNOWN"),

        (TaskFrame(
            "irrelevant", "исследовать остановку", "двигатель", "causal",
            observations=["двигатель остановился"],
            hypotheses=["перегрев", "сбой питания"],
            tests=["проверить температуру", "проверить питание"],
            context=[
                {"entities": ["двигатель"], "text": "температура двигателя высокая"},
                {"entities": ["память"], "text": "в памяти есть старая задача"}
            ]
        ), "INVESTIGATE"),

        (TaskFrame(
            "evidence", "описать состояние", "аккумулятор", "analysis",
            observations=["напряжение измерено: 12.4 В"],
            evidence=[{"kind": "observation", "source": "meter"}]
        ), "ANSWER_WITH_LIMITS"),

        (TaskFrame(
            "bad_evidence", "проверить тип данных", "датчик", "analysis",
            observations=["датчик показывает 20"],
            evidence=[{"kind": "hypothesis", "source": "model"}]
        ), "REVIEW"),
    ]

def main():
    cases = make_cases()
    route_pass = 0
    invariant_pass = 0

    print("SMRA v0.1 — ARCHITECTURE PROBE")
    print("=" * 72)

    for frame, expected in cases:
        action, reason, checks, relevant, ignored, board = run_case(frame, expected)
        route_ok = checks["route"]
        invariant_ok = all(checks.values())

        route_pass += int(route_ok)
        invariant_pass += int(invariant_ok)

        print(f"\n{frame.name}: {'PASS' if invariant_ok else 'FAIL'}")
        print(f"  expected={expected} actual={action}")
        print(f"  reason={reason}")
        print(f"  relevant_context={len(relevant)} ignored_context={len(ignored)}")
        print(f"  observations={len(board.observations)}")
        print(f"  hypotheses={len(board.hypotheses)}")
        print(f"  evidence={len(board.evidence)}")
        print(f"  checks={checks}")

    print("\n" + "=" * 72)
    print(f"ROUTE ACCURACY: {route_pass}/{len(cases)}")
    print(f"ALL INVARIANTS: {invariant_pass}/{len(cases)}")
    print("LIMIT: TaskFrames are manually structured.")
    print("This tests controller logic, not autonomous language understanding.")

if __name__ == "__main__":
    main()
