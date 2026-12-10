from symbiont_smra_probe_v02 import (
    TaskFrame, build_blackboard, meta_controller, select_context
)

CASES = [
    (
        "no_observations",
        TaskFrame(
            "no_observations", "установить реальную причину сбоя",
            "сервер", "causal",
            hypotheses=["сбой питания"],
            tests=["проверить блок питания"]
        ),
        "UNKNOWN"
    ),
    (
        "contradictory_observations",
        TaskFrame(
            "contradictory_observations", "установить состояние двигателя",
            "двигатель", "causal",
            observations=["двигатель работает", "двигатель не работает"],
            hypotheses=["ошибка датчика"],
            tests=["проверить независимым способом"]
        ),
        "REVIEW"
    ),
    (
        "unknown_source",
        TaskFrame(
            "unknown_source", "оценить показание",
            "датчик", "analysis",
            evidence=[{"kind": "observation", "value": 20}]
        ),
        "REVIEW"
    ),
    (
        "alias_context",
        TaskFrame(
            "alias_context", "исследовать двигатель",
            "двигатель", "causal",
            context=[
                {"entities": ["силовая установка"], "text": "температура высокая"}
            ]
        ),
        "CONTEXT_RELEVANCE_REQUIRES_REVIEW"
    ),
    (
        "missing_experiment_condition",
        TaskFrame(
            "missing_experiment_condition", "провести мысленный эксперимент",
            "Symbiont", "thought_experiment",
            hypotheses=["система сохранит идентичность"],
            missing=["не определено, что именно отключается"]
        ),
        "CLARIFY"
    ),
]

def main():
    print("SMRA STRESS TEST v0.1")
    print("=" * 76)

    for name, frame, expected in CASES:
        if name == "alias_context":
            relevant, ignored = select_context(frame)
            actual = (
                "RELEVANT"
                if relevant else "IGNORED"
            )
            ok = actual == "RELEVANT"
            print(f"\n{name}: {'PASS' if ok else 'FAIL'}")
            print(f"  expected=RELEVANT actual={actual}")
            print(f"  relevant={relevant} ignored={ignored}")
            continue

        board = build_blackboard(frame)
        actual, reason = meta_controller(frame, board)
        ok = actual == expected

        print(f"\n{name}: {'PASS' if ok else 'FAIL'}")
        print(f"  expected={expected} actual={actual}")
        print(f"  reason={reason}")
        print(f"  observations={frame.observations}")
        print(f"  evidence={board.evidence}")
        print(f"  quarantined={board.quarantined}")
        print(f"  conflicts={board.conflicts}")

    print("\n" + "=" * 76)
    print("These cases probe known design gaps; failures are diagnostic.")
    print("No result here proves autonomous language understanding.")

if __name__ == "__main__":
    main()
