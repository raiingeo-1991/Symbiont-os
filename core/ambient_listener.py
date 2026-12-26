"""AmbientListener: слушание вокруг. Ничего не запоминает без «да» владельца."""

from __future__ import annotations

import threading
from collections import deque

from core.constants import LISTEN_DEBOUNCE_SEC, LISTEN_MIN_LENGTH
from core.provenance import SENSOR, acting_as, guard

HEARD_LIMIT = 20        # старое вытесняется новым; после выключения забывается всё
MARKERS = ("хочу", "надо", "устал", "работа", "вода", "проблем", "помощь", "план")


class AmbientListener:
    def __init__(self, mind, memory, journal, allowed=None):
        self.allowed = allowed or (lambda: True)    # разрешение владельца; спрашивается каждый раз, а не только на входе
        self.mind = mind
        self.memory = memory
        self.journal = journal
        self.active = False
        self.lock = threading.Lock()
        self.queue = []
        self._heard = deque(maxlen=HEARD_LIMIT)
        self._number = 0
        self._stop_event = threading.Event()
        self._thread = None

    def start(self):
        guard("sensor.listen")              # микрофон включает только владелец (Закон, статья 9)
        if not self.allowed():
            return False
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
            self._heard.clear()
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
        if len(text) < LISTEN_MIN_LENGTH or not self.allowed():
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
        """Услышанное остаётся в оперативной памяти (Закон, статья 9).

        Голоса Сим пока не различает, поэтому считает чужим всё. На диск, в память и в
        журнал слова попадают только после «да» владельца: «listen запомнить <номер>».
        """
        if not self.allowed() or not any(marker in text.lower() for marker in MARKERS):
            return
        with self.lock:
            self._number += 1
            self._heard.append((self._number, text))
        # Число, а не слова: журнал нельзя стереть.
        self.journal.append("ambient.noticed", {"length": len(text)})

    def notice(self, sound):
        """Звук, а не слова: «стучат в дверь». Живёт там же, в оперативной памяти; одно и то же подряд — один раз."""
        with self.lock:
            if not self.active or not self.allowed() or self._heard and self._heard[-1][1] == sound:
                return False
            self._number += 1
            self._heard.append((self._number, sound))
        self.journal.append("ambient.sound", {})        # был звук, а какой — не пишем: журнал нельзя стереть
        return True

    def heard(self):
        """[(номер, фраза)] — важное на слух, ждёт решения владельца."""
        with self.lock:
            return list(self._heard)

    def forget(self, number=None):
        """Забыть одну фразу или все. Возвращает, сколько забыто."""
        with self.lock:
            kept = [] if number is None else [item for item in self._heard if item[0] != number]
            gone = len(self._heard) - len(kept)
            self._heard = deque(kept, maxlen=HEARD_LIMIT)
            return gone

    def take(self, number):
        """Забрать фразу, чтобы запомнить её по слову владельца; None — такой уже нет."""
        with self.lock:
            text = next((phrase for n, phrase in self._heard if n == number), None)
        if text is not None:
            self.forget(number)
        return text
