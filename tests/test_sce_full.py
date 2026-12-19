"""SCE целиком: шкаф, стратегии, сценарии, экспериментальная среда, движок, ядро."""

import json
import tempfile
import unittest
from pathlib import Path

from core.sce.config import Config
from core.sce.engine import SCEngine, SCEWorker
from core.sce.lab import Lab
from core.sce.scenarios import PERMITS_ACTION, Scenarios, chain_predictions
from core.sce.self_model import SelfModel
from core.sce.store import KnowledgeStore
from core.sce.strategies import BUILTIN, Context, Strategies
from core.sce.structure import Structure
from core.sce.view import GraphView


def world(store):
    """Небольшой мир: причинная цепочка, группа ассоциаций, похожие понятия."""
    c = {k: store.concept(k, n)["concept_id"] for k, n in [
        ("pump", "насос Гамма"), ("filter", "фильтр Альфа"), ("boiler", "котёл Бета"),
        ("heat", "перегрев"), ("server", "сервер Омега"), ("disk", "диск Дельта"),
        ("backup", "копия Сигма"), ("valve", "клапан Тау"),
    ]}

    def link(a, b, relation="упоминаются вместе", causal=False, roots=("owner", "mic"), counter=()):
        lk = store.link(c[a], relation, c[b], causal=causal)
        for i, r in enumerate(roots):
            store.add_evidence(lk["record_id"], "support", f"m-{a}-{b}-{i}", root_source_id=r)
        for r in counter:
            store.add_evidence(lk["record_id"], "counter", f"x-{a}-{b}-{r}", root_source_id=r)
        return lk

    links = {
        "filter>pump": link("filter", "pump", "влияет на", causal=True),
        "pump>heat": link("pump", "heat", "влияет на", causal=True),
        "heat>boiler": link("heat", "boiler", "влияет на", causal=True, roots=("owner",)),
        "pump~filter": link("pump", "filter"),
        "pump~valve": link("pump", "valve"),
        "filter~valve": link("filter", "valve"),
        "server~disk": link("server", "disk"),
        "disk~backup": link("disk", "backup"),
        "server~backup": link("server", "backup", counter=("tech",)),
        # Треугольник причин: если спрятать прямую связь, её можно вывести по цепочке.
        "server>disk": link("server", "disk", "влияет на", causal=True),
        "disk>backup": link("disk", "backup", "влияет на", causal=True),
        "server>backup": link("server", "backup", "влияет на", causal=True),
    }
    return c, links


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.store = KnowledgeStore(self.dir / "k.jsonl")
        self.c, self.links = world(self.store)

    def tearDown(self):
        self.tmp.cleanup()


class StructureTests(Base):
    def test_organize_creates_sections_without_losing_history(self):
        s = Structure(self.store)
        changes = s.organize()
        self.assertTrue(any("создано отделение" in x for x in changes))
        level1 = [x for x in s.sections().values() if x.level == 1]
        self.assertEqual(len(level1), 2)
        pump_sections = s.sections_of(self.c["pump"])
        self.assertTrue(pump_sections)
        self.assertNotEqual(s.section_key(self.c["pump"]), s.section_key(self.c["server"]))
        # Повтор ничего не ломает и не дублирует.
        s.organize()
        self.assertEqual(len([x for x in s.sections().values() if x.level == 1]), 2)

    def test_merge_and_unplace_keep_history(self):
        s = Structure(self.store)
        a = s.create("A", {self.c["pump"], self.c["filter"]}, reason="тест")
        b = s.create("B", {self.c["valve"]}, reason="тест")
        s.unplace(self.c["filter"], a, "ошибочно")
        s.merge(b, a, "слить")
        everything = s.sections(include_inactive=True)
        self.assertEqual(everything[b].merged_into, a)
        self.assertIn(self.c["filter"], everything[a].former_members)
        self.assertIn(self.c["valve"], s.sections()[a].members)
        self.assertNotIn(b, s.sections())
        self.assertTrue(any("влито" in h for h in everything[b].history))
        restored = Structure(KnowledgeStore(self.dir / "k.jsonl"))
        self.assertEqual(restored.sections(include_inactive=True)[b].merged_into, a)

    def test_cross_links_and_areas(self):
        s = Structure(self.store)
        a = s.create("Машины", {self.c["pump"], self.c["filter"], self.c["valve"]})
        b = s.create("Тепло", {self.c["heat"], self.c["boiler"]})
        cross = s.cross_links()
        self.assertTrue(any({sa, sb} == {a, b} for _, sa, sb in cross))
        changes = s.organize()
        areas = [x for x in s.sections().values() if x.level == 2]
        self.assertTrue(areas or any("область" in c for c in changes) or len(cross) < 2)


class StrategyTests(Base):
    def ctx(self, focus=None, **kw):
        return Context(GraphView(self.store), self.c.get(focus) if focus else None, **kw)

    def go(self, name, focus=None, **kw):
        strategy = {s.name: s for s in BUILTIN}[name]
        return strategy.run(self.ctx(focus, **kw))

    def test_causal_chain(self):
        found = self.go("causal", "filter")
        self.assertTrue(any(i.pair == (self.c["filter"], self.c["heat"]) and i.causal for i in found))

    def test_backward_analysis(self):
        found = self.go("backward", "heat")
        self.assertTrue(any(self.c["pump"] in i.concepts for i in found))

    def test_associative_and_analogy(self):
        assoc = self.go("associative", "pump")
        self.assertTrue(all(not GraphView(self.store).connected(*i.pair) for i in assoc if i.pair))
        analogy = self.go("analogy", "pump")
        for i in analogy:
            self.assertIn("похоже", i.text)

    def test_contradictions_and_assumptions(self):
        self.assertTrue(any("оспорена" in i.text for i in self.go("contradictions")))
        assumptions = self.go("assumptions")
        self.assertFalse(any(self.links["pump~filter"]["link_id"] in i.links for i in assumptions))

    def test_thought_experiment_names_downstream(self):
        found = self.go("thought_experiment")
        self.assertTrue(found)
        self.assertTrue(any("без опоры" in i.text for i in found))

    def test_scenario_strategy(self):
        found = self.go("scenario", "pump", scenario_builder=chain_predictions)
        self.assertTrue(any("перегрев" in i.text for i in found))

    def test_llm_only_proposes_known_concepts(self):
        def fake_llm(prompt):
            return "клапан Тау | часто рядом\nНЛО | выдумка\nфильтр Альфа | уже связан"
        found = self.go("llm", "heat", llm=fake_llm)
        names = " ".join(i.text for i in found)
        self.assertIn("клапан Тау", names)
        self.assertNotIn("НЛО", names)

    def test_choice_learns_per_context(self):
        st = Strategies(self.store, Config(self.store))
        first = st.choose("ctx", llm_available=False)
        self.assertEqual(first.name, sorted(s.name for s in BUILTIN if s.name != "llm")[0])
        for name in [s.name for s in BUILTIN if s.name != "llm"]:
            st.store.emit("strategy.tried", {"strategy": name, "context": "ctx"})
        r1 = self.store.create("h1", "hyp:a|assoc|b")
        st.record_produced("causal", r1.record_id, "ctx")
        st.record_outcome(r1.record_id, "confirmed")
        r2 = self.store.create("h2", "hyp:c|assoc|d")
        st.record_produced("analogy", r2.record_id, "ctx")
        st.record_outcome(r2.record_id, "refuted")
        self.assertEqual(st.choose("ctx", llm_available=False).name, "causal")
        self.assertNotEqual(st.choose("другой", llm_available=False).name, "causal")  # там ещё не пробовали

    def test_composed_strategy_is_experimental(self):
        st = Strategies(self.store, Config(self.store))
        s = st.compose("causal", "associative")
        self.assertTrue(s.experimental)
        self.assertFalse(st.is_active(s.name))
        again = Strategies(KnowledgeStore(self.dir / "k.jsonl"), Config(self.store))
        self.assertIn(s.name, again.all())


class ScenarioTests(Base):
    def test_horizons_uncertainty_and_counterfactual(self):
        view = GraphView(self.store)
        preds = chain_predictions(view, self.c["filter"])
        by_concept = {p["concept_id"]: p for p in preds}
        self.assertEqual(by_concept[self.c["pump"]]["horizon"], "краткосрочно")
        self.assertEqual(by_concept[self.c["heat"]]["horizon"], "среднесрочно")
        self.assertEqual(by_concept[self.c["boiler"]]["horizon"], "долгосрочно")
        self.assertEqual(by_concept[self.c["boiler"]]["uncertainty"], "высокая")
        sc = Scenarios(self.store)
        ids = sc.build(view, self.c["filter"])
        self.assertEqual(len(ids), 2)
        variants = [sc.all()[i]["variant"] for i in ids]
        self.assertTrue(any("неверна" in v for v in variants))
        self.assertFalse(PERMITS_ACTION)
        self.assertTrue(all(sc.all()[i]["permits_action"] is False for i in ids))

    def test_reality_check_feeds_back(self):
        view = GraphView(self.store)
        sc = Scenarios(self.store)
        sid = sc.build(view, self.c["filter"])[0]
        preds = {p["concept_id"]: p["pid"] for p in sc.all()[sid]["predictions"]}
        me = SelfModel(self.store)
        stats = sc.resolve(sid, {preds[self.c["pump"]]: "happened", preds[self.c["heat"]]: "not_happened"},
                           by="owner", self_model=me)
        self.assertEqual(stats["checks_added"], 1)          # только прямой прогноз = проверка связи
        record = self.store.get(self.links["filter>pump"]["record_id"])
        self.assertEqual(record.status, "VALIDATED")
        acc = sc.accuracy()
        self.assertEqual(acc["горизонт: краткосрочно"]["сбылось"], 1)
        labels = {r["capability"]: r["label"] for r in me.describe()}
        self.assertIn("прогноз: среднесрочно", labels)

    def test_llm_scenario_is_marked(self):
        sc = Scenarios(self.store)
        ids = sc.build(GraphView(self.store), self.c["pump"], llm=lambda p: "авария\nрост расходов")
        llm_sc = [sc.all()[i] for i in ids if "языковой" in sc.all()[i]["variant"]]
        self.assertTrue(llm_sc)
        self.assertTrue(all(p["uncertainty"] == "высокая" and p["source"] == "llm"
                            for p in llm_sc[0]["predictions"]))


class LabTests(Base):
    def setUp(self):
        super().setUp()
        self.config = Config(self.store)
        self.strategies = Strategies(self.store, self.config)
        self.lab = Lab(self.store, self.strategies, self.config)

    def knowledge_state(self):
        return json.dumps({r.record_id: (r.status, len(r.evidence), len(r.checks))
                           for r in self.store.find()}, sort_keys=True)

    def test_experiment_is_reproducible_and_harmless(self):
        before = self.knowledge_state()
        a = self.lab.run("causal", seed=3)
        b = self.lab.run("causal", seed=3)
        self.assertEqual(a["result"], b["result"])
        self.assertEqual(a["hidden_links"], b["hidden_links"])
        self.assertEqual(self.knowledge_state(), before)
        for key in ("hypothesis", "data", "conditions", "strategy", "result", "errors", "limits", "reproducible"):
            self.assertIn(key, a)

    def test_retro_check_finds_hidden_causal_link(self):
        found = False
        for seed in range(1, 30):
            r = self.lab.run("causal", seed=seed)["result"]
            if r["hits"]:
                found = True
                break
        self.assertTrue(found)

    def test_proposal_requires_owner_and_can_be_rolled_back(self):
        s = self.strategies.compose("causal", "associative")
        pid = self.lab.propose("activate_strategy", f"strategy.{s.name}.active", True, why="тест")
        with self.assertRaises(PermissionError):
            self.lab.decide(pid, True, by="sce")
        with self.assertRaises(PermissionError):
            self.lab.apply(pid, by="owner")          # не одобрено
        self.lab.decide(pid, True, by="owner")
        self.lab.apply(pid, by="owner")
        self.assertTrue(self.strategies.is_active(s.name))
        result = self.lab.verify(pid)
        self.assertIn("ok", result)
        self.lab.rollback(pid, by="owner")
        self.assertFalse(self.strategies.is_active(s.name))
        log = self.lab.proposals()[pid]["log"]
        self.assertTrue(any("откат" in x for x in log))
        self.assertEqual(len(self.config.history(f"strategy.{s.name}.active")), 2)

    def test_verification_without_baseline_is_unverifiable_not_success(self):
        pid = self.lab.propose(
            "activate_strategy", "strategy.causal.active", True,
            why="проверка без исходных экспериментов",
        )
        self.lab.decide(pid, True, by="owner")
        self.lab.apply(pid, by="owner")

        result = self.lab.verify(pid)

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "UNVERIFIABLE")
        self.assertEqual(self.lab.proposals()[pid]["state"], "verification_unverifiable")
        self.lab.rollback(pid, by="owner")
        self.assertFalse(self.strategies.is_active("causal"))

    def test_config_change_is_not_claimed_verified_without_specialized_checker(self):
        pid = self.lab.propose("set_config", "worker.steps_per_tick", 3, why="тест")
        self.lab.decide(pid, True, by="owner")
        self.lab.apply(pid, by="owner")

        result = self.lab.verify(pid)

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "UNVERIFIABLE")
        self.assertIn("специализированного", result["reason"])
        self.lab.rollback(pid, by="owner")

    def test_delegation(self):
        pid = self.lab.propose("set_config", "worker.steps_per_tick", 3, why="тест")
        with self.assertRaises(PermissionError):
            self.lab.decide(pid, True, by="delegated:sce")
        self.config.set("delegate.set_config", True, by="owner")
        self.lab.decide(pid, True, by="delegated:sce")
        self.lab.apply(pid, by="delegated:sce")
        self.assertEqual(self.config.get("worker.steps_per_tick"), 3)

    def test_config_cannot_be_changed_by_sce_itself(self):
        with self.assertRaises(PermissionError):
            self.config.set("cycle.daily_budget", 1000, by="sce")


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        from core.event_journal import EventJournal
        from core.memory_vault import MemoryVault
        self.vault = MemoryVault(self.dir / "memory.sqlite3", EventJournal(self.dir / "events.log"))
        for text in ("Насос Гамма греется, фильтр Альфа забит",
                     "Фильтр Альфа и клапан Тау стоят рядом",
                     "Насос Гамма греется второй день",
                     "если насос Гамма перегрет, котёл Бета останавливается"):
            self.vault.remember(text, source="human")

    def tearDown(self):
        self.vault.close()
        self.tmp.cleanup()

    def engine(self, llm=None):
        return SCEngine(self.dir / "sce", memory_path=self.dir / "memory.sqlite3", llm=llm)

    def test_observe_think_and_budget(self):
        e = self.engine()
        report, _ = e.observe()
        self.assertTrue(report.memory_unchanged)
        e.config.set("cycle.daily_budget", 3, by="owner")
        thoughts = e.think(10)
        self.assertLessEqual(len(thoughts), 3)
        self.assertEqual(e.budget_left(), 0)
        self.assertEqual(e.think(1), [])

    def test_hypothesis_confirmed_by_new_independent_data(self):
        e = self.engine()
        e.observe()
        view = e.view()
        hyp = None
        for _ in range(6):
            for t in e.think(1, strategy="associative"):
                hyp = hyp or (t.hypotheses[0] if t.hypotheses else None)
        self.assertIsNotNone(hyp)
        link = next(l for l in e.store.links.values() if l["record_id"] == hyp)
        self.assertTrue(link["origin"].startswith("reasoning:"))
        self.assertTrue(link["parents"])                       # родилась из связей
        a = view.concepts[link["a"]]["name"]
        b = view.concepts[link["b"]]["name"]
        self.vault.remember(f"{a.capitalize()} и {b} рядом", source="human")
        self.vault.remember(f"Датчик: {a} и {b} вместе", source="mic")
        e.observe()
        outcomes = [ev for ev in e.store.events("strategy") if ev["type"] == "strategy.outcome"]
        self.assertTrue(any(ev["data"]["record_id"] == hyp and ev["data"]["outcome"] == "confirmed"
                            for ev in outcomes))

    def test_llm_used_only_as_proposer_and_not_in_background(self):
        calls = []

        class FakeProvider:
            def is_available(self):
                return True

            def chat(self, messages, timeout=60):
                calls.append(messages[0]["content"])
                return "клапан Тау | рядом"

        e = self.engine(llm=lambda: FakeProvider())
        e.observe()
        e.think(1, background=True, strategy="llm")
        self.assertEqual(calls, [])                         # в фоне LLM выключена
        thoughts = e.think(1, strategy="llm", focus=e.view().find_concept("котёл Бета")
                           or e.view().find_concept("котел Бета"))
        self.assertTrue(calls)
        for rid in [h for t in thoughts for h in t.hypotheses]:
            r = e.store.get(rid)
            self.assertNotIn(r.status, ("SUPPORTED", "VALIDATED"))
            self.assertTrue(all(ev.quarantine_reason() for ev in r.evidence))

    def test_worker_tick_and_stop(self):
        e = self.engine()
        w = SCEWorker(e)
        thoughts = w.tick()
        self.assertIsNone(w.last_error)
        self.assertTrue(thoughts)
        e.config.set("worker.interval_seconds", 3600, by="owner")
        self.assertTrue(w.start())
        self.assertTrue(w.is_running())
        self.assertTrue(w.stop())
        self.assertFalse(w.is_running())


class CoreIntegrationTests(unittest.TestCase):
    def test_symbiont_has_sce_and_shell_command(self):
        import io
        import contextlib
        import symbiont_core as core
        with tempfile.TemporaryDirectory() as tmp:
            sym = core.Symbiont(Path(tmp), show_recovery_phrase=False)
            try:
                self.assertIsNotNone(sym.sce, getattr(sym, "_sce_error", None))
                sym.remember("Насос Гамма греется, фильтр Альфа забит")
                shell = core.Shell(sym)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    shell._cmd_sce("наблюдать")
                    shell._cmd_sce("думать 2")
                    shell._cmd_sce("связи")
                    shell._cmd_sce("")
                text = out.getvalue()
                self.assertIn("Память не изменилась", text)
                self.assertIn("насос Гамма", text)
                sym.sce_worker.start()
            finally:
                self.assertTrue(sym.close())
            self.assertFalse(sym.sce_worker.is_running())
            self.assertTrue((Path(tmp) / "sce" / "knowledge.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
