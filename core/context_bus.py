"""Context bus shared by Symbiont subsystems (extracted from symbiont_core.py)."""

from __future__ import annotations

import threading


class ContextBus:
    """
    Runtime semantic context.

    ContextBus is NOT a second memory store.
    MemoryVault remains the source of truth.

    The bus holds a derived semantic snapshot of the current work:
        identity
        project
        goal
        open_loops
        principles
        preferences
        recent_work
        current_state
        next_step
        constraints

    This allows a fresh Symbiont process to reconstruct meaning from
    persistent memory without requiring an LLM.
    """

    GROUPS = (
        "identity",
        "project",
        "goal",
        "open_loops",
        "principles",
        "preferences",
        "recent_work",
        "current_state",
        "next_step",
        "constraints",
    )

    def __init__(self):
        self.lock = threading.RLock()
        self.data = {}

    def update(self, **kwargs):
        with self.lock:
            for key, value in kwargs.items():
                self.data[key] = value
        return self.snapshot()

    def set_group(self, name, value):
        name = str(name).strip().lower()
        if name not in self.GROUPS:
            raise ValueError(
                f"Unknown semantic group: {name}. "
                f"Allowed: {', '.join(self.GROUPS)}"
            )
        with self.lock:
            self.data[name] = value
        return value

    def get_group(self, name, default=None):
        with self.lock:
            return self.data.get(str(name).strip().lower(), default)

    def snapshot(self):
        with self.lock:
            return {
                key: value
                for key, value in self.data.items()
            }

    def get(self):
        return self.snapshot() if self.data else None

    def clear(self):
        with self.lock:
            self.data.clear()

    def has(self, name):
        with self.lock:
            return str(name).strip().lower() in self.data

    def missing(self):
        with self.lock:
            return [
                name for name in self.GROUPS
                if name not in self.data
            ]

    def summary(self):
        with self.lock:
            return {
                "groups": list(self.data.keys()),
                "complete": not self.missing(),
                "missing": self.missing(),
            }
