"""SCE: сила связи и объяснение, почему связь появилась или изменилась.

SCE v0.1, раздел 3: «степень связи определяет сам Symbiont на основании
истории проверок, опыта и новых подтверждений». Первая шкала — ниже. Она
выводится из истории связи и не хранится отдельно, поэтому не может разойтись
с историей. Шкала может меняться: старые оценки пересчитываются из той же истории.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

from core.sce.knowledge import (
    CONFLICT, REFUTED_REASON, REVISED, SUPPORTED, UNVERIFIABLE, VALIDATED, evaluate,
)
from core.sce.store import KnowledgeStore

# Порядок нужен, чтобы понять, окрепла связь или ослабла.
LEVELS = ("отозвана", "оспорена", "кандидат", "повторяется", "поддержана", "подтверждена")

REASON_TEXT = {
    "insufficient_evidence": "данных пока мало",
    "single_source_is_not_enough": "все наблюдения из одного источника",
    "independent_sources_agree": "независимые источники согласны",
    "association_only_causality_unchecked": "есть совпадения, но причина не проверена",
    "supported_and_passed_real_check": "подтверждено реальной проверкой",
    "causal_link_passed_real_check": "причинная связь прошла реальную проверку",
    "support_and_counter_evidence": "есть и подтверждения, и опровержения",
    REFUTED_REASON: "найден контрпример",
    "retracted": "связь отозвана",
    "marked_unverifiable": "проверить нечем",
    "known_missing_information": "известно, каких данных не хватает",
    "research_in_progress": "идёт исследование",
    "counter_evidence_without_universal_claim": "есть только опровержения",
}

QUARANTINE_TEXT = {
    "llm_is_not_independent_evidence": "слова языковой модели",
    "own_conclusion_is_not_evidence": "собственный вывод симбионта",
    "source_not_authenticated": "источник не подтверждён",
    "evidence_not_verified": "сообщение не проверено",
    "out_of_scope": "вне области утверждения",
}


def extra_levels(store: KnowledgeStore) -> List[Dict]:
    """Ступени шкалы, которые Symbiont предложил сам и владелец одобрил.

    Каждая уточняет базовую ступень: {"name", "base", "min_observations",
    "min_sources"}. Хранятся в настройках SCE с историей (config.py).
    """
    marker = len(store.aux.get("config", []))
    cache = getattr(store, "_sce_scale_cache", None)
    if cache and cache[0] == marker:
        return cache[1]
    levels: List[Dict] = []
    for ev in store.aux.get("config", []):
        if ev["type"] == "config.changed" and ev["data"]["key"] == "scale.extra_levels":
            levels = list(ev["data"]["value"] or [])
    store._sce_scale_cache = (marker, levels)
    return levels


@dataclass(frozen=True)
class LinkStrength:
    level: str
    rank: float
    status: str
    observations: int            # все учтённые подтверждения
    independent_sources: int     # различных корневых источников
    counter: int
    real_checks: int


def strength(store: KnowledgeStore, link_id: str) -> LinkStrength:
    link = store.links[link_id]
    record = store.get(link["record_id"])
    verdict = evaluate(record)
    valid = [e for e in record.evidence if e.quarantine_reason() is None]
    support = [e for e in valid if e.relation == "support"]
    counter = [e for e in valid if e.relation == "counter"]
    status = record.status
    if status == REVISED:
        level = "отозвана"
    elif status == CONFLICT:
        level = "оспорена"
    elif status == VALIDATED:
        level = "подтверждена"
    elif status == SUPPORTED:
        level = "поддержана"
    elif len(support) >= 2:
        level = "повторяется"
    else:
        level = "кандидат"
    rank = float(LEVELS.index(level))
    sources = len(verdict.support_roots)
    for extra in extra_levels(store):
        if (extra.get("base") == level and len(support) >= int(extra.get("min_observations", 0))
                and sources >= int(extra.get("min_sources", 0))):
            level, rank = extra["name"], rank + 0.5
            break
    return LinkStrength(
        level=level,
        rank=rank,
        status=status,
        observations=len(support),
        independent_sources=len(verdict.support_roots),
        counter=len(counter),
        real_checks=verdict.passed_checks + verdict.failed_checks,
    )


_STATUS_ORDER = {"REVISED": 0, "CONFLICT": 1, "UNKNOWN": 2, "MISSING": 2, "RESEARCH": 2,
                 "UNVERIFIABLE": 2, "SUPPORTED": 3, "VALIDATED": 4}

ORIGIN_TEXT = {
    "observation": "из наблюдений",
    "refinement": "уточнение противоречия",
    "pattern": "из закономерности",
}


def _origin_text(origin: str) -> str:
    if origin.startswith("reasoning:"):
        return f"родилась в рассуждении (стратегия {origin.split(':', 1)[1]})"
    return ORIGIN_TEXT.get(origin, origin)


def _trigger_text(store: KnowledgeStore, event: Dict) -> str:
    d = event["data"]
    if event["type"] == "evidence.added":
        e = d["evidence"]
        sign = "подтверждение" if e["relation"] == "support" else "опровержение"
        text = store.texts.get(e["source_id"], "")
        quoted = f": «{text[:90]}»" if text else ""
        return f"{sign} от «{e['root_source_id']}» ({e.get('observed_at', '')[:10]}){quoted}"
    if event["type"] == "check.added":
        c = d["check"]
        return f"проверка {'пройдена' if c['passed'] else 'не пройдена'}: {c['description'][:90]}"
    if event["type"] == "record.retracted":
        return "отзыв"
    if event["type"] in ("missing.added", "missing.resolved", "research.opened", "research.closed"):
        return {"missing.added": "известно, чего не хватает", "missing.resolved": "недостающее найдено",
                "research.opened": "открыто исследование", "research.closed": "исследование закрыто"}[event["type"]]
    return event["type"]


def explain(store: KnowledgeStore, link_id: str) -> List[str]:
    """Человекочитаемое объяснение связи: откуда она, на чём держится и почему менялась."""
    from core.sce.store import link_title

    link = store.links[link_id]
    record = store.get(link["record_id"])
    s = strength(store, link_id)
    v = evaluate(record)
    lines = [
        f"Связь: {link_title(store, link)}",
        f"Сила: {s.level} ({s.status}: {REASON_TEXT.get(record.reason, record.reason)})",
        f"Наблюдений: {s.observations}, независимых источников: {s.independent_sources}, "
        f"опровержений: {s.counter}, реальных проверок: {s.real_checks}",
        f"Происхождение: {_origin_text(link.get('origin', 'observation'))}",
    ]
    if link.get("parents"):
        lines.append("Родилась из:")
        for pid in link["parents"]:
            if pid in store.links:
                lines.append(f"  ← {link_title(store, store.links[pid])} — {strength(store, pid).level}")
    children = [l for l in store.links.values() if link_id in l.get("parents", [])]
    if children:
        lines.append("Породила:")
        for c in sorted(children, key=lambda x: x["link_id"])[:6]:
            lines.append(f"  → {link_title(store, c)} — {strength(store, c['link_id']).level}")
    for ev in store.events("thought"):
        if ev["type"] == "thought.refined" and ev["data"]["parent"] == link_id:
            d = ev["data"]
            lines.append(f"Противоречие уточнено: верна при «{d['when_true']}»"
                         + (f", не верна при «{d['when_false']}»" if d.get("when_false") else ""))
    if record.evidence:
        lines.append("Основания:")
        for e in record.evidence:
            mark = "+" if e.relation == "support" else "−"
            why = e.quarantine_reason()
            note = f" [не учтено: {QUARANTINE_TEXT.get(why, why)}]" if why else ""
            text = store.texts.get(e.source_id, "")
            quoted = f" «{text[:70]}»" if text else ""
            lines.append(f"  {mark} {e.source_id} (источник {e.root_source_id}, {e.observed_at[:10]}){quoted}{note}")
    if record.alternatives:
        lines.append("Другие объяснения:")
        lines.extend(f"  • {x}" for x in record.alternatives)
    if record.falsifiers:
        lines.append("Что опровергло бы связь:")
        lines.extend(f"  • {x}" for x in record.falsifiers)

    history = store.history(record.record_id)
    changes = []
    trigger = None
    for h in history:
        if h["type"] == "verdict.changed":
            changes.append((h, trigger))
            trigger = None
        elif h["type"] not in ("record.created",):
            trigger = h
    meaningful = [(h, trig) for h, trig in changes[1:] if h["data"]["from"] != h["data"]["to"]]
    if meaningful:
        lines.append("Почему менялась:")
        for h, trig in meaningful:
            d = h["data"]
            up = _STATUS_ORDER.get(d["to"], 2) > _STATUS_ORDER.get(d["from"], 2)
            verb = "окрепла" if up else "ослабла"
            reason = REASON_TEXT.get(d["reason"], d["reason"])
            cause = f" после того как пришло {_trigger_text(store, trig)}" if trig else ""
            lines.append(f"  {h['at'][:16]}: {verb} ({d['from']} → {d['to']}){cause}. Теперь: {reason}.")
    if v.open_questions:
        lines.append("Открытые вопросы:")
        lines.extend(f"  ? {q}" for q in v.open_questions)
    return lines


def snapshot_levels(store: KnowledgeStore) -> Dict[str, Tuple[str, int, str]]:
    """link_id -> (уровень, ранг, статус). Для сравнения запусков."""
    out = {}
    for link_id in store.links:
        s = strength(store, link_id)
        out[link_id] = (s.level, s.rank, s.status)
    return out


__all__ = ["LEVELS", "LinkStrength", "strength", "explain", "snapshot_levels", "UNVERIFIABLE"]
