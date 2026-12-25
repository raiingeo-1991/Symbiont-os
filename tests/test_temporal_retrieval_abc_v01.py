"""Regression checks for the isolated temporal retrieval A/B/C experiment."""
from experiments.research.temporal_retrieval_abc_v01 import make_cases, run_arm, summarize


def test_per_type_decay_improves_top1_over_current_policy():
    records, cases = make_cases()
    a = summarize(run_arm("A", records, cases))
    b = summarize(run_arm("B", records, cases))
    assert b["top1_accuracy"] > a["top1_accuracy"]


def test_recent_reinforcement_resolves_the_reinforced_fact_case():
    records, cases = make_cases()
    b = run_arm("B", records, cases)
    c = run_arm("C", records, cases)
    assert not b["reinforced_fact"]["top1_hit"]
    assert c["reinforced_fact"]["top1_hit"]


def test_reinforcement_does_not_change_unreinforced_context_case():
    records, cases = make_cases()
    b = run_arm("B", records, cases)
    c = run_arm("C", records, cases)
    assert b["unreinforced_context"]["retrieved"] == c["unreinforced_context"]["retrieved"]


def test_all_three_arms_retain_principle_and_stable_preference():
    records, cases = make_cases()
    for arm in ("A", "B", "C"):
        result = run_arm(arm, records, cases)
        assert result["principle"]["top1_hit"]
        assert result["stable_preference"]["top1_hit"]
