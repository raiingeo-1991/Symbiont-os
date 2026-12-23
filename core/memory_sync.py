"""SyncContext, MemorySyncEngine (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List

from core.utils import unix_time
from core.provenance import IMPORT, acting_as


@dataclass(frozen=True)
class SyncContext:
    """Narrow operations required to synchronize canonical memories."""
    get_symbiont_id: Callable[[], str]
    get_device_id: Callable[[], str]
    is_primary: Callable[[], bool]
    export_memories: Callable[[], List[Dict[str, Any]]]
    import_memory: Callable[[Dict[str, Any]], Dict[str, Any]]
    append_event: Callable[[str, Dict[str, Any]], Any]


class MemorySyncEngine:
    """Transfer canonical memories between Bodies of the same Symbiont.

    MemoryVault owns persistence and record identity. This class validates the
    snapshot envelope and reports per-record import outcomes; it does not
    resolve conflicting content by overwriting local records.
    """

    PROTOCOL = "SYMBIONT-SYNC-V11"

    def __init__(self, context: SyncContext):
        self.context = context
        self.lock = threading.RLock()

    def export_snapshot(self):
        # Export the complete canonical set. A fixed limit silently omitted
        # older memories and made a successful snapshot look complete.
        memories = self.context.export_memories()
        return {
            "protocol": self.PROTOCOL,
            "symbiont_id": self.context.get_symbiont_id(),
            "device_id": self.context.get_device_id(),
            "is_primary": self.context.is_primary(),
            "count": len(memories),
            "memories": memories,
            "timestamp": unix_time(),
        }

    def merge_remote(self, remote, local_is_primary):
        """Import a compatible snapshot without replacing local memories.

        ``local_is_primary`` remains in the signature for caller compatibility.
        Primary status is intentionally not used to overwrite conflicting data.
        Door: a snapshot from another device is IMPORT (provenance).
        """
        with acting_as(IMPORT):
            return self._merge_remote_import(remote, local_is_primary)

    def _merge_remote_import(self, remote, local_is_primary):
        with self.lock:
            if not isinstance(remote, dict):
                return {"ok": False, "error": "invalid snapshot: expected object"}
            if remote.get("protocol") != self.PROTOCOL:
                return {"ok": False, "error": "unsupported sync protocol"}

            remote_symbiont_id = remote.get("symbiont_id")
            if not isinstance(remote_symbiont_id, str) or not remote_symbiont_id.strip():
                return {"ok": False, "error": "missing or invalid symbiont_id"}
            if remote_symbiont_id != self.context.get_symbiont_id():
                return {"ok": False, "error": "symbiont_id mismatch"}

            device_id = remote.get("device_id")
            if not isinstance(device_id, str) or not device_id.strip():
                return {"ok": False, "error": "missing or invalid device_id"}

            remote_memories = remote.get("memories")
            if not isinstance(remote_memories, list):
                return {"ok": False, "error": "invalid memories: expected list"}
            declared_count = remote.get("count")
            if (isinstance(declared_count, bool) or not isinstance(declared_count, int)
                    or declared_count != len(remote_memories)):
                return {"ok": False, "error": "snapshot count mismatch"}

            added = 0
            skipped = 0
            conflicts = 0
            errors = []

            for index, record in enumerate(remote_memories):
                memory_id = record.get("memory_id") if isinstance(record, dict) else None
                try:
                    if not isinstance(record, dict):
                        raise TypeError("memory record must be an object")
                    result = self.context.import_memory(record)
                    status = result.get("status") if isinstance(result, dict) else None
                    if status == "inserted":
                        added += 1
                    elif status in ("already_exists", "forgotten"):     # забытое копия не возвращает
                        skipped += 1
                    elif status == "conflict":
                        conflicts += 1
                    else:
                        raise ValueError("unexpected import_record result")
                except Exception as exc:
                    errors.append({
                        "index": index,
                        "memory_id": memory_id,
                        "error": f"{type(exc).__name__}: {exc}",
                    })

            summary = {
                "added": added,
                "skipped": skipped,
                "conflicts": conflicts,
                "errors": len(errors),
                "from": device_id,
            }
            journal_error = None
            try:
                self.context.append_event("sync.merge", summary)
            except Exception as exc:
                journal_error = f"{type(exc).__name__}: {exc}"

            return {
                "ok": not errors and journal_error is None,
                "added": added,
                "skipped": skipped,
                "conflicts": conflicts,
                "errors": errors,
                "journal_error": journal_error,
                "policy": "no_overwrite_conflicts",
            }
