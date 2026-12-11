"""SCE: очередь исследований и один шаг цикла мышления.

Очередь (SCE, раздел 7): приоритеты
  0 — требования Закона и безопасность;
  1 — последствия и обстоятельства, касающиеся владельца;
  2 — остальные исследовательские задачи.

Цикл (SCE, раздел 15), первый срез:
  1. взять самую важную открытую задачу в пределах дневного бюджета;
  2. заново оценить запись по накопленным данным;
  3. сформулировать, чего не хватает (вопросы, а не действия);
  4. закрыть исследование, если вывод окончательный для текущих данных;
  5. записать сам факт шага в историю.

Цикл ничего не делает во внешнем мире: у него нет инструментов, сети и
разрешений. Внутреннее рассуждение не даёт права на действие (SCE, раздел 13).
Бюджет нужен, чтобы самостоятельное мышление не съедало батарею телефона.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from core.sce.knowledge import (
    REVISED, UNVERIFIABLE, VALIDATED, KnowledgeRecord, evaluate,
)
from core.sce.store import KnowledgeStore

# Для этих выводов при текущих данных исследовать больше нечего.
# Новое доказательство всё равно вызовет пересмотр.
SETTLED = (VALIDATED, UNVERIFIABLE, REVISED)

PRIORITY_LABELS = {
    0: "Закон и безопасность",
    1: "владелец",
    2: "остальное",
}


@dataclass(frozen=True)
class CycleReport:
    record_id: str
    subject: str
    priority: int
    status: str
    reason: str
    open_questions: Tuple[str, ...]
    closed: bool


class ResearchQueue:
    def __init__(self, store: KnowledgeStore):
        self.store = store

    def items(self) -> List[KnowledgeRecord]:
        open_items = [r for r in self.store.find() if r.research_open]
        # Сначала важнее (меньше число), затем то, что дольше ждёт.
        return sorted(open_items, key=lambda r: (r.research_priority, r.updated_at, r.record_id))

    def next(self, exclude: Optional[set] = None) -> Optional[KnowledgeRecord]:
        exclude = exclude or set()
        for record in self.items():
            if record.record_id not in exclude:
                return record
        return None


class ThinkingCycle:
    def __init__(self, store: KnowledgeStore, daily_budget: int = 20):
        if daily_budget < 0:
            raise ValueError("daily_budget не может быть отрицательным")
        self.store = store
        self.queue = ResearchQueue(store)
        self.daily_budget = int(daily_budget)
        self._day = None
        self._spent = 0

    def _today(self) -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def budget_left(self) -> int:
        if self._day != self._today():
            return self.daily_budget
        return max(0, self.daily_budget - self._spent)

    def run_once(self, exclude: Optional[set] = None) -> Optional[CycleReport]:
        """Один шаг. None — нет задач или бюджет на сегодня исчерпан."""
        today = self._today()
        if self._day != today:
            self._day, self._spent = today, 0
        if self._spent >= self.daily_budget:
            return None
        record = self.queue.next(exclude)
        if record is None:
            return None
        self._spent += 1

        verdict = evaluate(record)
        questions = list(verdict.open_questions)
        closed = False
        if verdict.status in SETTLED and not record.missing:
            self.store.close_research(record.record_id, f"settled:{verdict.status}")
            closed = True
        self.store.note_cycle(record.record_id, verdict.status, questions)
        current = self.store.get(record.record_id)
        return CycleReport(
            record_id=current.record_id,
            subject=current.subject,
            priority=record.research_priority,
            status=current.status,
            reason=current.reason,
            open_questions=tuple(questions),
            closed=closed,
        )

    def run(self, max_steps: int = 5) -> List[CycleReport]:
        # Каждую задачу — не больше одного раза за запуск: без новых данных
        # повторная оценка ничего не изменит.
        reports: List[CycleReport] = []
        seen: set = set()
        for _ in range(max(0, int(max_steps))):
            report = self.run_once(seen)
            if report is None:
                break
            seen.add(report.record_id)
            reports.append(report)
        return reports
