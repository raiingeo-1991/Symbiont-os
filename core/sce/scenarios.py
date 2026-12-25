"""SCE: моделирование будущего (SCE v0.1, раздел 8).

Перед важным решением Symbiont проигрывает несколько сценариев:
- «по известным причинам» — следствия по причинным связям: 1 шаг — краткосрочно,
  2 — среднесрочно, 3 — долгосрочно; неопределённость — по самой слабой связи пути;
- «если слабейшая связь неверна» — тот же сценарий без самой слабой причинной
  связи: видно, какие прогнозы держатся на ней;
- предложения языковой модели — только как дополнительные прогнозы с высокой
  неопределённостью.

Прогноз — не факт. Сценарий не даёт права на действие.
Когда событие наступило, владелец отмечает, что сбылось. Сбывшийся или
несбывшийся прогноз на одну прямую причинную связь становится реальной
проверкой этой связи: так расхождения улучшают модель.
"""

from __future__ import annotations

import uuid
from typing import Callable, Dict, List, Optional

from core.provenance import guard
from core.sce.knowledge import SUPPORTED, VALIDATED
from core.sce.store import KnowledgeStore
from core.sce.view import GraphView

HORIZONS = ("краткосрочно", "среднесрочно", "долгосрочно")
OUTCOMES = ("happened", "not_happened", "unknown")
PERMITS_ACTION = False   # моделирование само не даёт разрешения на действие


def _uncertainty(statuses: List[str]) -> str:
    if all(s == VALIDATED for s in statuses):
        return "низкая"
    if all(s in (VALIDATED, SUPPORTED) for s in statuses):
        return "средняя"
    return "высокая"


def chain_predictions(view: GraphView, focus: str, *, skip_link: Optional[str] = None) -> List[Dict]:
    """Следствия по причинным связям, до трёх шагов."""
    preds: List[Dict] = []
    frontier = [(focus, [], [])]
    seen = {focus}
    for depth in range(len(HORIZONS)):
        nxt = []
        for node, path_links, statuses in frontier:
            for lv in sorted(view.effects_of(node), key=lambda l: l.link_id):
                if lv.link_id == skip_link or lv.b in seen:
                    continue
                seen.add(lv.b)
                links = path_links + [lv.link_id]
                sts = statuses + [lv.status]
                preds.append({
                    "pid": f"p{len(preds) + 1}",
                    "text": f"изменится «{view.name(lv.b)}»",
                    "concept_id": lv.b,
                    "horizon": HORIZONS[depth],
                    "uncertainty": _uncertainty(sts),
                    "basis": links,
                    "source": "chain",
                })
                nxt.append((lv.b, links, sts))
        frontier = nxt
    return preds


class Scenarios:
    def __init__(self, store: KnowledgeStore):
        self.store = store

    # ------------------------------------------------------------ build

    def build(self, view: GraphView, focus: str, *, question: str = "", actions: List[str] = (),
              llm: Optional[Callable[[str], Optional[str]]] = None, created_by: str = "sce") -> List[str]:
        """Создать набор сценариев для понятия. Возвращает их id."""
        if focus not in view.concepts:
            raise KeyError(focus)
        question = question or f"Что будет, если изменится «{view.name(focus)}»?"
        base = chain_predictions(view, focus)
        ids = [self._save(view, focus, question, list(actions), "по известным причинам", base, created_by)]

        weakest = sorted((lv for lv in view.links.values()
                          if lv.causal and lv.usable and lv.link_id in {l for p in base for l in p["basis"]}),
                         key=lambda l: (l.rank, l.observations, l.link_id))
        if weakest:
            alt = chain_predictions(view, focus, skip_link=weakest[0].link_id)
            ids.append(self._save(view, focus, question, list(actions),
                                  f"если связь «{view.name(weakest[0].a)} → {view.name(weakest[0].b)}» неверна",
                                  alt, created_by))

        if llm is not None:
            extra = self._llm_predictions(view, focus, base, llm)
            if extra:
                ids.append(self._save(view, focus, question, list(actions),
                                      "предложения языковой модели (не факт)", extra, created_by))
        return ids

    def _llm_predictions(self, view, focus, base, llm) -> List[Dict]:
        known = ", ".join(p["text"] for p in base) or "нет"
        prompt = (f"Понятие: {view.name(focus)}. Известные последствия: {known}. "
                  "Назови до 3 других возможных последствий или рисков, по одному в строке, коротко. "
                  "Это гипотезы, не факты.")
        try:
            answer = llm(prompt)
        except Exception:
            return []
        out = []
        for line in str(answer or "").splitlines()[:3]:
            text = line.strip(" -•*0123456789.").strip()
            if text:
                out.append({"pid": f"l{len(out) + 1}", "text": text[:200], "concept_id": None,
                            "horizon": HORIZONS[0], "uncertainty": "высокая", "basis": [], "source": "llm"})
        return out

    def _save(self, view, focus, question, actions, variant, predictions, created_by) -> str:
        sid = f"scn-{uuid.uuid4().hex[:10]}"
        risks = [f"{p['text']}: неопределённость высокая" for p in predictions if p["uncertainty"] == "высокая"]
        conflicted = [view.name(lv.b) for lv in view.links_of(focus, usable_only=False)
                      if lv.status == "CONFLICT"]
        if conflicted:
            risks.append("оспоренные связи рядом: " + ", ".join(sorted(set(conflicted))))
        self.store.emit("scenario.created", {
            "scenario_id": sid, "focus": focus, "focus_name": view.name(focus),
            "question": question, "variant": variant, "actions": actions,
            "predictions": predictions, "risks": risks, "created_by": created_by,
            "permits_action": PERMITS_ACTION,
        })
        return sid

    # ------------------------------------------------------------ state

    def all(self) -> Dict[str, Dict]:
        out: Dict[str, Dict] = {}
        for ev in self.store.events("scenario"):
            d = ev["data"]
            if ev["type"] == "scenario.created":
                out[d["scenario_id"]] = dict(d, created_at=ev["at"], outcomes={}, resolved_at=None)
            elif ev["type"] == "scenario.resolved" and d["scenario_id"] in out:
                out[d["scenario_id"]]["outcomes"].update(d["outcomes"])
                out[d["scenario_id"]]["resolved_at"] = ev["at"]
                out[d["scenario_id"]]["note"] = d.get("note", "")
        return out

    # ------------------------------------------------------------ compare with reality

    def resolve(self, scenario_id: str, outcomes: Dict[str, str], *, by: str, note: str = "",
                self_model=None) -> Dict[str, int]:
        """Отметить, что сбылось. by — кто наблюдал (обычно «owner»)."""
        if by == "owner":
            guard("sce.outcome")
        scenarios = self.all()
        if scenario_id not in scenarios:
            raise KeyError(scenario_id)
        sc = scenarios[scenario_id]
        preds = {p["pid"]: p for p in sc["predictions"]}
        for pid, outcome in outcomes.items():
            if pid not in preds:
                raise KeyError(pid)
            if outcome not in OUTCOMES:
                raise ValueError(outcome)
        self.store.emit("scenario.resolved", {"scenario_id": scenario_id, "outcomes": dict(outcomes),
                                              "by": by, "note": note})
        stats = {"happened": 0, "not_happened": 0, "unknown": 0, "checks_added": 0}
        for pid, outcome in outcomes.items():
            stats[outcome] += 1
            p = preds[pid]
            if outcome == "unknown":
                continue
            # Прямой прогноз по одной причинной связи — реальная проверка этой связи.
            if p["source"] == "chain" and len(p["basis"]) == 1 and p["basis"][0] in self.store.links:
                record_id = self.store.links[p["basis"][0]]["record_id"]
                self.store.add_check(record_id,
                                     f"прогноз сценария {scenario_id}: «{p['text']}» "
                                     f"{'сбылся' if outcome == 'happened' else 'не сбылся'} ({by})",
                                     outcome == "happened", scope=sc["focus_name"])
                stats["checks_added"] += 1
            if self_model is not None:
                self_model.record_attempt(f"прогноз: {p['horizon']}", outcome == "happened",
                                          f"сценарий {scenario_id}, {p['text']}")
        return stats

    def accuracy(self) -> Dict[str, Dict[str, int]]:
        """Сбывшиеся и несбывшиеся прогнозы по источнику и горизонту."""
        out: Dict[str, Dict[str, int]] = {}
        for sc in self.all().values():
            preds = {p["pid"]: p for p in sc["predictions"]}
            for pid, outcome in sc["outcomes"].items():
                if outcome == "unknown" or pid not in preds:
                    continue
                for key in (f"источник: {preds[pid]['source']}", f"горизонт: {preds[pid]['horizon']}"):
                    row = out.setdefault(key, {"сбылось": 0, "не сбылось": 0})
                    row["сбылось" if outcome == "happened" else "не сбылось"] += 1
        return out
