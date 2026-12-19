"""Эксперимент SCE v0.1, раздел 13: восемь критериев успешности."""

import tempfile
import unittest
from pathlib import Path

from core.event_journal import EventJournal
from core.memory_vault import MemoryVault
from core.sce.knowledge import KnowledgeError
from core.sce.links import explain, strength
from core.sce.observer import ASSOCIATION, RULE, _kind_and_root, memory_fingerprint, observe
from core.sce.store import KnowledgeStore, SCEStoreError

BASE = [
    ("Насос Гамма сильно греется, фильтр Альфа забит", "human"),
    ("Насос Гамма греется второй день, фильтр Альфа давно не меняли", "human"),
    ("если давление насоса Гамма выше 3 бар, котёл Бета останавливается", "human"),
    ("Сервер Омега перезагрузился ночью", "human"),
    ("Похоже, насос Гамма и фильтр Альфа связаны", "reflection"),
]


class ObserverExperimentTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.memory_path = self.dir / "memory.sqlite3"
        self.vault = MemoryVault(self.memory_path, EventJournal(self.dir / "events.log"))
        self.ids = [self.vault.remember(t, source=s) for t, s in BASE]
        self.store_path = self.dir / "sce" / "knowledge.jsonl"
        self.store = KnowledgeStore(self.store_path)

    def tearDown(self):
        self.vault.close()
        self.tmp.cleanup()

    def link_between(self, a_word, b_word, relation=ASSOCIATION):
        for link_id, link in self.store.links.items():
            names = {self.store.concepts[link["a"]]["name"].lower(), self.store.concepts[link["b"]]["name"].lower()}
            if link["relation"] == relation and any(a_word in n for n in names) and any(b_word in n for n in names):
                return link_id
        self.fail(f"нет связи {a_word} — {b_word}")

    # 1. Происхождение каждого вывода можно восстановить.
    def test_1_provenance_is_reconstructable(self):
        observe(self.memory_path, self.store)
        memory_ids = {m.memory_id for m in self.vault.all_memories(limit=100)} \
            if hasattr(self.vault, "all_memories") else set()
        for link in self.store.links.values():
            record = self.store.get(link["record_id"])
            self.assertTrue(record.evidence)
            for e in record.evidence:
                self.assertTrue(e.source_id.startswith("mem-"))
                if memory_ids:
                    self.assertIn(e.source_id, memory_ids)
        text = "\n".join(explain(self.store, self.link_between("гамма", "альфа")))
        self.assertIn("mem-", text)

    # 2. Понятия и связи не смешиваются.
    def test_2_concepts_and_links_are_separate(self):
        observe(self.memory_path, self.store)
        self.assertTrue(self.store.concepts)
        self.assertTrue(self.store.links)
        concept_ids = set(self.store.concepts)
        for link in self.store.links.values():
            self.assertNotIn(link["link_id"], concept_ids)
            self.assertIn(link["a"], concept_ids)
            self.assertIn(link["b"], concept_ids)
            self.assertTrue(self.store.get(link["record_id"]).subject.startswith("link:"))
        for record in self.store.find():
            self.assertNotIn(record.record_id, concept_ids)

    # 3. Противоречия не скрываются.
    def test_3_contradictions_are_visible(self):
        observe(self.memory_path, self.store)
        self.vault.remember("Насос Гамма греется, но с фильтром Альфа это не связано", source="mic")
        self.vault.remember("Насос Гамма греется при фильтре Альфа", source="mic")
        report = observe(self.memory_path, self.store)
        link_id = self.link_between("гамма", "альфа")
        self.assertEqual(strength(self.store, link_id).level, "оспорена")
        self.assertIn(link_id, report.conflicts)
        self.assertIn("опровержений: 1", "\n".join(explain(self.store, link_id)))

    # 4. Неопределённость сохраняется.
    def test_4_uncertainty_is_kept(self):
        observe(self.memory_path, self.store)
        link_id = self.link_between("гамма", "альфа")
        s = strength(self.store, link_id)
        self.assertEqual(s.status, "UNKNOWN")       # всё со слов одного владельца
        self.assertEqual(s.independent_sources, 1)
        self.assertEqual(s.level, "повторяется")    # но повторение видно
        rule_link = self.link_between("гамма", "бета", relation=RULE)
        self.assertEqual(self.store.get(self.store.links[rule_link]["record_id"]).status, "UNKNOWN")

    # 5. Новые данные могут изменить старый вывод.
    def test_5_new_data_changes_old_conclusion(self):
        observe(self.memory_path, self.store)
        link_id = self.link_between("гамма", "альфа")
        self.vault.remember("Датчик показал: насос Гамма горячий, фильтр Альфа в грязи", source="mic")
        report = observe(self.memory_path, self.store)
        self.assertEqual(strength(self.store, link_id).status, "SUPPORTED")
        self.assertIn(link_id, [x[0] for x in report.stronger])

    # 6. Слабые связи можно пересматривать без потери истории.
    def test_6_revision_keeps_history(self):
        observe(self.memory_path, self.store)
        before = self.store_path.read_bytes()
        link_id = self.link_between("гамма", "альфа")
        record_id = self.store.links[link_id]["record_id"]
        events_before = len(self.store.history(record_id))
        self.store.retract(record_id, "владелец: связь ошибочна")
        self.assertEqual(strength(self.store, link_id).level, "отозвана")
        self.assertTrue(self.store_path.read_bytes().startswith(before))
        self.assertGreater(len(self.store.history(record_id)), events_before)
        self.assertEqual(len(self.store.get(record_id).evidence), 3)

    # 7. Результат можно повторить.
    def test_7_repeatable(self):
        observe(self.memory_path, self.store)
        events = self.store.snapshot()["events"]
        report = observe(self.memory_path, self.store)
        self.assertEqual(self.store.snapshot()["events"], events)   # без новых данных — ничего нового
        self.assertEqual(report.records_new, 0)
        other = KnowledgeStore(self.dir / "other.jsonl")
        observe(self.memory_path, other)

        def shape(store):
            out = set()
            for link in store.links.values():
                a, b = store.concepts[link["a"]]["key"], store.concepts[link["b"]]["key"]
                out.add((tuple(sorted((a, b))), link["relation"], store.get(link["record_id"]).status,
                         len(store.get(link["record_id"]).evidence)))
            return out
        self.assertEqual(shape(self.store), shape(other))

    # 8. Ошибка эксперимента не повреждает рабочую систему.
    def test_8_memory_is_never_modified(self):
        before = memory_fingerprint(self.memory_path)
        report = observe(self.memory_path, self.store)
        self.assertTrue(report.memory_unchanged)
        self.assertEqual(memory_fingerprint(self.memory_path), before)
        # Сломанное экспериментальное хранилище: эксперимент падает, память цела.
        self.store_path.write_text(self.store_path.read_text(encoding="utf-8").replace("UNKNOWN", "VALIDATED", 1),
                                   encoding="utf-8")
        with self.assertRaises(SCEStoreError):
            observe(self.memory_path, KnowledgeStore(self.store_path))
        self.assertEqual(memory_fingerprint(self.memory_path), before)
        # Рабочая память продолжает работать.
        self.assertTrue(self.vault.get_by_id(self.ids[0]))

    def test_negated_property_is_not_a_denied_link(self):
        observe(self.memory_path, self.store)
        record = self.store.get(self.store.links[self.link_between("гамма", "альфа")]["record_id"])
        self.assertFalse([e for e in record.evidence if e.relation == "counter"])

    def test_own_conclusions_do_not_confirm(self):
        observe(self.memory_path, self.store)
        record = self.store.get(self.store.links[self.link_between("гамма", "альфа")]["record_id"])
        derived = [e for e in record.evidence if e.source_kind == "derived"]
        self.assertTrue(derived)
        self.assertTrue(all(e.quarantine_reason() == "own_conclusion_is_not_evidence" for e in derived))

    def test_contradicting_concept_descriptions_are_kept(self):
        observe(self.memory_path, self.store)
        self.vault.remember("Насос Гамма холодный", source="mic")
        observe(self.memory_path, self.store)
        cid = self.store.concept_by_key[next(k for k in self.store.concept_by_key if "гамм" in k)]
        texts = [d["text"] for d in self.store.concepts[cid]["descriptions"]]
        self.assertTrue(any("греется" in t for t in texts))
        self.assertTrue(any("холодный" in t for t in texts))

    def test_vault_links_become_evidence(self):
        a = self.vault.remember("Котёл Бета шумит", source="human")
        b = self.vault.remember("Сервер Омега отключился", source="human")
        self.vault.link(a, b, "same_incident", 0.8)
        observe(self.memory_path, self.store)
        link_id = self.link_between("бета", "омега", relation="связаны в памяти")
        self.assertIn("same_incident", "\n".join(e.note for e in
                      self.store.get(self.store.links[link_id]["record_id"]).evidence))

    def test_owner_messages_share_one_independence_root(self):
        first = _kind_and_root("human")
        second = _kind_and_root("owner_onboarding")
        self.assertEqual(first, ("owner", "owner"))
        self.assertEqual(second, first)

    def test_sensor_source_remains_a_known_observation(self):
        self.assertEqual(
            _kind_and_root("sensor"),
            ("observation", "observation:sensor"),
        )

    def test_unknown_sources_are_quarantined(self):
        self.vault.remember(
            "Насос Гамма греется, фильтр Альфа загрязнён",
            source="unregistered_sensor",
        )
        observe(self.memory_path, self.store)
        link_id = self.link_between("гамма", "альфа")
        record = self.store.get(self.store.links[link_id]["record_id"])
        unknown = [e for e in record.evidence if e.source_kind == "unknown"]
        self.assertTrue(unknown)
        self.assertTrue(all(
            e.quarantine_reason() == "source_origin_unknown" for e in unknown
        ))
        self.assertEqual(record.status, "UNKNOWN")

    def test_unknown_source_is_not_silently_observation(self):
        self.assertEqual(
            _kind_and_root("unregistered_sensor"),
            ("unknown", "unknown:unregistered_sensor"),
        )

    def test_concept_and_link_validation(self):
        with self.assertRaises(KnowledgeError):
            self.store.concept("", "имя")
        c = self.store.concept("x", "Икс")
        with self.assertRaises(KnowledgeError):
            self.store.link(c["concept_id"], ASSOCIATION, c["concept_id"])
        d = self.store.concept("y", "Игрек")
        first = self.store.link(c["concept_id"], ASSOCIATION, d["concept_id"])
        again = self.store.link(d["concept_id"], ASSOCIATION, c["concept_id"])
        self.assertEqual(first["link_id"], again["link_id"])   # симметричная связь одна
        restored = KnowledgeStore(self.store_path)
        self.assertEqual(set(restored.links), set(self.store.links))
        self.assertEqual(set(restored.concepts), set(self.store.concepts))


if __name__ == "__main__":
    unittest.main()
