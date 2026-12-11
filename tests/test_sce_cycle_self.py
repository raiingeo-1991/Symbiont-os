import tempfile
import unittest
from pathlib import Path

from core.sce.cycle import ThinkingCycle
from core.sce.self_model import ASSUMED, CONFIRMED, DISPUTED, UNKNOWN_LABEL, SelfModel
from core.sce.store import KnowledgeStore


class CycleTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeStore(Path(self.tmp.name) / "k.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def test_law_and_safety_go_first(self):
        other = self.store.create("Прочий вопрос", "прочее")
        law = self.store.create("Возможное нарушение Закона", "закон")
        self.store.open_research(other.record_id, priority=2)
        self.store.open_research(law.record_id, priority=0)
        report = ThinkingCycle(self.store).run_once()
        self.assertEqual(report.record_id, law.record_id)

    def test_budget_limits_thinking(self):
        for i in range(5):
            r = self.store.create(f"Вопрос {i}", f"тема {i}")
            self.store.open_research(r.record_id)
        cycle = ThinkingCycle(self.store, daily_budget=2)
        reports = cycle.run(max_steps=10)
        self.assertEqual(len(reports), 2)
        self.assertEqual(cycle.budget_left(), 0)
        self.assertIsNone(cycle.run_once())

    def test_each_item_once_per_run(self):
        a = self.store.create("A", "a")
        b = self.store.create("B", "b")
        self.store.open_research(a.record_id)
        self.store.open_research(b.record_id)
        reports = ThinkingCycle(self.store).run(max_steps=10)
        self.assertEqual(sorted(r.record_id for r in reports), sorted([a.record_id, b.record_id]))

    def test_settled_research_is_closed(self):
        r = self.store.create("Проверено", "тема")
        self.store.add_evidence(r.record_id, "support", "a")
        self.store.add_check(r.record_id, "реальная проверка", True)
        self.store.open_research(r.record_id)
        report = ThinkingCycle(self.store).run_once()
        self.assertTrue(report.closed)
        self.assertFalse(self.store.get(r.record_id).research_open)

    def test_open_question_stays_open_with_questions(self):
        r = self.store.create("Гипотеза", "тема", kind="hypothesis")
        self.store.open_research(r.record_id, "почему?")
        report = ThinkingCycle(self.store).run_once()
        self.assertFalse(report.closed)
        self.assertTrue(report.open_questions)
        self.assertTrue(self.store.get(r.record_id).research_open)


class SelfModelTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeStore(Path(self.tmp.name) / "k.jsonl")
        self.me = SelfModel(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def labels(self):
        return {row["capability"]: row["label"] for row in self.me.describe()}

    def test_claim_alone_is_unknown(self):
        self.me.claim("перевод ru-en", "Умею переводить с русского на английский")
        self.assertEqual(self.labels()["перевод ru-en"], UNKNOWN_LABEL)

    def test_simulation_is_not_proof(self):
        self.me.record_attempt("анализ таблиц", True, "песочница", simulated=True)
        self.assertEqual(self.labels()["анализ таблиц"], UNKNOWN_LABEL)

    def test_real_success_confirms(self):
        self.me.record_attempt("перевод ka-pl", True, "владелец проверил")
        self.assertEqual(self.labels()["перевод ka-pl"], CONFIRMED)

    def test_failure_after_success_is_kept(self):
        self.me.record_attempt("перевод tr-pl", True, "первый заказ")
        self.me.record_attempt("перевод tr-pl", False, "юридический текст, ошибки")
        row = [r for r in self.me.describe() if r["capability"] == "перевод tr-pl"][0]
        self.assertEqual(row["label"], DISPUTED)
        self.assertEqual(row["real_failures"], "1")
        self.assertNotEqual(row["label"], ASSUMED)


if __name__ == "__main__":
    unittest.main()
