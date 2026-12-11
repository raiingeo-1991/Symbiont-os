import unittest

from core.sce.knowledge import (
    CONFLICT, MISSING, REFUTED_REASON, RESEARCH, REVISED, SUPPORTED, UNKNOWN,
    UNVERIFIABLE, VALIDATED, Check, Evidence, KnowledgeError,
    KnowledgeRecord, evaluate, is_downgrade,
)


def rec(**kw):
    base = dict(record_id="k-1", statement="Утверждение", subject="тема")
    base.update(kw)
    return KnowledgeRecord(**base).validate()


def ev(relation, source, root=None, kind="observation", **kw):
    return Evidence(
        evidence_id=f"e-{source}-{relation}",
        relation=relation,
        source_id=source,
        root_source_id=root or source,
        source_kind=kind,
        **kw,
    ).validate()


def chk(passed, simulated=False):
    return Check(check_id=f"c-{passed}-{simulated}", description="проверка",
                 passed=passed, simulated=simulated).validate()


class EvaluateTests(unittest.TestCase):

    def test_no_data_is_unknown(self):
        self.assertEqual(evaluate(rec()).status, UNKNOWN)

    def test_llm_is_never_independent_evidence(self):
        r = rec(evidence=[ev("support", "llm-a", kind="llm"), ev("support", "llm-b", kind="llm")])
        v = evaluate(r)
        self.assertEqual(v.status, UNKNOWN)
        self.assertEqual(len(v.quarantined), 2)

    def test_single_source_is_not_enough(self):
        v = evaluate(rec(evidence=[ev("support", "owner", kind="owner")]))
        self.assertEqual(v.status, UNKNOWN)
        self.assertEqual(v.reason, "single_source_is_not_enough")

    def test_two_independent_roots_are_supported(self):
        v = evaluate(rec(evidence=[ev("support", "a"), ev("support", "b")]))
        self.assertEqual(v.status, SUPPORTED)

    def test_repeated_root_is_not_independent(self):
        v = evaluate(rec(evidence=[ev("support", "a", root="news"), ev("support", "b", root="news")]))
        self.assertEqual(v.status, UNKNOWN)

    def test_unverified_and_out_of_scope_are_quarantined(self):
        r = rec(evidence=[
            ev("support", "a", verified=False),
            ev("support", "b", scope_match=False),
            ev("support", "c", authenticated=False),
        ])
        v = evaluate(r)
        self.assertEqual(v.status, UNKNOWN)
        self.assertEqual(len(v.quarantined), 3)

    def test_validated_needs_real_check(self):
        r = rec(evidence=[ev("support", "a"), ev("support", "b")], checks=[chk(True, simulated=True)])
        self.assertEqual(evaluate(r).status, SUPPORTED)
        r.checks.append(chk(True))
        self.assertEqual(evaluate(r).status, VALIDATED)

    def test_causal_claim_without_check_is_only_association(self):
        r = rec(causal=True, evidence=[ev("support", "a"), ev("support", "b")])
        v = evaluate(r)
        self.assertEqual(v.status, UNKNOWN)
        self.assertEqual(v.reason, "association_only_causality_unchecked")
        self.assertTrue(any("совпадение" in q for q in v.open_questions))

    def test_support_and_counter_is_conflict(self):
        r = rec(evidence=[ev("support", "a"), ev("counter", "b")])
        self.assertEqual(evaluate(r).status, CONFLICT)

    def test_failed_check_contradicts_support(self):
        r = rec(evidence=[ev("support", "a"), ev("support", "b")], checks=[chk(False)])
        self.assertEqual(evaluate(r).status, CONFLICT)

    def test_counterexample_refutes_universal_claim(self):
        r = rec(quantifier="ALL", evidence=[ev("counter", "a")])
        v = evaluate(r)
        self.assertEqual((v.status, v.reason), (REVISED, REFUTED_REASON))

    def test_counterexample_refutes_universal_even_with_support(self):
        r = rec(quantifier="ALL", evidence=[ev("support", "a"), ev("support", "b"), ev("counter", "c")])
        self.assertEqual(evaluate(r).reason, REFUTED_REASON)

    def test_counterexample_does_not_refute_some(self):
        r = rec(quantifier="SOME", evidence=[ev("counter", "a")])
        self.assertEqual(evaluate(r).status, UNKNOWN)

    def test_missing_and_research_states(self):
        self.assertEqual(evaluate(rec(missing=["дата события"])).status, MISSING)
        self.assertEqual(evaluate(rec(research_open=True)).status, RESEARCH)

    def test_unverifiable_and_retracted(self):
        self.assertEqual(evaluate(rec(unverifiable=True)).status, UNVERIFIABLE)
        r = rec(retracted=True, evidence=[ev("support", "a"), ev("support", "b")], checks=[chk(True)])
        self.assertEqual(evaluate(r).status, REVISED)

    def test_absence_of_refutation_proves_nothing(self):
        r = rec(quantifier="ALL", falsifiers=["найдётся контрпример"])
        self.assertEqual(evaluate(r).status, UNKNOWN)

    def test_downgrade_detection(self):
        self.assertTrue(is_downgrade(VALIDATED, CONFLICT))
        self.assertTrue(is_downgrade(SUPPORTED, UNKNOWN))
        self.assertFalse(is_downgrade(UNKNOWN, SUPPORTED))

    def test_validation_rejects_bad_input(self):
        with self.assertRaises(KnowledgeError):
            rec(statement="   ")
        with self.assertRaises(KnowledgeError):
            rec(kind="fact")
        with self.assertRaises(KnowledgeError):
            ev("maybe", "a")
        with self.assertRaises(KnowledgeError):
            ev("support", "a", kind="rumour")


if __name__ == "__main__":
    unittest.main()
