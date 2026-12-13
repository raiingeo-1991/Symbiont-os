"""Ночной разбор по расписанию (Закон, статья 18: мандат night_review).

Раз в сутки, после назначенного часа по местному времени устройства, Симбионт
сам делает разбор дня — только если мандат night_review утверждён и действует.
Разбор читает память, сохраняет отчёт и открытые задачи; ничего не удаляет,
не меняет и наружу не отправляет. Владелец видит отметку «разбор готов».
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone

DEFAULT_HOUR = 23


class NightReviewWorker:
    def __init__(self, mandates, night_worker, memory, journal=None, hour=DEFAULT_HOUR,
                 check_interval=600.0, clock=None):
        self.mandates = mandates
        self.night_worker = night_worker
        self.memory = memory
        self.journal = journal
        self.hour = int(hour)
        self.check_interval = max(0.01, float(check_interval))
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.unread = False
        self.last_error = None
        self._stop = threading.Event()
        self._thread = None

    def due(self):
        """(пора ли, почему нет). Только проверка."""
        now = self.clock()
        if now.hour < self.hour:
            return False, f"ещё нет {self.hour}:00"
        today = now.astimezone(timezone.utc).date().isoformat()
        try:
            if self.memory.night_report_for_date(today):
                return False, "разбор за сегодня уже есть"
        except Exception as exc:
            return False, f"память недоступна: {type(exc).__name__}"
        return self.mandates.authorize("night_review")

    def run_once(self):
        """Сделать разбор, если пора и мандат позволяет. True — разбор сделан."""
        ok, _why = self.due()
        if not ok:
            return False
        ok, _why = self.mandates.use("night_review", {})
        if not ok:
            return False
        try:
            self.night_worker.run()
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return False
        self.unread = True
        return True

    def take_notice(self):
        """Однократная отметка для владельца: разбор готов."""
        if self.unread:
            self.unread = False
            return "[ночь] Разбор дня готов — посмотреть: ночь"
        return None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop.clear()

        def loop():
            while True:
                try:
                    self.run_once()
                except Exception as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"
                if self._stop.wait(self.check_interval):
                    return

        self._thread = threading.Thread(target=loop, name="SymbiontNightReview", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        return True

    def running(self):
        return self._thread is not None and self._thread.is_alive()
