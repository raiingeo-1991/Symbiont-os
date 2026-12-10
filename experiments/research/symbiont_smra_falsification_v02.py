from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Hypothesis:
    name: str
    subject: str
    antecedent: str
    consequent: str
    quantifier: str = "ALL"
    causal: bool = False
    scope: str = "unspecified"


@dataclass
class Observation:
    name: str
    facts: dict
    source: Optional[str]
    verified: bool
    source_authenticated: bool = False


@dataclass
class Investigation:
    observations: list = field(default_factory=list)
    scope_complete: bool = False


def builder(h):
    return {
        "hypothesis": h.name,
        "subject": h.subject,
        "antecedent": h.antecedent,
        "consequent": h.consequent,
        "quantifier": h.quantifier,
        "scope": h.scope,
        "causal": h.causal,
    }


def falsifier(h, investigation):
    if h.quantifier not in ("ALL", "EXISTS"):
        raise ValueError("Unsupported quantifier")

    supporting = []
    counterexamples = []
    unverified = []
    irrelevant = []

    for obs in investigation.observations:
        if not obs.verified or not obs.source_authenticated:
            unverified.append(obs.name)
            continue

        antecedent = obs.facts.get(h.antecedent)
        consequent = obs.facts.get(h.consequent)

        if antecedent is not True:
            if antecedent is None:
                unverified.append(obs.name)
            else:
                irrelevant.append(obs.name)
            continue

        if consequent is None:
            unverified.append(obs.name)
            continue

        if consequent is True:
            supporting.append(obs.name)
        else:
            counterexamples.append(obs.name)

    return {
        "supporting": supporting,
        "counterexamples": counterexamples,
        "unverified": unverified,
        "irrelevant": irrelevant,
        "scope_complete": investigation.scope_complete,
    }


def adjudicator(h, result):
    if h.quantifier == "ALL":
        if result["counterexamples"]:
            return "REFUTED"
        if result["unverified"]:
            return "UNKNOWN"
        if result["supporting"]:
            return "SUPPORTED_NOT_PROVEN"
        return "NOT_TESTED"

    if h.quantifier == "EXISTS":
        if result["supporting"]:
            return "SUPPORTED_NOT_PROVEN"
        if result["unverified"]:
            return "UNKNOWN"
        if result["scope_complete"]:
            return "REFUTED"
        return "NOT_TESTED"


def run_case(name, h, investigation, expected):
    built = builder(h)
    result = falsifier(h, investigation)
    verdict = adjudicator(h, result)
    passed = verdict == expected

    print(f"\n{name}: {'PASS' if passed else 'FAIL'}")
    print("  hypothesis:", built)
    print("  supporting:", result["supporting"])
    print("  counterexamples:", result["counterexamples"])
    print("  unverified:", result["unverified"])
    print("  verdict:", verdict)
    print("  expected:", expected)

    return passed


def main():
    cases = [
        (
            "universal_counterexample",
            Hypothesis("Every shutdown means overheating",
                       "engine", "shutdown", "overheating", "ALL"),
            Investigation([
                Observation("normal_temperature",
                            {"shutdown": True, "overheating": False},
                            "sensor", True, True)
            ]),
            "REFUTED",
        ),
        (
            "existential_counterexample_is_not_refutation",
            Hypothesis("Some shutdowns involve overheating",
                       "engine", "shutdown", "overheating", "EXISTS"),
            Investigation([
                Observation("shutdown_without_overheating",
                            {"shutdown": True, "overheating": False},
                            "sensor", True, True)
            ]),
            "NOT_TESTED",
        ),
        (
            "existential_support",
            Hypothesis("Some shutdowns involve overheating",
                       "engine", "shutdown", "overheating", "EXISTS"),
            Investigation([
                Observation("shutdown_with_overheating",
                            {"shutdown": True, "overheating": True},
                            "sensor", True, True)
            ]),
            "SUPPORTED_NOT_PROVEN",
        ),
        (
            "existential_exhaustive_refutation",
            Hypothesis("Some shutdowns involve overheating",
                       "engine", "shutdown", "overheating", "EXISTS"),
            Investigation([
                Observation("case_one",
                            {"shutdown": True, "overheating": False},
                            "sensor", True, True),
                Observation("case_two",
                            {"shutdown": True, "overheating": False},
                            "sensor", True, True),
            ], scope_complete=True),
            "REFUTED",
        ),
        (
            "wrong_variable_is_irrelevant",
            Hypothesis("Low oil pressure causes shutdown",
                       "engine", "low_oil_pressure", "shutdown", "ALL",
                       causal=True),
            Investigation([
                Observation("temperature_only",
                            {"shutdown": True, "overheating": False},
                            "sensor", True, True)
            ]),
            "NOT_TESTED",
        ),
        (
            "correct_variables_support",
            Hypothesis("Every low-pressure event causes shutdown",
                       "engine", "low_oil_pressure", "shutdown", "ALL",
                       causal=True),
            Investigation([
                Observation("low_pressure_and_shutdown",
                            {"low_oil_pressure": True, "shutdown": True},
                            "sensor", True, True)
            ]),
            "SUPPORTED_NOT_PROVEN",
        ),
        (
            "unauthenticated_source",
            Hypothesis("Every shutdown means overheating",
                       "engine", "shutdown", "overheating", "ALL"),
            Investigation([
                Observation("untrusted_sensor",
                            {"shutdown": True, "overheating": False},
                            "claimed_sensor", True, False)
            ]),
            "UNKNOWN",
        ),
    ]

    print("SMRA FALSIFICATION v0.2")
    print("=" * 65)
    passed = sum(
        run_case(name, h, inv, expected)
        for name, h, inv, expected in cases
    )
    print("\n" + "=" * 65)
    print(f"RESULT: {passed}/{len(cases)}")
    print("LIMIT: Source authentication is represented by a test flag.")
    print("Causal claims are not proven by conditional observations.")


if __name__ == "__main__":
    main()
