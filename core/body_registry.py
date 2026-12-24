"""Registry of bodies attached to a Symbiont (extracted from symbiont_core.py)."""

from __future__ import annotations

import json
import os
import threading

from core.utils import atomic_write, clamp, now_iso


# Hook returning the hardware body of this device (e.g. the Termux/Android bridge) or None.
# symbiont_core.py installs a getter that reads its own BODY global at call time, so replacing
# symbiont_core.BODY (for example in tests) keeps working exactly as before the extraction.
_hardware_body_getter = lambda: None


def set_hardware_body_getter(getter):
    global _hardware_body_getter
    _hardware_body_getter = getter


def get_hardware_body():
    return _hardware_body_getter()

def this_device():
    """Чем стать новому Симу: телефоном — только в Termux, иначе компьютером."""
    return "phone" if "com.termux" in os.environ.get("PREFIX", "") else "computer"


class Bodies:
    def __init__(self, path, default_body="phone"):
        self.path = path
        self.lock = threading.RLock()
        self.data = self._load(default_body)
        self._permission_check = None
        self._lifecycle_authorizer = None
        self._continuity_register = None
        self._continuity_activate = None
        self._continuity_detach = None
        self._continuity_revoke = None

    def set_continuity_bridge(
        self,
        register_callback=None,
        activate_callback=None,
        detach_callback=None,
        revoke_callback=None,
    ):
        """Attach optional SCA-1 lifecycle callbacks; Core remains authoritative."""
        self._continuity_register = register_callback
        self._continuity_activate = activate_callback
        self._continuity_detach = detach_callback
        self._continuity_revoke = revoke_callback

    def set_permission_checker(self, checker):
        """Attach the Core permission check after PermissionGate initialization."""
        self._permission_check = checker

    def set_lifecycle_authorizer(self, authorizer):
        """Attach the single Core PermissionGate for lifecycle mutations."""
        self._lifecycle_authorizer = authorizer

    def _authorize_lifecycle(self, operation, body_id):
        authorizer = self._lifecycle_authorizer
        if authorizer is not None and not authorizer(operation, str(body_id)):
            raise PermissionError(
                f"body lifecycle operation '{operation}' is not permitted"
            )

    def _load(self, default_body):
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                base = {"active": default_body, "bodies": {}, "battery": 100.0}
                base.update(d); return base
            except Exception: pass
        return {"active": default_body,
                "bodies": {default_body: {"registered": now_iso(), "status": "ACTIVE"}},
                "battery": 100.0}

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def register(self, body_id, body_type="device"):
        self._authorize_lifecycle("register", body_id)
        with self.lock:
            if body_id not in self.data["bodies"]:
                # Persist the SCA-1 identity first. A failed continuity commit
                # must not be reported as a successful Core registration.
                if self._continuity_register is not None:
                    self._continuity_register(str(body_id), str(body_type))
                self.data["bodies"][body_id] = {"type": body_type, "registered": now_iso(), "status": "MONITORED"}
                self.save()
            return dict(self.data["bodies"][body_id])

    def set_active(self, body_id):
        self._authorize_lifecycle("activate", body_id)
        with self.lock:
            if body_id not in self.data["bodies"]: return False
            if self.data["bodies"][body_id].get("status") == "REVOKED":
                return False
            if self._continuity_activate is not None:
                # SCA-1 records the handoff before Core publishes the new
                # active Body. Permission checks remain exclusively in Core.
                self._continuity_activate(str(body_id))
            for current_id, record in self.data["bodies"].items():
                if current_id != body_id and record.get("status") == "ACTIVE":
                    record["status"] = "MONITORED"
            self.data["bodies"][body_id]["status"] = "ACTIVE"
            self.data["active"] = body_id
            self.save(); return True

    def detach(self, body_id):
        """Detach a registered Body; detaching the active Body clears selection."""
        body_id = str(body_id)
        self._authorize_lifecycle("detach", body_id)
        with self.lock:
            record = self.data["bodies"].get(body_id)
            if record is None:
                return False
            if record.get("status") == "REVOKED":
                return False
            if self._continuity_detach is not None:
                self._continuity_detach(body_id)
            record["status"] = "DETACHED"
            if self.data.get("active") == body_id:
                self.data["active"] = None
            self.save()
            return True

    def revoke(self, body_id):
        """Permanently revoke a non-active Body in Core and SCA-1."""
        body_id = str(body_id)
        self._authorize_lifecycle("revoke", body_id)
        with self.lock:
            record = self.data["bodies"].get(body_id)
            if record is None:
                return False
            if record.get("status") == "REVOKED":
                return True
            if self.data.get("active") == body_id:
                raise ValueError("active body must be detached or handed off before revocation")
            if self._continuity_revoke is not None:
                self._continuity_revoke(body_id)
            record["status"] = "REVOKED"
            self.save()
            return True

    def active(self): return self.data.get("active", "phone")
    def list(self): return dict(self.data.get("bodies", {}))

    def battery(self):
        # Core-owned Bodies must not query the physical device without consent.
        checker = self._permission_check
        if checker is not None:
            try:
                if not checker("sensor_read"):
                    return None
            except Exception:
                return None

        hardware_body = get_hardware_body()
        if hardware_body is not None:
            try:
                return float(hardware_body.battery())
            except Exception:
                pass

        with self.lock:
            return float(self.data.get("battery", 100.0))

    def set_battery(self, level):
        with self.lock:
            self.data["battery"] = clamp(float(level) / 100.0) * 100.0
            self.save(); return self.data["battery"]
