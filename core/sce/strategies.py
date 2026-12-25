"""SCE: стратегии рассуждения (SCE v0.1, раздел 9).

Каждая стратегия получает снимок понятий и связей (GraphView) и возвращает
«озарения» (Insight): гипотезы, вопросы, найденные противоречия. Стратегия
ничего не записывает и ничего не делает снаружи.

Эффективность стратегии считается по её гипотезам, которые потом подтвердились
или опроверглись, отдельно для каждого контекста (отделения). Так Symbiont
учится, какой способ лучше в каких условиях, и сохраняет оба.

Стратегия «llm» только предлагает: её гипотезы помечены источником LLM
и никогда не считаются доказательством.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from core.sce.knowledge import CONFLICT
from core.sce.store import KnowledgeStore
from core.sce.view import GraphView

MAX_DEPTH = 3
MAX_INSIGHTS = 8


@dataclass(frozen=True)
class Insight:
    strategy: str
    kind: str                       # hypothesis | question | contradiction | pattern | scenario
    text: str
    concepts: Tuple[str, ...] = ()
    links: Tuple[str, ...] = ()
    pair: Optional[Tuple[str, str]] = None   # для гипотезы о связи: (A, B)
    causal: bool = False
    basis: str = ""


@dataclass
class Strategy:
    name: str
    title: str
    description: str
    run: Callable[["Context"], List[Insight]]
    proposes_links: bool = False     # можно проверить ретро-тестом в эксперименте
    experimental: bool = False       # новые и составные стратегии — только после одобрения
    parts: Tuple[str, ...] = ()


@dataclass
class Context:
    view: GraphView
    focus: Optional[str] = None
    llm: Optional[Callable[[str], Optional[str]]] = None
    scenario_builder: Optional[Callable] = None
    extra: Dict = field(default_factory=dict)


def _cap(items: List[Insight]) -> List[Insight]:
    seen, out = set(), []
    for item in items:
        key = (item.kind, item.pair, item.text)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out[:MAX_INSIGHTS]


def _foci(ctx: Context) -> List[str]:
    if ctx.focus:
        return [ctx.focus]
    ranked = sorted(ctx.view.concepts, key=lambda c: (-len(ctx.view.links_of(c)), c))
    return ranked[:5]


# ------------------------------------------------------------ strategies

def associative(ctx: Context) -> List[Insight]:
    """Через общего соседа: A—B и B—C, но A и C не связаны."""
    v, out = ctx.view, []
    for a in _foci(ctx):
        for lv1 in sorted(v.links_of(a), key=lambda l: (-l.rank, l.link_id)):
            b = lv1.b if lv1.a == a else lv1.a
            for lv2 in sorted(v.links_of(b), key=lambda l: (-l.rank, l.link_id)):
                c = lv2.b if lv2.a == b else lv2.a
                if c == a or v.connected(a, c):
                    continue
                out.append(Insight("associative", "hypothesis",
                                   f"{v.name(a)} может быть связано с {v.name(c)} через {v.name(b)}",
                                   (a, b, c), (lv1.link_id, lv2.link_id), v.pair_key(a, c),
                                   basis=f"общий сосед {v.name(b)}"))
    return _cap(out)


def causal(ctx: Context) -> List[Insight]:
    """Цепочки причин: A→B и B→C даёт гипотезу A→C."""
    v, out = ctx.view, []
    for a in _foci(ctx):
        frontier = [(a, (), ())]
        for depth in range(MAX_DEPTH):
            nxt = []
            for node, path, links in frontier:
                for lv in v.effects_of(node):
                    if lv.b in path or lv.b == a:
                        continue
                    nxt.append((lv.b, path + (lv.b,), links + (lv.link_id,)))
                    if depth >= 1 and not any(x.causal and x.a == a and x.b == lv.b for x in v.links.values()):
                        out.append(Insight("causal", "hypothesis",
                                           f"{v.name(a)} может приводить к {v.name(lv.b)}",
                                           (a,) + path + (lv.b,), links + (lv.link_id,),
                                           (a, lv.b), causal=True,
                                           basis=" → ".join(v.name(x) for x in (a,) + path + (lv.b,))))
            frontier = nxt
    return _cap(out)


def causal_evidence(ctx: Context) -> List[Insight]:
    """Оценивает независимость причинных маршрутов без языковой модели.

    Одна цепочка остаётся вопросом для проверки. Гипотеза о транзитивном
    влиянии предлагается только когда найдены два простых маршрута с
    непересекающимися корневыми источниками. Собственный вывод не становится
    доказательством: здесь используются только roots исходных связей.
    """
    v, out = ctx.view, []
    for start in _foci(ctx):
        by_end = {}
        # (nodes, link_ids, roots)
        frontier = [(start, (start,), (), frozenset())]
        for _depth in range(MAX_DEPTH):
            nxt = []
            for node, nodes, link_ids, roots in frontier:
                for edge in sorted(v.effects_of(node), key=lambda x: x.link_id):
                    target = edge.b
                    if target in nodes:
                        continue
                    new_nodes = nodes + (target,)
                    new_links = link_ids + (edge.link_id,)
                    new_roots = roots | frozenset(edge.roots)
                    nxt.append((target, new_nodes, new_links, new_roots))
                    if len(new_links) >= 2:
                        by_end.setdefault(target, []).append((new_nodes, new_links, new_roots))
            frontier = nxt

        for target, paths in sorted(by_end.items()):
            # Уже записанная прямая связь должна проверяться отдельно,
            # а не порождать дублирующую транзитивную гипотезу.
            if any(edge.causal and edge.a == start and edge.b == target
                   for edge in v.links.values()):
                continue
            # Убираем дубликаты маршрутов, сохраняя порядок.
            unique = {}
            for nodes, link_ids, roots in paths:
                unique[tuple(link_ids)] = (nodes, link_ids, roots)
            paths = list(unique.values())
            independent = None
            for i, first in enumerate(paths):
                if not first[2]:
                    continue
                for second in paths[i + 1:]:
                    if second[2] and first[2].isdisjoint(second[2]):
                        independent = (first, second)
                        break
                if independent:
                    break

            all_links = tuple(dict.fromkeys(lid for _, lids, _ in paths for lid in lids))
            if independent:
                first, second = independent
                roots_a = ", ".join(sorted(first[2]))
                roots_b = ", ".join(sorted(second[2]))
                out.append(Insight(
                    "causal_evidence", "hypothesis",
                    f"Влияние «{v.name(start)}» на «{v.name(target)}» поддерживают "
                    "два причинных маршрута с независимыми корневыми источниками",
                    (start, target), all_links, (start, target), causal=True,
                    basis=f"маршруты: {' → '.join(v.name(x) for x in first[0])}; "
                          f"{' → '.join(v.name(x) for x in second[0])}; "
                          f"корни не пересекаются ({roots_a}) / ({roots_b})",
                ))
            else:
                has_overlap = any(
                    a[2] and b[2] and not a[2].isdisjoint(b[2])
                    for i, a in enumerate(paths) for b in paths[i + 1:]
                )
                reason = ("несколько маршрутов зависят от общего корневого источника"
                          if has_overlap else
                          "независимое подтверждение причинного маршрута пока не найдено")
                out.append(Insight(
                    "causal_evidence", "question",
                    f"Проверить влияние «{v.name(start)}» на «{v.name(target)}»: {reason}",
                    (start, target), all_links, basis=reason,
                ))
    return _cap(out)


def backward(ctx: Context) -> List[Insight]:
    """Обратный анализ: от результата к возможным причинам."""
    v, out = ctx.view, []
    for f in _foci(ctx):
        frontier = [(f, ())]
        for depth in range(MAX_DEPTH):
            nxt = []
            for node, path in frontier:
                for lv in v.causes_of(node):
                    cause = lv.a
                    if cause in path or cause == f:
                        continue
                    nxt.append((cause, path + (cause,)))
                    out.append(Insight("backward", "question" if depth == 0 else "hypothesis",
                                       f"Причиной «{v.name(f)}» может быть {v.name(cause)}"
                                       + ("" if depth == 0 else f" (через {len(path)} шаг.)"),
                                       (f,) + path + (cause,), (lv.link_id,),
                                       (cause, f) if depth > 0 else None, causal=depth > 0,
                                       basis="обратная цепочка причин"))
            frontier = nxt
    return _cap(out)


def analogy(ctx: Context) -> List[Insight]:
    """Похожие понятия: общие соседи — значит, возможно, и остальные связи общие."""
    v, out = ctx.view, []
    for a in _foci(ctx):
        na = v.neighbors(a)
        if len(na) < 2:
            continue
        for b in sorted(v.concepts):
            if b == a:
                continue
            nb = v.neighbors(b)
            if len(na & nb) < 2:
                continue
            sim = len(na & nb) / len(na | nb)
            if sim < 0.4:
                continue
            for x in sorted(na - nb - {b}):
                out.append(Insight("analogy", "hypothesis",
                                   f"{v.name(b)} похоже на {v.name(a)} ({sim:.0%} общих связей): "
                                   f"возможно, {v.name(b)} тоже связано с {v.name(x)}",
                                   (a, b, x), (), v.pair_key(b, x), basis=f"сходство {sim:.2f}"))
    return _cap(out)


def patterns(ctx: Context) -> List[Insight]:
    """Повторяющиеся, но не подтверждённые связи — кандидаты на проверку."""
    v = ctx.view
    out = [Insight("patterns", "pattern",
                   f"{v.name(lv.a)} и {v.name(lv.b)} повторяются вместе ({lv.observations} раз), "
                   f"но независимого подтверждения нет",
                   (lv.a, lv.b), (lv.link_id,), basis="повторение без подтверждения")
           for lv in sorted(v.links.values(), key=lambda l: (-l.observations, l.link_id))
           if lv.observations >= 2 and not lv.established and lv.usable
           and (ctx.focus is None or ctx.focus in (lv.a, lv.b))]
    return _cap(out)


def contradictions(ctx: Context) -> List[Insight]:
    """Оспоренные связи и понятия с противоречащими описаниями."""
    v, out = ctx.view, []
    for lv in sorted(v.links.values(), key=lambda l: l.link_id):
        if lv.status == CONFLICT and (ctx.focus is None or ctx.focus in (lv.a, lv.b)):
            out.append(Insight("contradictions", "contradiction",
                               f"Связь {v.name(lv.a)} — {v.name(lv.b)} оспорена: выяснить, "
                               f"при каких условиях верно каждое наблюдение",
                               (lv.a, lv.b), (lv.link_id,), basis="есть подтверждения и опровержения"))
    neg = re.compile(r"\b(не|нет|без)\b", re.IGNORECASE)
    for cid in ([ctx.focus] if ctx.focus else sorted(v.concepts)):
        descs = v.concepts.get(cid, {}).get("descriptions", [])
        if any(neg.search(d["text"]) for d in descs) and any(not neg.search(d["text"]) for d in descs):
            out.append(Insight("contradictions", "question",
                               f"Описания «{v.name(cid)}» расходятся: есть утверждения с отрицанием и без",
                               (cid,), basis="противоречащие описания понятия"))
    return _cap(out)


def thought_experiment(ctx: Context) -> List[Insight]:
    """Мысленный эксперимент: что потеряет опору, если самая слабая причинная связь неверна."""
    v, out = ctx.view, []
    weak = sorted((lv for lv in v.links.values() if lv.causal and lv.usable),
                  key=lambda l: (l.rank, l.observations, l.link_id))
    for lv in weak[:3]:
        if ctx.focus and ctx.focus not in (lv.a, lv.b):
            continue
        downstream = []
        frontier = [lv.b]
        while frontier and len(downstream) < 6:
            node = frontier.pop(0)
            for e in v.effects_of(node):
                if e.b not in downstream and e.b != lv.a:
                    downstream.append(e.b)
                    frontier.append(e.b)
        lost = ", ".join(v.name(x) for x in downstream) or "только сама связь"
        out.append(Insight("thought_experiment", "question",
                           f"Если «{v.name(lv.a)} → {v.name(lv.b)}» неверно, без опоры останутся: {lost}",
                           (lv.a, lv.b) + tuple(downstream), (lv.link_id,),
                           basis=f"самая слабая причинная связь ({lv.level})"))
    return _cap(out)


def assumptions(ctx: Context) -> List[Insight]:
    """Пересмотр исходных предположений: выводы, держащиеся на одном источнике."""
    v, out = ctx.view, []
    for lv in sorted(v.links.values(), key=lambda l: (-l.rank, l.link_id)):
        if ctx.focus and ctx.focus not in (lv.a, lv.b):
            continue
        if lv.observations >= 2 and len(lv.roots) == 1:
            out.append(Insight("assumptions", "question",
                               f"Связь {v.name(lv.a)} — {v.name(lv.b)} держится только на источнике "
                               f"«{lv.roots[0]}»: нужен независимый",
                               (lv.a, lv.b), (lv.link_id,), basis="один корневой источник"))
    return _cap(out)


def scenario(ctx: Context) -> List[Insight]:
    """Моделирование: краткий прогноз по причинным цепочкам (core/sce/scenarios.py)."""
    if ctx.scenario_builder is None or not ctx.focus:
        return []
    preds = ctx.scenario_builder(ctx.view, ctx.focus)
    return _cap([Insight("scenario", "scenario",
                         f"Если изменится «{ctx.view.name(ctx.focus)}»: возможно, {p['text']} "
                         f"({p['horizon']}, неопределённость {p['uncertainty']})",
                         (ctx.focus,), tuple(p.get("basis", ())), basis="прогноз, не факт")
                 for p in preds])


LLM_PROMPT = (
    "Ты помогаешь искать гипотезы. Дано понятие и его известные связи. Предложи до 3 других "
    "понятий из этого же списка, с которыми оно может быть связано, но связь ещё не записана. "
    "Отвечай только строками вида: ПОНЯТИЕ | почему. Ничего не выдумывай вне списка.\n\n"
    "Понятие: {focus}\nИзвестные связи: {known}\nСписок понятий: {names}\n"
)


def llm_proposer(ctx: Context) -> List[Insight]:
    """Языковая модель предлагает гипотезы. Это не доказательство."""
    if ctx.llm is None:
        return []
    v, out = ctx.view, []
    for a in _foci(ctx)[:2]:
        names = [v.name(c) for c in sorted(v.concepts) if c != a][:40]
        known = [v.name(n) for n in sorted(v.neighbors(a))][:10]
        try:
            answer = ctx.llm(LLM_PROMPT.format(focus=v.name(a), known=", ".join(known) or "нет",
                                               names=", ".join(names)))
        except Exception:
            answer = None
        if not answer:
            continue
        for line in str(answer).splitlines()[:6]:
            target, _, why = line.partition("|")
            cid = v.find_concept(target.strip(" -•*0123456789.").strip())
            if not cid or cid == a or v.connected(a, cid):
                continue
            out.append(Insight("llm", "hypothesis",
                               f"{v.name(a)} может быть связано с {v.name(cid)} (предложение LLM: {why.strip()[:120]})",
                               (a, cid), (), v.pair_key(a, cid), basis="предложение языковой модели"))
    return _cap(out)


BUILTIN: Tuple[Strategy, ...] = (
    Strategy("associative", "Ассоциативное", "общий сосед двух понятий", associative, proposes_links=True),
    Strategy("causal", "Причинно-следственное", "цепочки причин A→B→C", causal, proposes_links=True),
    Strategy("causal_evidence", "Проверка причинных оснований",
             "независимость корневых источников на альтернативных причинных маршрутах",
             causal_evidence, proposes_links=True),
    Strategy("analogy", "Аналогии", "похожие понятия делят связи", analogy, proposes_links=True),
    Strategy("patterns", "Поиск закономерностей", "повторения без подтверждения", patterns),
    Strategy("contradictions", "Проверка противоречий", "оспоренные связи и расходящиеся описания", contradictions),
    Strategy("thought_experiment", "Мысленный эксперимент", "что если слабая связь неверна", thought_experiment),
    Strategy("scenario", "Моделирование сценариев", "прогноз по причинным цепочкам", scenario),
    Strategy("backward", "Обратный анализ", "от результата к причинам", backward, proposes_links=True),
    Strategy("assumptions", "Пересмотр предположений", "выводы на одном источнике", assumptions),
    Strategy("llm", "Предложения LLM", "гипотезы языковой модели, не доказательство", llm_proposer,
             proposes_links=True),
)


def combine(first: Strategy, second: Strategy) -> Strategy:
    """Новая стратегия: вторая работает от понятий, найденных первой."""
    def run(ctx: Context) -> List[Insight]:
        found = first.run(ctx)
        foci = []
        for ins in found:
            for c in ins.concepts:
                if c not in foci and c != ctx.focus:
                    foci.append(c)
        out = []
        for c in foci[:3]:
            sub = Context(ctx.view, c, ctx.llm, ctx.scenario_builder, ctx.extra)
            for ins in second.run(sub):
                out.append(Insight(f"{first.name}+{second.name}", ins.kind, ins.text, ins.concepts,
                                   ins.links, ins.pair, ins.causal, f"{ins.basis}; от «{ctx.view.name(c)}»"))
        return _cap(out)

    return Strategy(f"{first.name}+{second.name}", f"{first.title} → {second.title}",
                    f"{second.title} от понятий, найденных стратегией «{first.title}»", run,
                    proposes_links=second.proposes_links, experimental=True,
                    parts=(first.name, second.name))


# ------------------------------------------------------------ registry and learning

class Strategies:
    def __init__(self, store: KnowledgeStore, config):
        self.store = store
        self.config = config
        self._all: Dict[str, Strategy] = {s.name: s for s in BUILTIN}
        for ev in store.events("strategy"):
            if ev["type"] == "strategy.composed":
                a, b = ev["data"]["parts"]
                if a in self._all and b in self._all:
                    s = combine(self._all[a], self._all[b])
                    self._all[s.name] = s

    def all(self) -> Dict[str, Strategy]:
        return dict(self._all)

    def get(self, name: str) -> Strategy:
        return self._all[name]

    def is_active(self, name: str) -> bool:
        s = self._all[name]
        default = not s.experimental
        return bool(self.config.get(f"strategy.{name}.active", default))

    def active(self, *, llm_available: bool) -> List[Strategy]:
        return [s for name, s in sorted(self._all.items())
                if self.is_active(name) and (name != "llm" or llm_available)]

    def compose(self, a: str, b: str, reason: str = "") -> Strategy:
        """Создать новую стратегию из двух. Она экспериментальная, пока владелец не одобрит."""
        s = combine(self._all[a], self._all[b])
        if s.name not in self._all:
            self.store.emit("strategy.composed", {"name": s.name, "parts": [a, b], "reason": reason})
            self._all[s.name] = s
        return s

    def record_produced(self, strategy: str, record_id: str, context: str) -> None:
        self.store.emit("strategy.produced", {"strategy": strategy, "record_id": record_id, "context": context})

    def record_outcome(self, record_id: str, outcome: str) -> None:
        if outcome not in ("confirmed", "refuted"):
            raise ValueError(outcome)
        self.store.emit("strategy.outcome", {"record_id": record_id, "outcome": outcome})

    def performance(self) -> Dict[Tuple[str, str], Dict[str, int]]:
        """(стратегия, контекст) -> {produced, confirmed, refuted}."""
        produced: Dict[str, Tuple[str, str]] = {}
        stats: Dict[Tuple[str, str], Dict[str, int]] = {}
        for ev in self.store.events("strategy"):
            d = ev["data"]
            if ev["type"] == "strategy.produced":
                key = (d["strategy"], d["context"])
                produced[d["record_id"]] = key
                stats.setdefault(key, {"produced": 0, "confirmed": 0, "refuted": 0})["produced"] += 1
            elif ev["type"] == "strategy.tried":
                stats.setdefault((d["strategy"], d["context"]), {"produced": 0, "confirmed": 0, "refuted": 0})
            elif ev["type"] == "strategy.outcome" and d["record_id"] in produced:
                stats[produced[d["record_id"]]][d["outcome"]] += 1
        return stats

    def score(self, name: str, context: str) -> float:
        """Оценка Лапласа: (подтверждено + 1) / (решено + 2), сначала по контексту."""
        perf = self.performance()
        s = perf.get((name, context)) or {}
        decided = s.get("confirmed", 0) + s.get("refuted", 0)
        if decided == 0:
            total = [v for (n, _), v in perf.items() if n == name]
            c = sum(v["confirmed"] for v in total)
            r = sum(v["refuted"] for v in total)
            return (c + 1) / (c + r + 2)
        return (s["confirmed"] + 1) / (decided + 2)

    def choose(self, context: str, *, llm_available: bool, exclude: Tuple[str, ...] = ()) -> Strategy:
        """Сначала то, что в этом контексте ещё не пробовали; затем лучшая оценка."""
        candidates = [s for s in self.active(llm_available=llm_available) if s.name not in exclude]
        if not candidates:
            candidates = self.active(llm_available=llm_available)
        perf = self.performance()
        untried = [s for s in candidates if (s.name, context) not in perf]
        if untried:
            return sorted(untried, key=lambda s: s.name)[0]
        return sorted(candidates, key=lambda s: (-self.score(s.name, context), s.name))[0]
