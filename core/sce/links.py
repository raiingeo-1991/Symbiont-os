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


@dataclass(frozen=True)
class LinkStrength:
    level: str
    rank: int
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
    return LinkStrength(
        level=level,
        rank=LEVELS.index(level),
        status=status,
        observations=len(support),
        independent_sources=len(verdict.support_roots),
        counter=len(counter),
        real_checks=verdict.passed_checks + verdict.failed_checks,
    )


def explain(store: KnowledgeStore, link_id: str) -> List[str]:
    """Человекочитаемое объяснение связи: откуда она и почему такая."""
    link = store.links[link_id]
    record = store.get(link["record_id"])
    a, b = store.concepts[link["a"]], store.concepts[link["b"]]
    s = strength(store, link_id)
    v = evaluate(record)
    lines = [
        f"Связь: {a['name']} — {link['relation']} — {b['name']}",
        f"Сила: {s.level} ({s.status}: {REASON_TEXT.get(record.reason, record.reason)})",
        f"Наблюдений: {s.observations}, независимых источников: {s.independent_sources}, "
        f"опровержений: {s.counter}, реальных проверок: {s.real_checks}",
    ]
    if record.evidence:
        lines.append("Откуда:")
        for e in record.evidence:
            mark = "+" if e.relation == "support" else "−"
            why = e.quarantine_reason()
            note = f" [не учтено: {QUARANTINE_TEXT.get(why, why)}]" if why else ""
            lines.append(f"  {mark} {e.source_id} (источник {e.root_source_id}, {e.observed_at[:10]}){note}")
    if record.alternatives:
        lines.append("Другие объяснения:")
        lines.extend(f"  • {x}" for x in record.alternatives)
    if record.falsifiers:
        lines.append("Что опровергло бы связь:")
        lines.extend(f"  • {x}" for x in record.falsifiers)
    changes = [h for h in store.history(record.record_id) if h["type"] == "verdict.changed"]
    if len(changes) > 1:
        lines.append("Как менялась:")
        for h in changes[1:]:
            d = h["data"]
            tag = " (пересмотр)" if d.get("revision") else ""
            reason = REASON_TEXT.get(d["reason"], d["reason"])
            if d["from"] == d["to"]:
                lines.append(f"  {h['at'][:16]}: {d['to']}, причина уточнена — {reason}")
            else:
                lines.append(f"  {h['at'][:16]}: {d['from']} → {d['to']}{tag} — {reason}")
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
