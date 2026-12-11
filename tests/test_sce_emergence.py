"""От весов к развитию связей: контекст, рождение связей, закономерности, шкала, «почему»."""

import tempfile
import unittest
from pathlib import Path

from core.event_journal import EventJournal
from core.memory_vault import MemoryVault
from core.sce.emergence import find_condition, find_patterns
from core.sce.engine import SCEngine
from core.sce.links import explain, extra_levels, strength
from core.sce.store import KnowledgeStore, link_title

RECORDS = [
    ("Насос Гамма греется, фильтр Альфа забит, клапан Тау шумит", "human"),
    ("Насос Гамма горячий, фильтр Альфа забит, клапан Тау стучит", "mic"),
    ("Насос Гамма опять греется, фильтр Альфа забит, клапан Тау шумит", "human"),
    ("Насос Гамма греется, фильтр Альфа чистый, клапан Тау тихий — с фильтром это не связано", "mic"),
]


class EmergenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.vault = MemoryVault(self.dir / "memory.sqlite3", EventJournal(self.dir / "e.log"))
        for text, source in RECORDS:
            self.vault.remember(text, source=source)
        self.engine = SCEngine(self.dir / "sce", memory_path=self.dir / "memory.sqlite3")
        self.report, self.changes = self.engine.observe()
        self.store = self.engine.store

    def tearDown(self):
        self.vault.close()
        self.tmp.cleanup()

    def base_link(self, a="фильтр", b="насос"):
        for lid, l in self.store.links.items():
            title = link_title(self.store, l).lower()
            if l["relation"] == "упоминаются вместе" and not l.get("condition") and a in title and b in title:
                return lid
        self.fail("нет связи")

    # 1. Контекст связи
    def test_conflict_gives_birth_to_conditioned_link(self):
        parent = self.base_link()
        self.assertEqual(strength(self.store, parent).level, "оспорена")
        children = [l for l in self.store.links.values() if parent in l.get("parents", [])
                    and l.get("origin") == "refinement"]
        self.assertEqual(len(children), 1)
        child = children[0]
        self.assertEqual(child["condition"], "забит")
        self.assertEqual(strength(self.store, child["link_id"]).status, "SUPPORTED")
        cond = find_condition(self.store, parent)
        self.assertEqual(cond["when_false"], "чистый")
        self.assertIn("Противоречие уточнено: верна при «забит», не верна при «чистый»",
                      "\n".join(explain(self.store, parent)))

    def test_refinement_grows_with_new_data_and_history_kept(self):
        self.vault.remember("Датчик: насос Гамма перегрет, фильтр Альфа забит", source="sensor")
        self.engine.observe()
        child = next(l for l in self.store.links.values()
                     if l.get("origin") == "refinement" and "фильтр" in link_title(self.store, l).lower()
                     and "насос" in link_title(self.store, l).lower())
        self.assertEqual(strength(self.store, child["link_id"]).independent_sources, 3)
        parent = self.store.links[child["parents"][0]]
        self.assertEqual(self.store.get(parent["record_id"]).status, "CONFLICT")   # родитель не стёрт

    # 2. Связи рождаются из связей
    def test_hypothesis_links_have_parents(self):
        self.engine.config.set("cycle.daily_budget", 50, by="owner")
        self.vault.remember("Клапан Тау стоит рядом с датчиком Сигма", source="human")
        self.vault.remember("Клапан Тау и датчик Сигма проверены", source="mic")
        self.engine.observe()
        for _ in range(8):
            self.engine.think(1, strategy="associative")
        born = [l for l in self.store.links.values() if l.get("origin", "").startswith("reasoning:")]
        self.assertTrue(born)
        for l in born:
            self.assertTrue(l["parents"])
            self.assertIn("Родилась из", "\n".join(explain(self.store, l["link_id"])))

    # 3. Закономерность становится понятием
    def test_pattern_becomes_concept(self):
        patterns = [c for c in self.store.concepts.values() if c.get("origin") == "pattern"]
        self.assertEqual(len(patterns), 1)
        p = patterns[0]
        self.assertEqual(len(p["members"]), 3)
        parts = [l for l in self.store.links.values() if l["b"] == p["concept_id"] and l["relation"] == "входит в"]
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(l["parents"] for l in parts))
        self.store.rename_concept(p["concept_id"], "засор системы охлаждения")
        again = KnowledgeStore(self.dir / "sce" / "knowledge.jsonl")
        c = again.concepts[p["concept_id"]]
        self.assertEqual(c["name"], "засор системы охлаждения")
        self.assertEqual(len(c["names"]), 2)                       # прежнее имя в истории

    def test_no_pattern_from_too_few_or_own_notes(self):
        self.assertEqual(len(find_patterns(self.store, min_support=5)), 0)
        self.vault.remember("Котёл Бета, сервер Омега и диск Дельта", source="reflection")
        self.vault.remember("Котёл Бета, сервер Омега и диск Дельта снова", source="reflection")
        self.vault.remember("Котёл Бета, сервер Омега и диск Дельта опять", source="reflection")
        self.engine.observe()
        names = [c["name"] for c in self.store.concepts.values() if c.get("origin") == "pattern"]
        self.assertFalse(any("Бета" in n for n in names))         # свои заметки не создают закономерность

    # 4. Степени развивает сам Symbiont (с одобрения владельца)
    def test_scale_grows_through_owner_approval(self):
        s = KnowledgeStore(self.dir / "scale.jsonl")
        eng = SCEngine(self.dir / "scale_sce")
        s = eng.store
        ids = [s.concept(f"k{i}", f"объект {i}")["concept_id"] for i in range(14)]
        for i in range(0, 14, 2):
            lk = s.link(ids[i], "упоминаются вместе", ids[i + 1])
            n = 2 if i < 8 else 12
            for j in range(n):
                s.add_evidence(lk["record_id"], "support", f"m{i}-{j}", root_source_id="owner")
        proposals = eng.lab.suggest_scale(min_links=6)
        self.assertEqual(len(proposals), 1)
        self.assertEqual(extra_levels(s), [])                       # сам шкалу не меняет
        with self.assertRaises(PermissionError):
            eng.lab.decide(proposals[0], True, by="sce")
        eng.lab.decide(proposals[0], True, by="owner")
        eng.lab.apply(proposals[0], by="owner")
        levels = {strength(s, lid).level for lid in s.links}
        self.assertIn("часто повторяется", levels)
        self.assertIn("повторяется", levels)
        eng.lab.rollback(proposals[0], by="owner")
        self.assertNotIn("часто повторяется", {strength(s, lid).level for lid in s.links})

    # 5. Почему стала сильнее или слабее
    def test_explanation_names_the_observation_that_changed_it(self):
        text = "\n".join(explain(self.store, self.base_link()))
        self.assertIn("ослабла (SUPPORTED → CONFLICT) после того как пришло опровержение", text)
        self.assertIn("фильтр Альфа чистый", text)
        self.assertIn("окрепла (UNKNOWN → SUPPORTED)", text)


if __name__ == "__main__":
    unittest.main()
