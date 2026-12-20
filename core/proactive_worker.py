"""ProactiveWorker (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import threading

from core.utils import now_iso


class ProactiveWorker:
    """Opt-in periodic reflection loop; never performs outbound actions."""

    def __init__(self, mind, journal, interval_seconds=1800.0):
        self.mind = mind
        self.journal = journal
        self.interval_seconds = max(0.01, float(interval_seconds))
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread = None
        self._last_run = None
        self._last_error = None
        self._notice = None

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="SymbiontProactiveWorker",
                daemon=True,
            )
            self._thread.start()
            self.journal.append(
                "cognition.proactive_worker.started",
                {"interval_seconds": self.interval_seconds},
            )
            return True

    def _run(self):
        while not self._stop_event.wait(self.interval_seconds):
            if not self.mind.proactive:
                continue
            try:
                self.journal.append("cognition.proactive_cycle.started", {})
                result = self.mind.think_proactive()
                if result:
                    with self._lock:
                        self._notice = str(result)
                self._last_run = now_iso()
                self._last_error = None
                self.journal.append(
                    "cognition.proactive_cycle.completed",
                    {"produced_message": bool(result)},
                )
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                try:
                    self.journal.append(
                        "cognition.proactive_cycle.failed",
                        {"error_type": type(exc).__name__},
                    )
                except Exception:
                    pass

    def stop(self, timeout=5.0):
        with self._lock:
            thread = self._thread
            if thread is None:
                return True
            self._stop_event.set()
        if thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        stopped = not thread.is_alive()
        if stopped:
            with self._lock:
                if self._thread is thread:
                    self._thread = None
            try:
                self.journal.append("cognition.proactive_worker.stopped", {})
            except Exception:
                pass
        return stopped

    def take_notice(self):
        """CD-09: что Сим сказал сам, пока владельца не было, — один раз."""
        with self._lock:
            notice, self._notice = self._notice, None
        return f"[проактивно] {notice}" if notice else None

    def status(self):
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
        return {
            "running": running,
            "interval_seconds": self.interval_seconds,
            "last_run": self._last_run,
            "last_error": self._last_error,
        }
