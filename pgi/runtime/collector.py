"""Explicit, read-only collector for runtime interactions."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from typing import Iterable
from .events import RuntimeInteraction


class RuntimeInteractionCollector:
    """Collects events explicitly supplied by trusted instrumentation.

    This class does not monkey-patch, hook, or inspect process internals.
    Missing events are never interpreted as proof that an edge does not exist.
    """
    def __init__(self) -> None:
        self._events: list[RuntimeInteraction] = []
        self._event_ids: set[str] = set()

    def record(self, event: RuntimeInteraction) -> bool:
        if not isinstance(event, RuntimeInteraction):
            raise TypeError("event must be RuntimeInteraction")
        if event.event_id in self._event_ids:
            return False
        self._events.append(event)
        self._event_ids.add(event.event_id)
        return True

    def extend(self, events: Iterable[RuntimeInteraction]) -> int:
        added = 0
        for event in events:
            added += int(self.record(event))
        return added

    def snapshot(self) -> list[dict]:
        return [asdict(event) for event in self._events]

    def graph(self) -> dict:
        edges: dict[tuple[str, str, str], int] = Counter()
        for event in self._events:
            edges[(event.source_component, event.target_component,
                   event.interaction_type)] += 1
        return {
            "status": "OBSERVED_SUBGRAPH" if edges else "UNKNOWN",
            "completeness": "PARTIAL",
            "edges": [
                {"source": s, "target": t, "type": kind, "observations": count}
                for (s, t, kind), count in sorted(edges.items())
            ],
            "event_count": len(self._events),
            "absence_means_no_dependency": False,
        }
