"""Canonical MemoryRecord value object."""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class MemoryRecord:
    memory_id: str
    text: str
    kind: str
    importance: int
    created_at: str
    updated_at: str
    source: str = "internal"
    project: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    recall_count: int = 0
    last_recall: Optional[str] = None
    # Мысль целиком, если сказано куском или латиницей: «машина опять не заводится». Это не запись, а понятое рядом
    # с ней: наружу не уходит и стирается, когда владелец забывает то, из чего понято (таблица thoughts).
    whole = ""

    def export(self):
        return asdict(self)


def meant(record):
    """Что этой записью сказано: мысль целиком, а если она и так целая — сами слова."""
    return getattr(record, "whole", "") or record.text
