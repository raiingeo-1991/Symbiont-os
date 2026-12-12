"""Read-only PGI observer.

This first integration stage deliberately does not mutate Symbiont state,
write evidence, execute candidate code, or authorize protective actions.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import threading
from typing import Any


COMPONENTS = {
    "event_journal": {"id": "PGI-C01", "source": "EventJournal.verify"},
    "memory_vault": {"id": "PGI-C02", "source": "MemoryVault.count"},
    "memory_integrity": {"id": "PGI-C03", "source": "MemoryIntegrity.verify"},
    "immune_memory": {"id": "PGI-C04", "source": "ImmuneMemory.verify"},
    "sis_integrity": {"id": "PGI-C05", "source": "SISIntegrity.status"},
    "permission_gate": {"id": "PGI-C06", "source": "PermissionGate.snapshot"},
    "immunity_worker": {"id": "PGI-C07", "source": "ImmunityWorker.status"},
}


def _safe_call(obj: Any, method: str, *args, **kwargs):
    if obj is None:
        return {"availability": "UNAVAILABLE", "reason": "component_missing"}
    fn = getattr(obj, method, None)
    if not callable(fn):
        return {"availability": "UNAVAILABLE", "reason": f"{method}_missing"}
    try:
        return {"availability": "AVAILABLE", "value": fn(*args, **kwargs)}
    except Exception as exc:  # observation failure is data, not a crash
        return {
            "availability": "ERROR",
            "error_type": type(exc).__name__,
            "error": str(exc)[:300],
        }


class PGIObserver:
    """Collect comparable read-only observations and analyze numeric gradients."""

    VERSION = "PGI-OBSERVER/0.1"

    def __init__(self, core=None, history_size: int = 128):
        self.core = core
        self._lock = threading.RLock()
        self._history = deque(maxlen=max(2, int(history_size)))
        self._events = deque(maxlen=256)
        self._attached = False
        self._last_observation = None
        self._last_error = None
        if core is not None:
            self.attach(core)

    def attach(self, core):
        with self._lock:
            if self._attached:
                return False
            self.core = core
            journal = getattr(core, "journal", None)
            add_listener = getattr(journal, "add_listener", None)
            if callable(add_listener):
                add_listener(self._on_event, replay_existing=False)
                self._attached = True
            return self._attached

    def detach(self):
        with self._lock:
            if not self._attached:
                return False
            journal = getattr(self.core, "journal", None)
            remove = getattr(journal, "remove_listener", None)
            removed = bool(remove(self._on_event)) if callable(remove) else False
            self._attached = False
            return removed

    def _on_event(self, event):
        # Keep only minimal provenance; do not retain arbitrary event payloads.
        if not isinstance(event, dict):
            return
        item = {
            "event_id": event.get("event_id"),
            "type": event.get("type"),
            "time": event.get("time"),
            "hash": event.get("hash"),
        }
        with self._lock:
            self._events.append(item)

    def observe(self):
        core = self.core
        if core is None:
            raise RuntimeError("PGIObserver is not attached to a Symbiont instance")

        journal = getattr(core, "journal", None)
        journal_result = _safe_call(journal, "verify")
        metrics = {}
        if journal_result["availability"] == "AVAILABLE":
            valid, count = journal_result["value"]
            metrics.update({"event_journal.valid": bool(valid), "event_journal.count": int(count)})

        vault_count = _safe_call(getattr(core, "memory", None), "count")
        if vault_count["availability"] == "AVAILABLE":
            metrics["memory_vault.count"] = int(vault_count["value"])

        memory_integrity = _safe_call(getattr(core, "memory_integrity", None), "verify")
        if memory_integrity["availability"] == "AVAILABLE":
            value = memory_integrity["value"]
            if isinstance(value, dict):
                metrics["memory_integrity.valid"] = bool(value.get("valid"))
                for key in ("added", "removed", "changed", "pending"):
                    if isinstance(value.get(key), list):
                        metrics[f"memory_integrity.{key}_count"] = len(value[key])

        immune_memory = getattr(core, "immune_memory", None)
        immune_result = _safe_call(immune_memory, "verify")
        if immune_result["availability"] == "AVAILABLE":
            valid, count = immune_result["value"]
            metrics["immune_memory.valid"] = bool(valid)
            metrics["immune_memory.count"] = int(count)

        sis_result = _safe_call(getattr(core, "sis_integrity", None), "status")
        if sis_result["availability"] == "AVAILABLE":
            value = sis_result["value"]
            if isinstance(value, dict):
                metrics["sis_integrity.valid"] = bool(value.get("valid"))
                metrics["sis_integrity.anchored_records"] = int(value.get("anchored_records", 0))
                metrics["sis_integrity.witness_enabled"] = bool(value.get("witness_enabled"))

        permissions = _safe_call(getattr(core, "permissions", None), "snapshot")
        worker = _safe_call(getattr(core, "immunity_worker", None), "status")

        now = datetime.now(timezone.utc).isoformat()
        snapshot = {
            "schema": "PGI-OBSERVATION/1",
            "pgi_version": self.VERSION,
            "observed_at": now,
            "source": {
                "core_version": getattr(core, "version", None),
                "journal_event_tail": list(self._events)[-10:],
            },
            "components": {
                "event_journal": journal_result,
                "memory_vault": vault_count,
                "memory_integrity": memory_integrity,
                "immune_memory": immune_result,
                "sis_integrity": sis_result,
                "permission_gate": permissions,
                "immunity_worker": worker,
            },
            "metrics": metrics,
            "mode": "READ_ONLY",
        }
        with self._lock:
            self._history.append(snapshot)
            self._last_observation = snapshot
            self._last_error = None
        return snapshot

    def gradients(self):
        """Compare only numeric metrics present in both adjacent observations."""
        with self._lock:
            if len(self._history) < 2:
                return {"status": "UNKNOWN", "reason": "insufficient_observations", "gradients": []}
            previous, current = self._history[-2], self._history[-1]
        old, new = previous["metrics"], current["metrics"]
        result = []
        for key in sorted(set(old) & set(new)):
            a, b = old[key], new[key]
            if isinstance(a, bool) or isinstance(b, bool):
                continue
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                result.append({"metric": key, "previous": a, "current": b, "delta": b - a,
                               "interpretation": "CHANGE_REQUIRES_CONTEXT" if b != a else "UNCHANGED"})
        return {"status": "AVAILABLE", "from": previous["observed_at"],
                "to": current["observed_at"], "gradients": result}

    def status(self):
        with self._lock:
            return {"enabled": True, "version": self.VERSION, "mode": "READ_ONLY",
                    "attached": self._attached, "observations": len(self._history),
                    "captured_events": len(self._events),
                    "last_observed_at": (self._last_observation or {}).get("observed_at"),
                    "last_error": self._last_error}
