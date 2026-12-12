"""Opt-in, passive runtime interaction tracing for PGI.

This module records only explicitly instrumented interactions. It does not
monkey-patch imports, inspect arbitrary arguments, or infer absent edges.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Iterable
import hashlib
import json
import time


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(source: str, target: str, operation: str, timestamp_ns: int) -> str:
    raw = f"{source}|{target}|{operation}|{timestamp_ns}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class RuntimeInteraction:
    interaction_id: str
    source_component: str
    target_component: str
    operation: str
    observed_at: str
    duration_ms: float | None
    outcome: str
    provenance: str
    trace_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RuntimeInteractionRecorder:
    """Thread-safe recorder. Persistence is opt-in via jsonl_path."""

    def __init__(self, *, jsonl_path: str | Path | None = None,
                 max_events: int = 10000, enabled: bool = True):
        if max_events < 1:
            raise ValueError("max_events must be >= 1")
        self.enabled = bool(enabled)
        self.max_events = int(max_events)
        self.jsonl_path = Path(jsonl_path) if jsonl_path is not None else None
        self._events: list[RuntimeInteraction] = []
        self._lock = RLock()
        self.dropped_events = 0
        self.persistence_errors = 0

    def record(self, *, source_component: str, target_component: str,
               operation: str, duration_ms: float | None = None,
               outcome: str = "SUCCESS", provenance: str = "explicit_hook",
               trace_id: str | None = None) -> RuntimeInteraction | None:
        if not self.enabled:
            return None
        for field_name, value in (("source_component", source_component),
                                  ("target_component", target_component),
                                  ("operation", operation)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
        if duration_ms is not None and duration_ms < 0:
            raise ValueError("duration_ms must be >= 0")
        timestamp_ns = time.time_ns()
        event = RuntimeInteraction(
            interaction_id=_stable_id(source_component, target_component,
                                      operation, timestamp_ns),
            source_component=source_component,
            target_component=target_component,
            operation=operation,
            observed_at=_utc_now(),
            duration_ms=float(duration_ms) if duration_ms is not None else None,
            outcome=str(outcome),
            provenance=str(provenance),
            trace_id=trace_id,
        )
        with self._lock:
            if len(self._events) >= self.max_events:
                self._events.pop(0)
                self.dropped_events += 1
            self._events.append(event)
            if self.jsonl_path is not None:
                try:
                    self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
                    with self.jsonl_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(event.to_dict(), sort_keys=True) + "\n")
                except OSError:
                    self.persistence_errors += 1
        return event

    def snapshot(self) -> tuple[RuntimeInteraction, ...]:
        with self._lock:
            return tuple(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def report(self) -> dict[str, Any]:
        events = self.snapshot()
        edges: dict[tuple[str, str], int] = {}
        for event in events:
            key = (event.source_component, event.target_component)
            edges[key] = edges.get(key, 0) + 1
        return {
            "status": "PARTIAL" if self.dropped_events or self.persistence_errors else "OBSERVED",
            "observed_event_count": len(events),
            "dropped_event_count": self.dropped_events,
            "persistence_errors": self.persistence_errors,
            "edges": [
                {"source": source, "target": target, "observed_count": count,
                 "evidence_type": "RUNTIME_OBSERVED"}
                for (source, target), count in sorted(edges.items())
            ],
            "absence_semantics": "NO_OBSERVATION_IS_NOT_PROOF_OF_NO_INTERACTION",
        }


def trace_interaction(recorder: RuntimeInteractionRecorder, *,
                      source_component: str, target_component: str,
                      operation: str, trace_id: str | None = None):
    """Decorator for an explicitly selected call boundary."""
    def decorate(func: Callable):
        @wraps(func)
        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            outcome = "SUCCESS"
            try:
                return func(*args, **kwargs)
            except BaseException:
                outcome = "ERROR"
                raise
            finally:
                elapsed = (time.perf_counter() - started) * 1000.0
                recorder.record(
                    source_component=source_component,
                    target_component=target_component,
                    operation=operation,
                    duration_ms=elapsed,
                    outcome=outcome,
                    provenance=f"decorator:{func.__module__}.{func.__qualname__}",
                    trace_id=trace_id,
                )
        return wrapped
    return decorate


def build_runtime_graph(events: Iterable[RuntimeInteraction]) -> dict[str, Any]:
    """Build only observed edges; does not merge static-import evidence."""
    counts: dict[tuple[str, str], int] = {}
    operations: dict[tuple[str, str], set[str]] = {}
    for event in events:
        key = (event.source_component, event.target_component)
        counts[key] = counts.get(key, 0) + 1
        operations.setdefault(key, set()).add(event.operation)
    return {
        "graph_type": "RUNTIME_OBSERVED",
        "completeness": "PARTIAL",
        "edges": [
            {"source": s, "target": t, "observed_count": n,
             "operations": sorted(operations[(s, t)])}
            for (s, t), n in sorted(counts.items())
        ],
        "interpretation": "Observed edges are evidence of interactions; missing edges are UNKNOWN.",
    }
