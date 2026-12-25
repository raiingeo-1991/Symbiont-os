"""SCE: настройки мышления с историей.

Каждое изменение — событие с прежним значением и основанием (предложение
владельцу или его команда), поэтому любое изменение можно откатить.
Симбионт сам настройки не меняет: только через одобренное предложение
(core/sce/lab.py) или если владелец явно доверил ему такой вид изменений.
"""

from __future__ import annotations

from typing import Any, Dict, List

from core.provenance import guard
from core.sce.store import KnowledgeStore

DEFAULTS: Dict[str, Any] = {
    "cycle.daily_budget": 40,          # шагов мышления в сутки
    "worker.interval_seconds": 1800,   # фоновый шаг раз в 30 минут
    "worker.steps_per_tick": 2,
    "llm.in_background": False,        # LLM в фоне расходует батарею
    "llm.in_foreground": True,
    "structure.auto": True,            # сам перестраивает отделения
    "thought.max_hypotheses": 3,       # гипотез за один шаг
    "dialogue.context": True,          # в ответах различать «проверено» и «с твоих слов»
    "dialogue.notes": True,            # замечать противоречия в сообщениях владельца
    "dialogue.proactive": True,        # предлагать проверить важное непроверенное
}


class Config:
    def __init__(self, store: KnowledgeStore):
        self.store = store

    def values(self) -> Dict[str, Any]:
        out = dict(DEFAULTS)
        for ev in self.store.events("config"):
            if ev["type"] == "config.changed":
                out[ev["data"]["key"]] = ev["data"]["value"]
        return out

    def get(self, key: str, default: Any = None) -> Any:
        values = self.values()
        if key in values:
            return values[key]
        return DEFAULTS.get(key, default)

    def history(self, key: str) -> List[Dict[str, Any]]:
        return [ev for ev in self.store.events("config")
                if ev["type"] == "config.changed" and ev["data"]["key"] == key]

    def set(self, key: str, value: Any, *, by: str, proposal_id: str = "", reason: str = "") -> None:
        """Изменить настройку. by — «owner» или «delegated:<вид>»; иначе отказ."""
        if not (by == "owner" or str(by).startswith("delegated:")):
            raise PermissionError("настройки SCE меняет только владелец или по его доверию")
        guard("sce.settings")
        if not key or not isinstance(key, str):
            raise ValueError("пустой ключ")
        previous = self.get(key)
        if previous == value:
            return
        self.store.emit("config.changed", {
            "key": key, "value": value, "previous": previous,
            "by": by, "proposal_id": proposal_id, "reason": reason,
        })

    def delegated(self, kind: str) -> bool:
        return bool(self.get(f"delegate.{kind}", False))
