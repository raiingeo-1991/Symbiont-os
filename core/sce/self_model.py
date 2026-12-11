"""SCE: модель себя (SCE, раздел 6).

Способности Symbiont — это тоже знания, и они проходят ту же оценку:
- «подтверждено практикой» — только после реальных успешных попыток;
- «предполагается» — есть основания, но нет практики;
- «пока неизвестно» — данных нет.

Симуляция записывается, но не считается доказательством способности.
Ошибки не стираются: неудачная попытка — часть опыта.
"""

from __future__ import annotations

from typing import Dict, List

from core.sce.knowledge import (
    CONFLICT, REVISED, SUPPORTED, UNVERIFIABLE, VALIDATED,
    KnowledgeRecord,
)
from core.sce.store import KnowledgeStore

SELF_PREFIX = "self:"

CONFIRMED = "подтверждено практикой"
ASSUMED = "предполагается"
UNKNOWN_LABEL = "пока неизвестно"
DISPUTED = "есть противоречия"
NOT_CAPABLE = "не подтвердилось"


def _label(status: str) -> str:
    if status == VALIDATED:
        return CONFIRMED
    if status == SUPPORTED:
        return ASSUMED
    if status == CONFLICT:
        return DISPUTED
    if status == REVISED:
        return NOT_CAPABLE
    if status == UNVERIFIABLE:
        return UNKNOWN_LABEL
    return UNKNOWN_LABEL


class SelfModel:
    def __init__(self, store: KnowledgeStore, node_id: str = "self"):
        self.store = store
        self.node_id = node_id

    def _subject(self, capability: str) -> str:
        capability = (capability or "").strip()
        if not capability:
            raise ValueError("capability не может быть пустым")
        return SELF_PREFIX + capability

    def _record(self, capability: str) -> KnowledgeRecord | None:
        found = self.store.find(subject=self._subject(capability))
        return found[0] if found else None

    def claim(self, capability: str, description: str, *, scope: str = "") -> KnowledgeRecord:
        """Предположить, что Symbiont умеет что-то. Это гипотеза, а не факт."""
        existing = self._record(capability)
        if existing is not None:
            return existing
        return self.store.create(
            description,
            self._subject(capability),
            kind="hypothesis",
            context={"scope": scope} if scope else {},
            falsifiers=["Реальная попытка в этой области закончилась неудачей"],
        )

    def record_attempt(
        self,
        capability: str,
        success: bool,
        note: str,
        *,
        scope: str = "",
        simulated: bool = False,
    ) -> KnowledgeRecord:
        """Записать попытку. Только реальная успешная попытка подтверждает."""
        record = self._record(capability)
        if record is None:
            record = self.claim(capability, f"Symbiont умеет: {capability}", scope=scope)
        self.store.add_check(
            record.record_id,
            note,
            bool(success),
            scope=scope,
            simulated=simulated,
        )
        if not simulated:
            self.store.add_evidence(
                record.record_id,
                "support" if success else "counter",
                self.node_id,
                root_source_id=f"{self.node_id}:practice",
                source_kind="self_check",
                note=note,
            )
        return self.store.get(record.record_id)

    def describe(self) -> List[Dict[str, str]]:
        out = []
        for record in self.store.find():
            if not record.subject.startswith(SELF_PREFIX):
                continue
            real = [c for c in record.checks if not c.simulated]
            out.append({
                "capability": record.subject[len(SELF_PREFIX):],
                "label": _label(record.status),
                "status": record.status,
                "real_attempts": str(len(real)),
                "real_failures": str(sum(1 for c in real if not c.passed)),
                "simulations": str(sum(1 for c in record.checks if c.simulated)),
            })
        return sorted(out, key=lambda x: x["capability"])
