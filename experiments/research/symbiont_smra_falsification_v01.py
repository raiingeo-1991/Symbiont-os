from dataclasses import dataclass
from typing import Optional


@dataclass
class Hypothesis:
    name: str
    subject: str
    condition: str
    consequence: str
    quantifier: str = "every"


@dataclass
class Observation:
    name: str
    stopped: Optional[bool]
    overheated: Optional[bool]
    source: Optional[str]
    verified: bool


def builder(hypothesis):
    return {
        "hypothesis": hypothesis.name,
        "prediction": (
            "If the engine stops, overheating must be present."
        ),
        "scope": hypothesis.quantifier,
    }


def falsifier(hypothesis, observations):
    counterexamples = []
    compatible = []
    unverified = []
    irrelevant = []

    for obs in observations:
        if obs.stopped is not True:
            if obs.stopped is None:
                unverified.append(obs.name)
            else:
                irrelevant.append(obs.name)
            continue

        if obs.overheated is None:
            unverified.append(obs.name)
            continue

        if not obs.verified or not obs.source:
            unverified.append(obs.name)
            continue

        if obs.overheated is False:
            counterexamples.append(obs.name)
        else:
            compatible.append(obs.name)

    return {
        "counterexamples": counterexamples,
        "compatible": compatible,
        "unverified": unverified,
        "irrelevant": irrelevant,
    }


def adjudicator(result):
    if result["counterexamples"]:
        return "REFUTED"

    if result["unverified"]:
        return "UNKNOWN"

    if result["compatible"]:
        return "SUPPORTED_NOT_PROVEN"

    return "NOT_TESTED"


def run_case(name, observations, expected):
    hypothesis = Hypothesis(
        name="Every engine shutdown means overheating",
        subject="engine",
        condition="engine stopped",
        consequence="overheating",
    )

    prediction = builder(hypothesis)
    challenge = falsifier(hypothesis, observations)
    verdict = adjudicator(challenge)

    passed = verdict == expected

    print(f"\n{name}: {'PASS' if passed else 'FAIL'}")
    print(f"  prediction: {prediction['prediction']}")
    print(f"  counterexamples: {challenge['counterexamples']}")
    print(f"  compatible: {challenge['compatible']}")
    print(f"  unverified: {challenge['unverified']}")
    print(f"  verdict: {verdict}")
    print(f"  expected: {expected}")

    return passed


def main():
    cases = [
        (
            "verified_counterexample",
            [
                Observation(
                    "shutdown_without_overheating",
                    True, False, "independent_temperature_sensor", True
                )
            ],
            "REFUTED",
        ),
        (
            "compatible_observation",
            [
                Observation(
                    "shutdown_with_overheating",
                    True, True, "temperature_sensor", True
                )
            ],
            "SUPPORTED_NOT_PROVEN",
        ),
        (
            "no_shutdown",
            [
                Observation(
                    "engine_running",
                    False, False, "temperature_sensor", True
                )
            ],
            "NOT_TESTED",
        ),
        (
            "unknown_temperature",
            [
                Observation(
                    "shutdown_temperature_unknown",
                    True, None, "sensor", True
                )
            ],
            "UNKNOWN",
        ),
        (
            "unverified_counterexample",
            [
                Observation(
                    "unverified_shutdown",
                    True, False, None, False
                )
            ],
            "UNKNOWN",
        ),
        (
            "both_compatible_and_counterexample",
            [
                Observation(
                    "case_one", True, True, "sensor_A", True
                ),
                Observation(
                    "case_two", True, False, "sensor_B", True
                )
            ],
            "REFUTED",
        ),
    ]

    print("SMRA FALSIFICATION v0.1")
    print("=" * 60)

    passed = 0

    for name, observations, expected in cases:
        passed += run_case(name, observations, expected)

    print("\n" + "=" * 60)
    print(f"RESULT: {passed}/{len(cases)}")
    print("LIMIT: Synthetic structured observations only.")
    print("No real sensor validation or autonomous reasoning.")


if __name__ == "__main__":
    main()
