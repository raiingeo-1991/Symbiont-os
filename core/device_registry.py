"""Registry of devices that host the same Symbiont (extracted from symbiont_core.py)."""

from __future__ import annotations

import json
import threading
import uuid

from core.provenance import guard
from core.utils import atomic_write, now_iso, quarantine_file, unix_time


class DeviceRegistry:
    def __init__(self, path, symbiont_id, inactive_threshold=300.0):
        self.path = path; self.symbiont_id = symbiont_id
        self.inactive_threshold = inactive_threshold
        self.lock = threading.RLock(); self.data = self._load()

    def _default(self):
        did = uuid.uuid4().hex[:10]
        return {"this_device_id": did, "primary_device_id": did,
                "devices": {did: {"label": "primary-init", "first_seen": now_iso(), "last_seen": now_iso()}},
                "last_owner_activity": unix_time(), "auto_handover_enabled": True}

    def _load(self):
        self.quarantined = None
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(d, dict):
                    raise ValueError("device registry must be a JSON object")
                base = self._default(); base.update(d)
                if base["this_device_id"] not in base.get("devices", {}):
                    base.setdefault("devices", {})[base["this_device_id"]] = {
                        "label": "restored", "first_seen": now_iso(), "last_seen": now_iso()}
                return base
            except Exception:
                self.quarantined = str(quarantine_file(self.path))
        # Persist the new device id at once: an id that lives only in memory
        # changes on every start and PRIMARY becomes unreliable.
        data = self._default()
        try:
            atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        except OSError:
            pass
        return data

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def touch_owner(self):
        with self.lock: self.data["last_owner_activity"] = unix_time(); self.save()

    def idle_seconds(self):
        with self.lock: return unix_time() - float(self.data.get("last_owner_activity", unix_time()))

    def owner_inactive(self): return self.idle_seconds() >= self.inactive_threshold
    def this_device(self): return self.data["this_device_id"]
    def primary_device(self): return self.data.get("primary_device_id", self.data["this_device_id"])
    def is_primary(self): return self.this_device() == self.primary_device()

    def owner_handover(self, target):
        guard("device.handover")
        with self.lock:
            if target not in self.data.get("devices", {}):
                return False, f"Устройство {target} неизвестно"
            old = self.data["primary_device_id"]; self.data["primary_device_id"] = target
            self.data["last_owner_activity"] = unix_time(); self.save()
            return True, f"Primary: {old} → {target}"

    def register_device(self, did, label=""):
        with self.lock:
            devs = self.data.setdefault("devices", {})
            if did not in devs:
                devs[did] = {"label": label or did, "first_seen": now_iso(), "last_seen": now_iso()}
            else:
                devs[did]["last_seen"] = now_iso()
                if label: devs[did]["label"] = label
            self.save()

    def status(self):
        with self.lock:
            return {"this_device": self.this_device(), "primary_device": self.primary_device(),
                    "is_primary": self.is_primary(), "idle_sec": round(self.idle_seconds(), 1),
                    "inactive": self.owner_inactive(), "devices": list(self.data.get("devices", {}).keys())}
