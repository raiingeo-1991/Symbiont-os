"""Permission gate for body capabilities (extracted from symbiont_core.py)."""


from __future__ import annotations

from core.provenance import guard

import threading


class PermissionGate:
    DEFAULTS = {
        "screen_read": False,
        "microphone": False,
        "camera": False,
        "sensor_read": False,
        "body_manage": False,
        "location_read": False,
        "device_speak": False,
        "device_notify": False,
        "device_vibrate": False,
        "network_send": False,
        "network_receive": False,
        "payment_execute": False,
        "file_write": False,
        "external_ai": False,
        "task_execution": False,
        "ambient_listen": False,
    }

    def __init__(self):
        self.lock = threading.RLock()
        self.values = dict(self.DEFAULTS)
        self._listeners = []
        # A listener failure never changes a permission, but it must not
        # vanish either: it is counted and kept for status and the journal.
        self.listener_error_count = 0
        self.last_listener_error = None

    def add_listener(self, listener):
        with self.lock:
            self._listeners.append(listener)

    def _notify(self, cap, value):
        for listener in tuple(self._listeners):
            try:
                listener(cap, value)
            except Exception as exc:
                # External observers must never break Core permissions, and the
                # permission itself is already set. Record the failure instead
                # of hiding it; every other listener still runs.
                with self.lock:
                    self.listener_error_count += 1
                    self.last_listener_error = {
                        "capability": str(cap),
                        "value": bool(value),
                        "listener": getattr(listener, "__qualname__", repr(listener)),
                        "error": f"{type(exc).__name__}: {exc}",
                    }

    def allow(self, cap):
        # Origin decides (provenance): a client, peer, model or sensor can
        # never change a permission, however the request is worded.
        guard("permission.allow")
        with self.lock:
            if cap not in self.values:
                raise KeyError(cap)
            self.values[cap] = True
        self._notify(cap, True)

    def deny(self, cap):
        guard("permission.deny")
        with self.lock:
            if cap not in self.values:
                raise KeyError(cap)
            self.values[cap] = False
        self._notify(cap, False)

    def check(self, cap):
        with self.lock: return bool(self.values.get(cap, False))

    def authorize_body_operation(self, operation, body_id=None):
        """Authorize Body registry mutations through the Core capability gate."""
        return self.check("body_manage")

    def snapshot(self):
        with self.lock: return dict(self.values)
