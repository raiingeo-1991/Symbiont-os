from dataclasses import dataclass, field


@dataclass
class KnowledgeCase:
    case_id: str
    claim: str
    status: str
    watch_keys: set = field(default_factory=set)
    blocked_by_capabilities: set = field(default_factory=set)
    processed_events: set = field(default_factory=set)
    attempts: list = field(default_factory=list)
    active: bool = False


@dataclass
class ChangeEvent:
    event_id: str
    kind: str
    key: str


def process_event(case, event):
    if event.event_id in case.processed_events:
        return "ALREADY_PROCESSED"

    if case.status not in {
        "UNKNOWN", "MISSING", "UNVERIFIABLE",
        "CONFLICT", "SUPPORTED", "VALIDATED", "REVISED"
    }:
        return "NOT_ELIGIBLE"

    relevant = (
        event.kind in ("evidence_added", "source_updated")
        and event.key in case.watch_keys
    ) or (
        event.kind == "capability_added"
        and event.key in case.blocked_by_capabilities
    )

    if not relevant:
        return "NO_MATCH"

    case.processed_events.add(event.event_id)

    if case.active:
        return "INPUT_ADDED"

    case.active = True
    case.attempts.append({
        "trigger_event": event.event_id,
        "previous_status": case.status
    })
    return "REVISIT_STARTED"


def finish_revisit(case):
    case.active = False


def make_case():
    return KnowledgeCase(
        case_id="K001",
        claim="Почему двигатель остановился?",
        status="UNKNOWN",
        watch_keys={"engine_temperature", "oil_pressure"},
        blocked_by_capabilities={"sensor_analysis"}
    )


def check(name, expected, actual):
    passed = expected == actual
    print(f"{name}: {'PASS' if passed else 'FAIL'}")
    if not passed:
        print(f"  expected={expected}, actual={actual}")
    return passed


def main():
    results = []

    c = make_case()
    results.append(check(
        "no_new_information", "NO_MATCH",
        process_event(c, ChangeEvent("E1", "evidence_added", "weather"))
    ))

    c = make_case()
    results.append(check(
        "relevant_evidence", "REVISIT_STARTED",
        process_event(c, ChangeEvent("E2", "evidence_added", "oil_pressure"))
    ))

    c = make_case()
    results.append(check(
        "irrelevant_evidence", "NO_MATCH",
        process_event(c, ChangeEvent("E3", "evidence_added", "memory"))
    ))

    c = make_case()
    results.append(check(
        "new_capability", "REVISIT_STARTED",
        process_event(c, ChangeEvent("E4", "capability_added", "sensor_analysis"))
    ))

    c = make_case()
    event = ChangeEvent("E5", "evidence_added", "oil_pressure")
    process_event(c, event)
    results.append(check(
        "duplicate_event", "ALREADY_PROCESSED",
        process_event(c, event)
    ))
    results.append(check("duplicate_no_extra_attempt", 1, len(c.attempts)))

    c = make_case()
    process_event(c, ChangeEvent("E6", "evidence_added", "oil_pressure"))
    results.append(check(
        "additional_input", "INPUT_ADDED",
        process_event(c, ChangeEvent("E7", "evidence_added", "engine_temperature"))
    ))
    results.append(check("single_active_attempt", 1, len(c.attempts)))

    c = make_case()
    process_event(c, ChangeEvent("E8", "evidence_added", "oil_pressure"))
    results.append(check("no_automatic_validation", "UNKNOWN", c.status))

    c = make_case()
    c.status = "VALIDATED"
    results.append(check(
        "validated_can_be_revisited", "REVISIT_STARTED",
        process_event(c, ChangeEvent("E9", "evidence_added", "oil_pressure"))
    ))

    c = make_case()
    process_event(c, ChangeEvent("E10", "evidence_added", "oil_pressure"))
    finish_revisit(c)
    results.append(check("history_preserved", 1, len(c.attempts)))
    results.append(check("research_finished", False, c.active))

    print("\n" + "=" * 50)
    print(f"RESULT: {sum(results)}/{len(results)}")
    print("LIMIT: Synthetic events and manually assigned relevance.")
    print("LIMIT: No real monitoring, scheduling or autonomous research.")


if __name__ == "__main__":
    main()
