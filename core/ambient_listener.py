"""AmbientListener (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import threading

from core.constants import LISTEN_DEBOUNCE_SEC, LISTEN_MIN_LENGTH
from core.provenance import SENSOR, acting_as


class AmbientListener:
    def __init__(self, mind, memory, journal):
        self.mind = mind
        self.memory = memory
        self.journal = journal
        self.active = False
        self.lock = threading.Lock()
        self.queue = []
        self._stop_event = threading.Event()
        self._thread = None

    def start(self):
        with self.lock:
            if self._thread is not None and self._thread.is_alive():
                return False

            self._stop_event.clear()
            self.active = True
            self._thread = threading.Thread(
                target=self._worker,
                name="Symbiont-AmbientListener",
                daemon=True,
            )
            self._thread.start()

        self.journal.append("ambient.started", {})
        return True

    def stop(self):
        with self.lock:
            was_active = self.active
            self.active = False
            self.queue.clear()
            self._stop_event.set()
            worker = self._thread

        if was_active:
            self.journal.append("ambient.stopped", {})

        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=max(1.0, LISTEN_DEBOUNCE_SEC + 0.5))

        return worker is None or not worker.is_alive()

    def is_active(self):
        with self.lock:
            return self.active

    def feed(self, text):
        text = text.strip()
        if len(text) < LISTEN_MIN_LENGTH:
            return False

        with self.lock:
            if not self.active or self._stop_event.is_set():
                return False
            self.queue.append(text)

        return True

    def _worker(self):
        while not self._stop_event.wait(LISTEN_DEBOUNCE_SEC):
            with self.lock:
                if not self.active or not self.queue:
                    continue
                text = self.queue.pop(0)

            # Door: what the microphone hears is a sensor reading, never an
            # order, even if it sounds like the owner (provenance).
            with acting_as(SENSOR):
                self._process(text)

    def _process(self, text):
        self.memory.log_ambient(text)
        markers = [
            "хочу", "надо", "устал", "работа",
            "вода", "проблем", "помощь", "план",
        ]
        if any(marker in text.lower() for marker in markers):
            mem_id = self.memory.remember(
                text,
                kind="ambient",
                importance=4,
                source="mic",
            )
            self.mind.build_links(mem_id, text)
            self.journal.append(
                "ambient.captured",
                {"text": text[:200]},
            )
