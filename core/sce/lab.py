"""SCE: экспериментальная среда и перенос изменений (SCE v0.1, раздел 10).

Эксперимент проверяет стратегию рассуждения на снимке знаний, где часть
известных связей спрятана: сумеет ли стратегия их угадать (ретро-проверка).
Снимок только для чтения, поэтому эксперимент не может изменить рабочие знания.
Каждый эксперимент сохраняет гипотезу, данные (отпечаток хранилища), условия,
стратегию, результат, ошибки, ограничения и всё, что нужно для повтора.

Успешный эксперимент не даёт права менять рабочую систему. Последовательность
по Закону (раздел 12):
  обнаружить → объяснить → предложить → получить разрешение владельца →
  выполнить → независимо проверить (+ откат).
Сам SCE меняет настройки только по одобренному предложению или если владелец
доверил ему этот вид изменений.
"""

from __future__ import annotations

import random
import uuid
from typing import Dict, List, Optional, Tuple

from core.provenance import guard
from core.sce.config import Config
from core.sce.store import KnowledgeStore
from core.sce.strategies import Context, Strategies
from core.sce.view import GraphView
from core.utils import digest

HOLDOUT = 0.25
MIN_ELIGIBLE = 4
PROPOSAL_KINDS = ("activate_strategy", "deactivate_strategy", "set_config")


def _f1(p: float, r: float) -> float:
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


class Lab:
    def __init__(self, store: KnowledgeStore, strategies: Strategies, config: Config):
        self.store = store
        self.strategies = strategies
        self.config = config

    # ------------------------------------------------------------ experiments

    def run(self, strategy_name: str, *, seed: int = 1, hypothesis: str = "",
            llm=None, scenario_builder=None) -> Dict:
        strategy = self.strategies.get(strategy_name)
        full = GraphView(self.store)
        # Отпечаток знаний (а не всего журнала): записи об экспериментах его не
        # меняют, поэтому тот же эксперимент на тех же знаниях повторяется точно.
        knowledge = sorted((lv.link_id, lv.status, lv.observations) for lv in full.links.values())
        data_digest = {"links": len(knowledge), "knowledge_hash": digest(knowledge)}
        eligible = sorted(lv.link_id for lv in full.links.values() if lv.usable)
        result: Dict = {"insights": 0, "hidden": 0, "proposed_pairs": 0, "hits": 0,
                        "precision": 0.0, "recall": 0.0, "f1": 0.0}
        errors: List[str] = []
        limits: List[str] = []
        hidden: List[str] = []
        if not strategy.proposes_links:
            limits.append("стратегия не предлагает связи: ретро-проверка неприменима, считаются только озарения")
        if len(eligible) < MIN_ELIGIBLE:
            limits.append(f"мало связей для ретро-проверки: {len(eligible)} < {MIN_ELIGIBLE}")
        else:
            rng = random.Random(f"{seed}:{data_digest['knowledge_hash']}")
            k = max(1, int(len(eligible) * HOLDOUT))
            hidden = sorted(rng.sample(eligible, k))
        view = GraphView(self.store, hidden=hidden)
        hidden_pairs = set()
        foci: List[str] = []
        for lid in hidden:
            lv = full.links[lid]
            hidden_pairs.add(full.pair_key(lv.a, lv.b, lv.causal))
            hidden_pairs.add(full.pair_key(lv.a, lv.b))
            for c in (lv.a, lv.b):
                if c not in foci:
                    foci.append(c)
        if not foci:
            foci = sorted(view.concepts)[:5]
        proposed = set()
        for focus in foci:
            try:
                insights = strategy.run(Context(view, focus, llm, scenario_builder))
            except Exception as exc:  # ошибка эксперимента не выходит наружу
                errors.append(f"{focus}: {type(exc).__name__}: {exc}")
                continue
            result["insights"] += len(insights)
            for ins in insights:
                if ins.pair:
                    proposed.add(tuple(ins.pair))
        hits = {p for p in proposed if p in hidden_pairs}
        hidden_links = len(hidden)
        result.update({
            "hidden": hidden_links,
            "proposed_pairs": len(proposed),
            "hits": len(hits),
            "precision": round(len(hits) / len(proposed), 3) if proposed else 0.0,
            "recall": round(min(1.0, len(hits) / hidden_links), 3) if hidden_links else 0.0,
        })
        result["f1"] = round(_f1(result["precision"], result["recall"]), 3)
        exp_id = f"exp-{uuid.uuid4().hex[:10]}"
        record = {
            "experiment_id": exp_id,
            "hypothesis": hypothesis or f"Стратегия «{strategy.title}» угадывает спрятанные связи",
            "strategy": strategy_name,
            "data": data_digest,
            "conditions": {"holdout": HOLDOUT, "seed": seed, "foci": len(foci),
                           "llm": llm is not None},
            "hidden_links": hidden,
            "result": result,
            "errors": errors,
            "limits": limits,
            "reproducible": llm is None,
        }
        self.store.emit("experiment.run", record)
        return record

    def experiments(self) -> Dict[str, Dict]:
        return {ev["data"]["experiment_id"]: dict(ev["data"], at=ev["at"])
                for ev in self.store.events("experiment") if ev["type"] == "experiment.run"}

    def compare(self, names: List[str], *, seed: int = 1) -> List[Dict]:
        return [self.run(n, seed=seed) for n in names]

    # ------------------------------------------------------------ proposals

    def proposals(self) -> Dict[str, Dict]:
        out: Dict[str, Dict] = {}
        for ev in self.store.events("proposal"):
            d, t = ev["data"], ev["type"]
            if t == "proposal.created":
                out[d["proposal_id"]] = dict(d, state="proposed", created_at=ev["at"], log=[])
                continue
            p = out.get(d.get("proposal_id"))
            if p is None:
                continue
            if t == "proposal.decided":
                p["state"] = d["decision"]
                p["log"].append(f"{ev['at'][:16]}: {d['decision']} ({d['by']})")
            elif t == "proposal.applied":
                p["state"] = "applied"
                p["log"].append(f"{ev['at'][:16]}: применено ({d['by']})")
            elif t == "proposal.verified":
                status = d.get("status")
                if status == "UNVERIFIABLE":
                    p["state"] = "verification_unverifiable"
                else:
                    p["state"] = "verified" if d.get("ok", False) else "verification_failed"
                p["verification"] = d
                label = status or ("VERIFIED" if d.get("ok") else "FAILED")
                p["log"].append(f"{ev['at'][:16]}: проверка {label}")
            elif t == "proposal.rolled_back":
                p["state"] = "rolled_back"
                p["log"].append(f"{ev['at'][:16]}: откат ({d['by']})")
        return out

    def propose(self, kind: str, key: str, value, *, why: str, experiments: List[str] = (),
                risks: List[str] = (), may_break: List[str] = (), how_to_verify: str = "") -> str:
        if kind not in PROPOSAL_KINDS:
            raise ValueError(kind)
        for p in self.proposals().values():
            if p["key"] == key and p["value"] == value and p["state"] in ("proposed", "approved"):
                return p["proposal_id"]
        previous = self.config.get(key)
        exps = self.experiments()
        results = {e: exps[e]["result"] for e in experiments if e in exps}
        pid = f"prop-{uuid.uuid4().hex[:8]}"
        self.store.emit("proposal.created", {
            "proposal_id": pid, "kind": kind, "key": key, "value": value, "previous": previous,
            "what": f"{key}: {previous} → {value}",
            "why": why, "results": results, "experiments": list(experiments),
            "risks": list(risks), "may_break": list(may_break),
            "how_to_verify": how_to_verify or "повторить эксперименты на свежих данных и сравнить",
            "rollback": f"вернуть {key} = {previous}",
        })
        return pid

    def _authorize(self, proposal: Dict, by: str) -> None:
        if by == "owner":
            guard("sce.decide")             # слово «owner» может написать любой код, метку двери — нет
            return
        if by.startswith("delegated") and self.config.delegated(proposal["kind"]):
            return
        raise PermissionError("решение по изменению принимает владелец")

    def decide(self, proposal_id: str, approved: bool, *, by: str, note: str = "") -> None:
        p = self.proposals()[proposal_id]
        if p["state"] != "proposed":
            raise ValueError(f"предложение уже в состоянии {p['state']}")
        self._authorize(p, by)
        self.store.emit("proposal.decided", {"proposal_id": proposal_id,
                                             "decision": "approved" if approved else "rejected",
                                             "by": by, "note": note})

    def apply(self, proposal_id: str, *, by: str) -> None:
        p = self.proposals()[proposal_id]
        if p["state"] != "approved":
            raise PermissionError("применять можно только одобренное предложение")
        self._authorize(p, by)
        self.config.set(p["key"], p["value"], by=by, proposal_id=proposal_id, reason=p["why"])
        self.store.emit("proposal.applied", {"proposal_id": proposal_id, "by": by})

    def verify(self, proposal_id: str, *, seeds: Tuple[int, ...] = (7, 8, 9)) -> Dict:
        """Проверить изменение на holdout-экспериментах; нехватка данных не успех."""
        p = self.proposals()[proposal_id]
        if p["state"] not in (
            "applied", "verified", "verification_failed", "verification_unverifiable"
        ):
            raise ValueError("проверяется только применённое изменение")

        def finish(status: str, before=None, after=None, reason: str = "") -> Dict:
            result = {
                "proposal_id": proposal_id,
                "ok": status == "VERIFIED",
                "status": status,
                "before_f1": before,
                "after_f1": after,
                "reason": reason,
            }
            self.store.emit("proposal.verified", result)
            return {
                "ok": result["ok"], "status": status,
                "before_f1": before, "after_f1": after, "reason": reason,
            }

        # A strategy's activation can be evaluated with the existing holdout
        # verifier. Deactivation and arbitrary config changes need dedicated
        # verifiers and must never pass through a trivial baseline comparison.
        if p.get("kind") != "activate_strategy" or not p["key"].startswith("strategy."):
            return finish(
                "UNVERIFIABLE",
                reason="для этого типа изменения пока нет специализированного проверяющего",
            )

        parts = p["key"].split(".")
        if len(parts) != 3 or parts[2] != "active":
            return finish("UNVERIFIABLE", reason="неподдерживаемый ключ стратегии")
        strategy = parts[1]
        if strategy not in self.strategies.all():
            return finish("UNVERIFIABLE", reason="стратегия не найдена")
        if not self.strategies.is_active(strategy):
            return finish("UNVERIFIABLE", reason="стратегия не активна после применения предложения")
        if not isinstance(seeds, (tuple, list)) or not seeds:
            return finish("UNVERIFIABLE", reason="не заданы проверочные seed")
        if any(not isinstance(seed, int) or isinstance(seed, bool) for seed in seeds):
            return finish("UNVERIFIABLE", reason="проверочные seed должны быть целыми числами")

        exps = self.experiments()
        baseline_runs = []
        for exp_id in p.get("experiments", []):
            exp = exps.get(exp_id)
            if not exp or exp.get("strategy") != strategy:
                continue
            result = exp.get("result", {})
            if (result.get("hidden", 0) > 0 and not exp.get("errors")
                    and not exp.get("limits") and isinstance(result.get("f1"), (int, float))):
                baseline_runs.append(float(result["f1"]))

        if not baseline_runs:
            return finish(
                "UNVERIFIABLE",
                reason="нет пригодных исходных экспериментов для сравнения",
            )

        baseline = round(sum(baseline_runs) / len(baseline_runs), 3)
        if baseline <= 0.0:
            return finish(
                "UNVERIFIABLE", baseline,
                reason="нулевой baseline не позволяет подтвердить качество",
            )

        runs = [
            self.run(strategy, seed=seed, hypothesis=f"проверка {proposal_id}")
            for seed in seeds
        ]
        valid_runs = []
        for run in runs:
            result = run.get("result", {})
            if (result.get("hidden", 0) <= 0 or run.get("errors") or run.get("limits")
                    or not isinstance(result.get("f1"), (int, float))):
                return finish(
                    "UNVERIFIABLE", baseline,
                    reason="проверочные эксперименты неполны или содержат ограничения",
                )
            valid_runs.append(float(result["f1"]))

        current = round(sum(valid_runs) / len(valid_runs), 3)
        if current >= baseline * 0.8:
            return finish("VERIFIED", baseline, current)
        return finish(
            "FAILED", baseline, current,
            "качество ниже допустимого порога",
        )

    def rollback(self, proposal_id: str, *, by: str) -> None:
        p = self.proposals()[proposal_id]
        if p["state"] not in (
            "applied", "verified", "verification_failed", "verification_unverifiable"
        ):
            raise ValueError("откатить можно только применённое изменение")
        self._authorize(p, by)
        self.config.set(p["key"], p["previous"], by=by, proposal_id=proposal_id, reason="откат")
        self.store.emit("proposal.rolled_back", {"proposal_id": proposal_id, "by": by})

    # ------------------------------------------------------------ scale of link degrees

    def suggest_scale(self, *, min_links: int = 6) -> List[str]:
        """Шкала степеней развивается: если на одной ступени собрались очень
        разные связи (по числу наблюдений или независимых источников), Symbiont
        предлагает владельцу новую ступень. Сам шкалу не меняет."""
        from core.sce.links import extra_levels, strength

        by_level: Dict[str, List] = {}
        for lid in self.store.links:
            s = strength(self.store, lid)
            by_level.setdefault(s.level, []).append(s)
        current = extra_levels(self.store)
        created = []
        for level, items in sorted(by_level.items()):
            if len(items) < min_links:
                continue
            for feature, key, title in (("observations", "min_observations", "наблюдений"),
                                        ("independent_sources", "min_sources", "независимых источников")):
                values = sorted(getattr(s, feature) for s in items)
                median = values[len(values) // 2]
                upper = values[(3 * len(values)) // 4]
                if upper < max(2 * median, median + 3):
                    continue
                name = ("часто " if feature == "observations" else "широко ") + level
                if any(x.get("name") == name for x in current):
                    continue
                new = {"name": name, "base": level, "min_observations": 0, "min_sources": 0}
                new[key] = upper
                created.append(self.propose(
                    "set_config", "scale.extra_levels", current + [new],
                    why=(f"на ступени «{level}» {len(items)} связей, а {title} у них от {values[0]} до "
                         f"{values[-1]} (медиана {median}): шкала их не различает. Предлагаю ступень "
                         f"«{name}» для связей, где {title} не меньше {upper}."),
                    risks=["ступени зависят от объёма данных: на новых данных порог может устареть"],
                    may_break=["сравнения «окрепла/ослабла» станут тоньше: появятся новые переходы"],
                    how_to_verify="посмотреть «мышление связи»: новая ступень должна выделить заметную группу",
                ))
                break
        return created

    # ------------------------------------------------------------ discovery

    def suggest(self, *, seeds: Tuple[int, ...] = (1, 2, 3, 4, 5)) -> List[str]:
        """Испытать экспериментальные стратегии на нескольких разбиениях и
        предложить владельцу только те, что в среднем лучше своих частей."""
        created: List[str] = []
        for name, s in sorted(self.strategies.all().items()):
            if not s.experimental or self.strategies.is_active(name):
                continue
            mine = [self.run(name, seed=x) for x in seeds]
            parts = {part: [self.run(part, seed=x) for x in seeds] for part in s.parts}
            mean = lambda runs: sum(r["result"]["f1"] for r in runs) / len(runs)
            my_f1 = round(mean(mine), 3)
            best_part = round(max((mean(v) for v in parts.values()), default=0.0), 3)
            hits = sum(r["result"]["hits"] for r in mine)
            hidden = sum(r["result"]["hidden"] for r in mine)
            if hits >= 1 and my_f1 > best_part:
                exp_ids = [r["experiment_id"] for r in mine] + \
                          [r["experiment_id"] for runs in parts.values() for r in runs]
                created.append(self.propose(
                    "activate_strategy", f"strategy.{name}.active", True,
                    why=(f"«{s.title}» в {len(seeds)} разбиениях угадала {hits} из {hidden} спрятанных "
                         f"связей (средний F1 {my_f1}) — лучше составных частей (F1 {best_part})"),
                    experiments=exp_ids,
                    risks=["больше гипотез — больше вопросов в очереди",
                           "результат получен на небольшом числе связей"],
                    may_break=["выбор стратегий в отделениях, где эта стратегия окажется хуже"],
                ))
        return created
