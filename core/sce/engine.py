"""SCE: координатор мышления (SCE v0.1, разделы 7, 11, 12, 15).

SCEngine стоит над существующими модулями и ничего в них не меняет:
- наблюдает за памятью (observer, только чтение копии);
- перестраивает «шкаф» (structure);
- думает шагами по бюджету: выбирает вопрос, стратегию, записывает гипотезы
  в очередь исследований (cycle, strategies);
- сверяет гипотезы с новыми данными и учит стратегии;
- строит сценарии будущего (scenarios);
- ставит эксперименты и готовит предложения владельцу (lab).

Мышление свободно, действия — нет: у SCE нет инструментов, сети и разрешений.
Языковая модель здесь только предлагает и никогда не считается доказательством.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.sce.config import Config
from core.sce.cycle import ThinkingCycle
from core.sce.emergence import promote_patterns, refine_conflicts
from core.sce.dialogue import Dialogue
from core.sce.knowledge import CONFLICT, REVISED, SUPPORTED, VALIDATED
from core.sce.lab import Lab
from core.sce.observer import observe
from core.sce.scenarios import Scenarios, chain_predictions
from core.sce.self_model import SelfModel
from core.sce.store import KnowledgeStore
from core.sce.strategies import Context, Strategies
from core.sce.structure import Structure
from core.sce.view import GraphView

LLM_TIMEOUT = 60.0
HYPOTHESIS_ASSOC = "возможно связано"
HYPOTHESIS_CAUSAL = "может приводить к"


class LLMProposer:
    """Обёртка над LLM-провайдером ядра: только текст на вход и выход, без исключений."""

    def __init__(self, provider_getter: Callable[[], Any]):
        self.provider_getter = provider_getter

    def available(self) -> bool:
        try:
            p = self.provider_getter()
            return p is not None and bool(p.is_available())
        except Exception:
            return False

    def __call__(self, prompt: str) -> Optional[str]:
        try:
            p = self.provider_getter()
            if p is None:
                return None
            return p.chat([{"role": "user", "content": prompt}], timeout=LLM_TIMEOUT)
        except Exception:
            return None


@dataclass
class Thought:
    focus: Optional[str]
    focus_name: str
    strategy: str
    insights: List[str] = field(default_factory=list)
    hypotheses: List[str] = field(default_factory=list)     # record_id новых гипотез
    reason: str = ""


class SCEngine:
    def __init__(self, root: Path, *, memory_path: Optional[Path] = None,
                 llm: Optional[Callable[[], Any]] = None, journal=None):
        self.root = Path(root)
        self.memory_path = Path(memory_path) if memory_path else None
        hook = None
        if journal is not None and hasattr(journal, "append"):
            hook = journal.append
        self.store = KnowledgeStore(self.root / "knowledge.jsonl", journal_hook=hook)
        self.config = Config(self.store)
        self.structure = Structure(self.store)
        self.strategies = Strategies(self.store, self.config)
        self.scenarios = Scenarios(self.store)
        self.lab = Lab(self.store, self.strategies, self.config)
        self.self_model = SelfModel(self.store, node_id="sce")
        self.cycle = ThinkingCycle(self.store, daily_budget=int(self.config.get("cycle.daily_budget")))
        self.dialogue = Dialogue(self.store, self.config)
        self.llm = LLMProposer(llm) if llm is not None else None
        self.lock = threading.RLock()
        self._day = None
        self._spent = 0

    # ------------------------------------------------------------ helpers

    def _llm_for(self, background: bool):
        if self.llm is None:
            return None
        allowed = self.config.get("llm.in_background" if background else "llm.in_foreground")
        return self.llm if allowed and self.llm.available() else None

    def view(self, hidden=()) -> GraphView:
        return GraphView(self.store, hidden=hidden)

    def budget_left(self) -> int:
        today = datetime.now(timezone.utc).date().isoformat()
        if self._day != today:
            self._day, self._spent = today, 0
        return max(0, int(self.config.get("cycle.daily_budget")) - self._spent)

    # ------------------------------------------------------------ observe

    def observe(self):
        """Прочитать память (копию), обновить понятия и связи, перестроить шкаф."""
        if self.memory_path is None:
            raise RuntimeError("путь к памяти не задан")
        with self.lock:
            report = observe(self.memory_path, self.store)
            changes = self.develop()
            return report, changes

    def develop(self) -> List[str]:
        """Развитие отношений: уточнить противоречия, поднять закономерности
        в понятия, сверить гипотезы, перестроить шкаф, предложить ступени шкалы."""
        with self.lock:
            changes = refine_conflicts(self.store)
            changes += promote_patterns(self.store)
            changes += self.reconcile()
            if self.config.get("structure.auto"):
                changes += self.structure.organize()
            for pid in self.lab.suggest_scale():
                changes.append(f"предложение владельцу: новая ступень шкалы ({pid})")
            return changes

    # ------------------------------------------------------------ think

    def _pick_focus(self, view: GraphView) -> (Optional[str], str):
        # Сколько раз каждое понятие уже обдумывали. При равной важности берётся
        # обдуманное реже всего — иначе мысль застревала на одном понятии
        # (раньше выбор зависел от случайного id и всегда падал на один конец связи).
        tries: Dict[str, int] = {}
        for ev in self.store.events("thought"):
            focus = ev["data"].get("focus")
            if focus:
                tries[focus] = tries.get(focus, 0) + 1

        def least_tried(candidates):
            return min(candidates, key=lambda c: (tries.get(c, 0), view.name(c), c))

        # 1. Очередь исследований (Закон и безопасность — первыми).
        item = self.cycle.queue.next()
        if item is not None and item.subject.startswith("link:"):
            link = next((l for l in self.store.links.values() if l["record_id"] == item.record_id), None)
            if link:
                return least_tried([link["a"], link["b"]]), f"вопрос из очереди: {item.statement}"
        # 2. Оспоренное важнее повторяющегося, повторяющееся — важнее одиночного.
        conflicts = {c for lv in view.links.values() if lv.status == CONFLICT for c in (lv.a, lv.b)
                     if c in view.concepts}
        if conflicts:
            return least_tried(conflicts), "есть противоречие"
        ranked = sorted(view.concepts, key=lambda c: (c in tries, -len(view.links_of(c)), c))
        if ranked:
            return ranked[0], "ещё не обдумано" if ranked[0] not in tries else "больше всего связей"
        return None, "нечего обдумывать"

    def think(self, steps: int = 1, *, background: bool = False, focus: Optional[str] = None,
              strategy: Optional[str] = None) -> List[Thought]:
        out: List[Thought] = []
        with self.lock:
            llm = self._llm_for(background)
            for _ in range(max(0, int(steps))):
                if self.budget_left() <= 0:
                    break
                self._spent += 1
                view = self.view()
                f, why = (focus, "выбрано владельцем") if focus else self._pick_focus(view)
                if f is None:
                    break
                context = self.structure.section_key(f)
                strat = self.strategies.get(strategy) if strategy else \
                    self.strategies.choose(context, llm_available=llm is not None)
                ctx = Context(view, f, llm, lambda v, c: chain_predictions(v, c))
                try:
                    insights = strat.run(ctx)
                except Exception as exc:
                    insights = []
                    why += f"; ошибка стратегии: {type(exc).__name__}"
                thought = Thought(f, view.name(f), strat.name, [i.text for i in insights], [], why)
                limit = int(self.config.get("thought.max_hypotheses"))
                for ins in insights:
                    if len(thought.hypotheses) >= limit:
                        break
                    rid = self._record_hypothesis(view, ins, context)
                    if rid:
                        thought.hypotheses.append(rid)
                if not thought.hypotheses:
                    # Стратегия попробована в этом контексте, даже если ничего не нашла.
                    self.store.emit("strategy.tried", {"strategy": strat.name, "context": context})
                self.store.emit("thought.step", {"focus": f, "strategy": strat.name, "reason": why,
                                                 "insights": len(insights),
                                                 "hypotheses": thought.hypotheses,
                                                 "background": background})
                out.append(thought)
            self.reconcile()
            # Пересмотреть очередь: решённые вопросы закрываются, открытые остаются.
            self.cycle.run(max_steps=5)
        return out

    def _record_hypothesis(self, view: GraphView, ins, context: str) -> Optional[str]:
        """Гипотеза о связи становится связью-кандидатом с родителями;
        остальные озарения — вопросами в очереди."""
        if ins.kind not in ("hypothesis", "question", "contradiction", "pattern") or not ins.concepts:
            return None
        if ins.pair:
            a, b = ins.pair
            if a not in view.concepts or b not in view.concepts or a == b:
                return None
            relation = HYPOTHESIS_CAUSAL if ins.causal else HYPOTHESIS_ASSOC
            if self.store.link_by_triple.get((a, relation, b) if ins.causal else
                                             (min(a, b), relation, max(a, b))):
                return None
            link = self.store.link(a, relation, b, causal=ins.causal, parents=list(ins.links),
                                   origin=f"reasoning:{ins.strategy}",
                                   alternatives=["Совпадение без связи", "Общая третья причина"],
                                   falsifiers=["Независимое наблюдение покажет, что связи нет"])
            record_id = link["record_id"]
        else:
            subject = f"q:{ins.strategy}:" + "|".join(view.concepts[c]["key"] for c in ins.concepts[:3]
                                                    if c in view.concepts)
            if self.store.find(subject=subject):
                return None
            record_id = self.store.create(ins.text, subject, kind="claim",
                                          context={"strategy": ins.strategy, "basis": ins.basis[:200]}).record_id
        if ins.strategy == "llm":
            # Предложение LLM записано как подсказка, но не как подтверждение.
            self.store.add_evidence(record_id, "support", "llm", source_kind="llm",
                                    note="предложение языковой модели")
        priority = 1 if ins.kind == "contradiction" else 2
        self.store.open_research(record_id, ins.text, priority=priority)
        self.strategies.record_produced(ins.strategy, record_id, context)
        return record_id

    # ------------------------------------------------------------ learn from data

    def reconcile(self) -> List[str]:
        """Сверить связи-гипотезы с наблюдёнными связями той же пары понятий:
        подтвердилась — перенести основания и засчитать стратегии; опровергнута — тоже."""
        produced = {ev["data"]["record_id"]: ev["data"]["strategy"]
                    for ev in self.store.events("strategy") if ev["type"] == "strategy.produced"}
        decided = {ev["data"]["record_id"] for ev in self.store.events("strategy")
                   if ev["type"] == "strategy.outcome"}
        observed_by_pair: Dict[tuple, List[dict]] = {}
        hypothesis_links: Dict[str, dict] = {}
        for link in self.store.links.values():
            origin = link.get("origin", "observation")
            if origin.startswith("reasoning:"):
                hypothesis_links[link["record_id"]] = link
            elif origin in ("observation", "refinement") and not link.get("condition"):
                observed_by_pair.setdefault(tuple(sorted((link["a"], link["b"]))), []).append(link)
        notes = []
        for record_id, strategy in produced.items():
            if record_id in decided or record_id not in hypothesis_links:
                continue
            hyp = hypothesis_links[record_id]
            for link in observed_by_pair.get(tuple(sorted((hyp["a"], hyp["b"]))), []):
                observed = self.store.get(link["record_id"])
                if observed.status in (SUPPORTED, VALIDATED):
                    have = {e.source_id for e in self.store.get(record_id).evidence}
                    for e in observed.evidence:
                        if e.quarantine_reason() is None and e.relation == "support" and e.source_id not in have:
                            self.store.add_evidence(record_id, "support", e.source_id,
                                                    root_source_id=e.root_source_id,
                                                    source_kind=e.source_kind, observed_at=e.observed_at,
                                                    note=f"подтверждено наблюдаемой связью {link['link_id']}")
                    self.strategies.record_outcome(record_id, "confirmed")
                    notes.append(f"подтвердилась гипотеза стратегии {strategy}: {observed.statement}")
                    break
                if observed.status in (CONFLICT, REVISED):
                    self.strategies.record_outcome(record_id, "refuted")
                    notes.append(f"не подтвердилась гипотеза стратегии {strategy}: {observed.statement}")
                    break
        return notes

    # ------------------------------------------------------------ scenarios

    def scenario(self, concept_text: str, *, question: str = "", actions: List[str] = ()) -> List[str]:
        view = self.view()
        focus = view.find_concept(concept_text)
        if focus is None:
            raise KeyError(f"понятие не найдено: {concept_text}")
        return self.scenarios.build(view, focus, question=question, actions=list(actions),
                                    llm=self._llm_for(background=False))

    def resolve_scenario(self, scenario_id: str, outcomes: Dict[str, str], *, by: str = "owner") -> Dict:
        with self.lock:
            return self.scenarios.resolve(scenario_id, outcomes, by=by, self_model=self.self_model)

    # ------------------------------------------------------------ status

    def status(self) -> Dict[str, Any]:
        snap = self.store.snapshot()
        sections = self.structure.levels()
        props = self.lab.proposals()
        return {
            "знаний": snap["records"],
            "понятий": snap["concepts"],
            "связей": snap["links"],
            "по статусам": snap["by_status"],
            "открытых вопросов": snap["research_open"],
            "отделений": len(sections.get(1, [])),
            "областей": len(sections.get(2, [])),
            "сценариев": len(self.scenarios.all()),
            "экспериментов": len(self.lab.experiments()),
            "предложений ждут решения": sum(1 for p in props.values() if p["state"] == "proposed"),
            "бюджет на сегодня": self.budget_left(),
            "LLM": "подключена" if self.llm is not None and self.llm.available() else "нет",
        }


class SCEWorker:
    """Фоновое мышление. Включает владелец; по умолчанию выключено."""

    def __init__(self, engine: SCEngine, journal=None):
        self.engine = engine
        self.journal = journal
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self.last_error: Optional[str] = None
        self.last_run: Optional[str] = None

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        with self._lock:
            if self.is_running():
                return True
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="SCEWorker", daemon=True)
            self._thread.start()
            return True

    def _run(self):
        while not self._stop.wait(float(self.engine.config.get("worker.interval_seconds"))):
            self.tick()

    def tick(self) -> List[Thought]:
        try:
            if self.engine.memory_path is not None and self.engine.memory_path.exists():
                self.engine.observe()
            thoughts = self.engine.think(int(self.engine.config.get("worker.steps_per_tick")), background=True)
            self.last_run = datetime.now(timezone.utc).isoformat()
            self.last_error = None
            return thoughts
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            if self.journal is not None:
                try:
                    self.journal.append("sce.worker.failed", {"error_type": type(exc).__name__})
                except Exception:
                    pass
            return []

    def stop(self, timeout: float = 5.0) -> bool:
        with self._lock:
            self._stop.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
            return not thread.is_alive()
        return True
