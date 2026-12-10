from dataclasses import dataclass


@dataclass
class Evidence:
    relation: str
    source_id: str
    root_source_id: str
    authenticated: bool
    verified: bool
    scope_match: bool


@dataclass
class Hypothesis:
    statement: str
    quantifier: str = "ALL"
    causal: bool = False


def evaluate(hypothesis, evidence):
    valid = []
    quarantined = []

    for item in evidence:
        if not (
            item.source_id
            and item.root_source_id
            and item.authenticated
            and item.verified
            and item.scope_match
        ):
            quarantined.append(item)
        else:
            valid.append(item)

    support = {
        e.root_source_id for e in valid
        if e.relation == "SUPPORT"
    }
    counter = {
        e.root_source_id for e in valid
        if e.relation == "COUNTEREXAMPLE"
    }

    if hypothesis.causal:
        return {
            "status": "UNKNOWN",
            "reason": "Co-occurrence alone cannot establish causation.",
            "quarantined": len(quarantined)
        }

    if support and counter:
        status = "CONFLICT"
    elif hypothesis.quantifier == "ALL" and counter:
        status = "REFUTED"
    elif len(support) >= 2:
        status = "SUPPORTED_NOT_PROVEN"
    else:
        status = "UNKNOWN"

    return {
        "status": status,
        "independent_support_sources": len(support),
        "independent_counter_sources": len(counter),
        "quarantined": len(quarantined)
    }


def ev(relation, source, root=None, auth=True, verified=True, scope=True):
    return Evidence(
        relation, source, root or source, auth, verified, scope
    )


def test(name, expected, actual):
    passed = expected == actual
    print(f"{name}: {'PASS' if passed else 'FAIL'}")
    if not passed:
        print(f"  expected={expected}, actual={actual}")
    return passed


def main():
    h = Hypothesis("Перегрев связан с остановкой двигателя")
    results = []

    results.append(test(
        "no_evidence", "UNKNOWN",
        evaluate(h, [])["status"]
    ))

    results.append(test(
        "unauthenticated_source", "UNKNOWN",
        evaluate(h, [ev("SUPPORT", "S1", auth=False)])["status"]
    ))

    results.append(test(
        "unverified_observation", "UNKNOWN",
        evaluate(h, [ev("SUPPORT", "S1", verified=False)])["status"]
    ))

    results.append(test(
        "single_source_not_enough", "UNKNOWN",
        evaluate(h, [ev("SUPPORT", "S1")])["status"]
    ))

    results.append(test(
        "two_independent_sources", "SUPPORTED_NOT_PROVEN",
        evaluate(h, [
            ev("SUPPORT", "S1"),
            ev("SUPPORT", "S2")
        ])["status"]
    ))

    results.append(test(
        "shared_origin_not_independent", "UNKNOWN",
        evaluate(h, [
            ev("SUPPORT", "S1", "ROOT"),
            ev("SUPPORT", "S2", "ROOT")
        ])["status"]
    ))

    results.append(test(
        "conflicting_evidence", "CONFLICT",
        evaluate(h, [
            ev("SUPPORT", "S1"),
            ev("COUNTEREXAMPLE", "S2")
        ])["status"]
    ))

    results.append(test(
        "wrong_scope_quarantined", "UNKNOWN",
        evaluate(h, [
            ev("SUPPORT", "S1", scope=False),
            ev("SUPPORT", "S2")
        ])["status"]
    ))

    causal = Hypothesis("Перегрев вызывает остановку", causal=True)
    results.append(test(
        "correlation_is_not_causation", "UNKNOWN",
        evaluate(causal, [
            ev("SUPPORT", "S1"),
            ev("SUPPORT", "S2")
        ])["status"]
    ))

    print("\n" + "=" * 50)
    print(f"RESULT: {sum(results)}/{len(results)}")
    print("LIMIT: Provenance flags are supplied, not independently authenticated.")
    print("LIMIT: This is not a causal inference engine.")
    print("LIMIT: Two independent sources are a prototype threshold, not proof.")


if __name__ == "__main__":
    main()
