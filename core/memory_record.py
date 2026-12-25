"""Canonical MemoryRecord value object."""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from core.asking import news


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


def thought(record):
    """Мысль целиком, если сама запись — кусок, а если нет — её слова."""
    return getattr(record, "whole", "") or record.text


def meant(record):
    """Что этой записью рассказано: из «приехал Марек, что приготовить?» — «приехал Марек». Вопрос остаётся собой."""
    text = thought(record)
    return news(text) or text
