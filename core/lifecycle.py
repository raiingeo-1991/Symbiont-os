"""Small, retryable coordinator for Core background component shutdown."""

from __future__ import annotations

import threading
from typing import Callable, Dict, List, Tuple


class BackgroundLifecycle:
    """Stop registered background components before Core resources are closed.

    Components are stopped in registration order. A component is considered
    stopped only when its stop callback returns anything except ``False``.
    Failed callbacks remain eligible for a later retry.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._components: List[Tuple[str, Callable[[], object]]] = []
        self._stopped = set()

    def register(self, name: str, stop: Callable[[], object]) -> None:
        key = str(name).strip()
        if not key:
            raise ValueError("background component name must not be empty")
        if not callable(stop):
            raise TypeError("background component stop callback must be callable")
        with self._lock:
            if any(existing == key for existing, _ in self._components):
                raise ValueError(f"background component already registered: {key}")
            self._components.append((key, stop))

    def stop_all(self) -> bool:
        with self._lock:
            pending = [item for item in self._components if item[0] not in self._stopped]

        all_stopped = True
        for name, stop in pending:
            try:
                result = stop()
                stopped = result is not False
            except Exception:
                stopped = False

            with self._lock:
                if stopped:
                    self._stopped.add(name)
                else:
                    all_stopped = False
        return all_stopped

    def status(self) -> Dict[str, object]:
        with self._lock:
            names = [name for name, _ in self._components]
            stopped = set(self._stopped)
        return {
            "registered": names,
            "stopped": [name for name in names if name in stopped],
            "pending": [name for name in names if name not in stopped],
        }
