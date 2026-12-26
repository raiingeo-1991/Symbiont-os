"""SCE в разговоре: честность ответа, замечания о противоречиях, подсказки."""

import tempfile
import unittest
from pathlib import Path

import symbiont_core as core
from core.sce.config import Config
from core.sce.dialogue import Dialogue
from core.sce.store import KnowledgeStore


class DialogueUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = KnowledgeStore(Path(self.tmp.name) / "k.jsonl")
        self.d = Dialogue(self.store, Config(self.store))

    def tearDown(self):
        self.tmp.cleanup()

    def say(self, i, text, source="human"):
        return self.d.ingest_message(f"mem-{i}", text, source=source)

    def test_owner_only_knowledge_is_labelled(self):
        self.say(1, "Насос Гамма греется, фильтр Альфа забит")
        self.say(2, "Насос Гамма снова греется, фильтр Альфа грязный")
        lines = self.d.context_for("Что с насосом Гамма?")
        self.assertTrue(lines)
        self.assertIn("только с твоих слов (2 раза)", lines[0])

    def test_question_is_not_an_observation(self):
        self.say(1, "Что с насосом Гамма и фильтром Альфа?")
        self.assertEqual(len(self.store.links), 0)

    def test_conflict_is_noticed_once(self):
        self.say(1, "Насос Гамма греется, фильтр Альфа забит")
        self.say(2, "Датчик: насос Гамма и фильтр Альфа рядом", source="mic")
        notes = self.say(3, "Насос Гамма греется, но с фильтром Альфа это не связано")
        self.assertIn("расходится", notes.text())
        again = self.say(4, "С фильтром Альфа насос Гамма не связан")
        self.assertEqual(again.text(), "")          # уже оспорено — не повторяет

    def test_proactive_hint(self):
        self.assertIsNone(self.d.proactive_hint())
        self.say(1, "Насос Гамма греется, фильтр Альфа забит")
        self.say(2, "Насос Гамма снова греется, фильтр Альфа грязный")
        self.assertIn("только с твоих слов", self.d.proactive_hint())


class CaptureLLM:
    name = "fake"

    def __init__(self):
        self.prompts = []

    def is_available(self):
        return True

    def chat(self, messages, timeout=60):
        self.prompts.append(messages)
        return "ответ модели"

    def list_models(self):
        return []


class CoreConversationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sym = core.Symbiont(Path(self.tmp.name), show_recovery_phrase=False)

    def tearDown(self):
        self.assertTrue(self.sym.close())
        self.tmp.cleanup()

    def test_without_llm_answer_shows_reliability_only_for_questions(self):
        r1 = self.sym.converse("Насос Гамма сильно греется, фильтр Альфа забит")
        self.assertNotIn("насколько надёжно", r1["response"])
        r2 = self.sym.converse("Что с насосом Гамма?")
        self.assertNotIn("упоминаются вместе", r2["response"])      # встретились в одной фразе — это не ответ
        r3 = self.sym.converse("Насколько надёжно ты знаешь о насосе Гамма?")
        self.assertIn("только с твоих слов", r3["response"])

    def test_contradiction_note_in_reply(self):
        self.sym.converse("Насос Гамма греется, фильтр Альфа забит")
        self.sym.memory.remember("Датчик: насос Гамма и фильтр Альфа рядом", source="mic")
        self.sym.sce.observe()
        r = self.sym.converse("Насос Гамма греется, но с фильтром Альфа это не связано")
        self.assertIn("Замечу", r["response"])
        self.assertTrue(r.get("sce_note"))

    def test_llm_prompt_carries_reliability(self):
        llm = CaptureLLM()
        self.sym.mind.llm = llm
        self.sym.converse("Насос Гамма сильно греется, фильтр Альфа забит")
        self.sym.converse("Насколько ты уверен насчёт насоса Гамма?")
        system = llm.prompts[-1][0]["content"]
        self.assertIn("Надёжность знаний", system)
        self.assertIn("только с твоих слов", system)

    def test_settings_turn_it_off(self):
        cfg = self.sym.sce.config
        cfg.set("dialogue.notes", False, by="owner")
        cfg.set("dialogue.context", False, by="owner")
        self.sym.converse("Насос Гамма сильно греется, фильтр Альфа забит")
        r = self.sym.converse("Что с насосом Гамма?")
        self.assertNotIn("насколько надёжно", r["response"])
        self.assertEqual(len(self.sym.sce.store.links), 0)

    def test_proactive_uses_hint_without_llm(self):
        self.sym.converse("Насос Гамма сильно греется, фильтр Альфа забит")
        self.sym.converse("Насос Гамма опять греется, фильтр Альфа грязный")
        msg = self.sym.mind.think_proactive()
        self.assertIn("насос Гамма", msg)


if __name__ == "__main__":
    unittest.main()
