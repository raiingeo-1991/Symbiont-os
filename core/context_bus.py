"""Context bus shared by Symbiont subsystems (extracted from symbiont_core.py)."""

from __future__ import annotations

import threading
from functools import partial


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

    Ещё шина соединяет модули мышления, которые друг о друге не знают: один говорит, о чём его
    можно спросить (offer), другой спрашивает (ask). Знания остаются у того, кто понял, шина их
    не хранит. Сбой одного модуля остальным не мешает, но и не прячется: о нём узнаёт on_fault.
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
        self._offers = {}               # о чём -> {кто: функция}
        self._broken = set()            # о каких сбоях уже сообщили
        self.on_fault = None            # куда сообщить о сбое: (о чём, кто, исключение)

    def offer(self, topic, source, answer):
        with self.lock:
            self._offers.setdefault(topic, {})[source] = answer

    def ask(self, topic, *args):
        """{кто: что ответил}. Молчащих и сломавшихся здесь нет."""
        with self.lock:
            offers = list(self._offers.get(topic, {}).items())
        answers = {source: self._answer(topic, source, answer, *args) for source, answer in offers}
        return {source: known for source, known in answers.items() if known}

    def _answer(self, topic, source, answer, *args):
        """Что ответил модуль; None, если сломался. Ответ-функция защищена так же, как и он сам."""
        try:
            known = answer(*args)
        except Exception as exc:
            with self.lock:
                told = (topic, source, type(exc)) in self._broken
                self._broken.add((topic, source, type(exc)))
            if self.on_fault is not None and not told:      # один раз, а не на каждом слове
                self.on_fault(topic, source, exc)
            return None
        return partial(self._answer, topic, source, known) if callable(known) else known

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
