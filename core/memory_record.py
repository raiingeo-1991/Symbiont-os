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

    def export(self):
        return asdict(self)
