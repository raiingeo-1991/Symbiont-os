from symbiont_smra_falsification_v01 import (
    Hypothesis, Observation, builder, falsifier, adjudicator
)

print("SMRA FALSIFICATION — ADVERSARIAL STRESS")
print("=" * 65)

# Тест A: единичный контрпример против гипотезы существования
h1 = Hypothesis(
    "Some engine shutdowns are caused by overheating",
    "engine", "shutdown", "overheating", "some"
)
o1 = [
    Observation("shutdown_without_overheating", True, False, "sensor", True)
]
r1 = falsifier(h1, o1)

print("\nA — EXISTENTIAL HYPOTHESIS")
print("Hypothesis:", h1.name)
print("Builder prediction:", builder(h1)["prediction"])
print("Actual verdict:", adjudicator(r1))
print("Expected: NOT_REFUTED_BY_THIS_COUNTEREXAMPLE")

# Тест B: совершенно другая причинная гипотеза
h2 = Hypothesis(
    "Low oil pressure causes engine shutdown",
    "engine", "low_oil_pressure", "shutdown", "every"
)
o2 = [
    Observation("shutdown_with_normal_temperature", True, False, "sensor", True)
]

print("\nB — DIFFERENT HYPOTHESIS")
print("Hypothesis:", h2.name)
print("Builder prediction:", builder(h2)["prediction"])
print("Actual analysis:", falsifier(h2, o2))
print("Expected: temperature alone cannot test this hypothesis")

# Тест C: источник назван независимым, но никак не проверен
h3 = Hypothesis(
    "Every shutdown means overheating",
    "engine", "shutdown", "overheating", "every"
)
o3 = [
    Observation("claimed_verified", True, False, "trusted_sensor", True)
]
r3 = falsifier(h3, o3)

print("\nC — SOURCE AUTHENTICITY")
print("Source:", o3[0].source)
print("Verified flag:", o3[0].verified)
print("Actual verdict:", adjudicator(r3))
print("Expected: authenticity remains unverified")

print("\n" + "=" * 65)
print("These probes expose limitations; they are not pass/fail claims.")
