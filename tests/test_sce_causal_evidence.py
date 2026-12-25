import tempfile
import unittest
from pathlib import Path

from core.sce.store import KnowledgeStore
from core.sce.engine import SCEngine
from core.sce.strategies import BUILTIN, Context, causal_evidence
from core.sce.view import GraphView


class CausalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeStore(Path(self.tmp.name) / "knowledge.jsonl")
        self.ids = {k: self.store.concept(k, k.upper())["concept_id"] for k in "abcd"}

    def tearDown(self):
        self.tmp.cleanup()

    def edge(self, a, b, roots, counter=()):
        link = self.store.link(self.ids[a], "leads_to", self.ids[b], causal=True)
        for i, root in enumerate(roots):
            self.store.add_evidence(link["record_id"], "support", f"{a}{b}s{i}{root}", root_source_id=root)
        for i, root in enumerate(counter):
            self.store.add_evidence(link["record_id"], "counter", f"{a}{b}c{i}{root}", root_source_id=root)
        return link

    def run_strategy(self):
        view = GraphView(self.store)
        return causal_evidence(Context(view, self.ids["a"], llm=None))

    def test_independent_paths_produce_hypothesis_not_fact(self):
        self.edge("a", "b", ("root-1",)); self.edge("b", "d", ("root-1",))
        self.edge("a", "c", ("root-2",)); self.edge("c", "d", ("root-2",))
        found = self.run_strategy()
        item = next(x for x in found if self.ids["d"] in x.concepts)
        self.assertEqual(item.kind, "hypothesis")
        self.assertTrue(item.causal)
        self.assertIn("независимыми", item.text)

    def test_shared_root_paths_only_open_question(self):
        for a, b in (("a", "b"), ("b", "d"), ("a", "c"), ("c", "d")):
            self.edge(a, b, ("same-root",))
        found = self.run_strategy()
        item = next(x for x in found if self.ids["d"] in x.concepts)
        self.assertEqual(item.kind, "question")
        self.assertIn("общего корневого", item.text)

    def test_single_path_only_open_question(self):
        self.edge("a", "b", ("root-1",)); self.edge("b", "d", ("root-1",))
        found = self.run_strategy()
        item = next(x for x in found if self.ids["d"] in x.concepts)
        self.assertEqual(item.kind, "question")
        self.assertNotIn((self.ids["a"], self.ids["d"]), [x.pair for x in found])

    def test_conflicted_edge_is_not_used(self):
        self.edge("a", "b", ("support",), counter=("counter",))
        self.edge("b", "d", ("root",))
        found = self.run_strategy()
        self.assertFalse(any(self.ids["d"] in x.concepts for x in found))

    def test_partial_overlap_can_still_find_an_independent_pair(self):
        self.edge("a", "b", ("r1", "shared")); self.edge("b", "d", ("r1", "shared"))
        self.edge("a", "c", ("shared", "r2")); self.edge("c", "d", ("shared", "r2"))
        # Third route is independent from both previous paths.
        self.store.concept("e", "E")
        self.ids["e"] = self.store.concepts[next(k for k,v in self.store.concepts.items() if v["key"] == "e")]["concept_id"]
        self.edge("a", "e", ("r3",)); self.edge("e", "d", ("r3",))
        found = self.run_strategy()
        item = next(x for x in found if self.ids["d"] in x.concepts)
        self.assertEqual(item.kind, "hypothesis")

    def test_existing_direct_relation_is_not_duplicated(self):
        self.edge("a", "b", ("r1",)); self.edge("b", "d", ("r1",))
        self.edge("a", "c", ("r2",)); self.edge("c", "d", ("r2",))
        self.edge("a", "d", ("direct",))
        found = self.run_strategy()
        self.assertFalse(any(self.ids["d"] in x.concepts for x in found))

    def test_non_causal_association_does_not_hide_missing_causal_relation(self):
        self.edge("a", "b", ("r1",)); self.edge("b", "d", ("r1",))
        self.edge("a", "c", ("r2",)); self.edge("c", "d", ("r2",))
        association = self.store.link(self.ids["a"], "associated_with", self.ids["d"], causal=False)
        self.store.add_evidence(association["record_id"], "support", "assoc", root_source_id="association-root")
        found = self.run_strategy()
        item = next(x for x in found if self.ids["d"] in x.concepts)
        self.assertEqual(item.kind, "hypothesis")
        self.assertTrue(item.causal)

    def test_derived_only_evidence_is_quarantined(self):
        link = self.store.link(self.ids["a"], "leads_to", self.ids["b"], causal=True)
        self.store.add_evidence(link["record_id"], "support", "derived-1",
                                root_source_id="derived-root", source_kind="derived")
        self.edge("b", "d", ("r2",))
        found = self.run_strategy()
        self.assertFalse(any(self.ids["d"] in x.concepts for x in found))

    def test_sce_engine_runs_without_llm_and_keeps_result_unverified(self):
        engine = SCEngine(Path(self.tmp.name) / "engine", llm=None)
        ids = {k: engine.store.concept(k, k.upper())["concept_id"] for k in "abcd"}
        def edge(a, b, root):
            link = engine.store.link(ids[a], "leads_to", ids[b], causal=True)
            engine.store.add_evidence(link["record_id"], "support", f"{a}{b}{root}", root_source_id=root)
        edge("a", "b", "path-1"); edge("b", "d", "path-1")
        edge("a", "c", "path-2"); edge("c", "d", "path-2")
        thoughts = engine.think(steps=1, focus=ids["a"], strategy="causal_evidence")
        self.assertIsNone(engine.llm)
        self.assertEqual(len(thoughts), 1)
        self.assertEqual(thoughts[0].strategy, "causal_evidence")
        self.assertTrue(thoughts[0].hypotheses)
        record = engine.store.get(thoughts[0].hypotheses[0])
        self.assertNotIn(record.status, ("SUPPORTED", "VALIDATED"))
        self.assertEqual(record.context.get("origin"), "reasoning:causal_evidence")

    def test_strategy_is_registered_and_llm_free(self):
        self.assertIn("causal_evidence", {s.name for s in BUILTIN})
        self.edge("a", "b", ("root-1",)); self.edge("b", "d", ("root-1",))
        # The strategy receives no language-model callback and runs deterministically.
        first = self.run_strategy()
        second = self.run_strategy()
        self.assertEqual([(x.kind, x.text, x.basis) for x in first],
                         [(x.kind, x.text, x.basis) for x in second])

if __name__ == "__main__":
    unittest.main()
