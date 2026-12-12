"""Read-only adapter for the inspected Symbiont Core interfaces."""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
from typing import Any


class SymbiontAdapterError(RuntimeError):
    pass


class SymbiontReadOnlyAdapter:
    """Collect a bounded, non-mutating health snapshot from a live Symbiont object.

    This adapter never starts/stops workers, appends journal events, records evidence,
    changes permissions, or edits source/data. It calls only documented read methods.
    """
    def __init__(self, symbiont: Any, *, source_version: str = "UNSPECIFIED"):
        self._sym = symbiont
        self.source_version = str(source_version)

    @staticmethod
    def _component_state(obj: Any) -> str:
        return "AVAILABLE" if obj is not None else "UNAVAILABLE"

    def snapshot(self) -> dict[str, Any]:
        sym = self._sym
        result: dict[str, Any] = {
            "schema": "pgi.symbiont_snapshot.v1",
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "source_version": self.source_version,
            "mode": "READ_ONLY_SHADOW",
            "components": {},
            "observations": {},
            "warnings": [],
        }

        journal = getattr(sym, "journal", None)
        result["components"]["event_journal"] = self._component_state(journal)
        if journal is not None:
            try:
                valid, count = journal.verify()
                events = journal.all_events() if valid else []
                types = Counter(str(e.get("type", "UNKNOWN")) for e in events)
                result["observations"]["event_journal"] = {
                    "integrity": "PASS" if valid else "DEVIATION",
                    "verified_count": int(count),
                    "event_type_counts": dict(sorted(types.items())),
                    "last_event_at": events[-1].get("timestamp") if events else None,
                }
                if not valid:
                    result["warnings"].append("EventJournal verification failed; history was not read.")
            except Exception as exc:
                result["observations"]["event_journal"] = {
                    "integrity": "UNKNOWN", "error_type": type(exc).__name__
                }
                result["warnings"].append("EventJournal could not be inspected safely.")

        memory = getattr(sym, "memory", None)
        result["components"]["memory_vault"] = self._component_state(memory)
        if memory is not None:
            try:
                result["observations"]["memory_vault"] = {"record_count": int(memory.count())}
            except Exception as exc:
                result["observations"]["memory_vault"] = {"status": "UNKNOWN", "error_type": type(exc).__name__}

        immune = getattr(sym, "immune_memory", None)
        result["components"]["immune_memory"] = self._component_state(immune)
        if immune is not None:
            try:
                valid, count = immune.verify()
                result["observations"]["immune_memory"] = {
                    "integrity": "PASS" if valid else "DEVIATION",
                    "verified_count": int(count),
                }
            except Exception as exc:
                result["observations"]["immune_memory"] = {"integrity": "UNKNOWN", "error_type": type(exc).__name__}

        sis = getattr(sym, "sis_integrity", None)
        result["components"]["sis_integrity"] = self._component_state(sis)
        if sis is not None:
            try:
                status = dict(sis.status())
                result["observations"]["sis_integrity"] = {
                    "integrity": "PASS" if status.get("valid") is True else ("DEVIATION" if status.get("valid") is False else "UNKNOWN"),
                    "anchored_records": status.get("anchored_records"),
                    "witness_enabled": status.get("witness_enabled"),
                    "witness_state": status.get("witness_state"),
                }
                if immune is not None:
                    cross = dict(sis.cross_check(immune))
                    result["observations"]["sis_cross_check"] = {
                        "integrity": "PASS" if cross.get("valid") is True else "DEVIATION",
                        "anchors_checked": cross.get("anchors_checked"),
                        "evidence_checked": cross.get("evidence_checked"),
                        "mismatched_count": len(cross.get("mismatched", [])),
                        "anchors_without_evidence_count": len(cross.get("anchors_without_evidence", [])),
                        "unanchored_evidence_count": len(cross.get("unanchored_evidence", [])),
                    }
                else:
                    result["observations"]["sis_cross_check"] = {"integrity": "UNKNOWN", "reason": "ImmuneMemory unavailable"}
            except Exception as exc:
                result["observations"]["sis_integrity"] = {"integrity": "UNKNOWN", "error_type": type(exc).__name__}

        worker = getattr(sym, "immunity_worker", None)
        result["components"]["immunity_worker"] = self._component_state(worker)
        if worker is not None:
            try:
                status = dict(worker.status())
                result["observations"]["immunity_worker"] = {
                    "running": status.get("running"),
                    "runs": status.get("runs"),
                    "last_run": status.get("last_run"),
                    "last_error_present": bool(status.get("last_error")),
                    "unread_alerts": status.get("unread_alerts"),
                }
            except Exception as exc:
                result["observations"]["immunity_worker"] = {"status": "UNKNOWN", "error_type": type(exc).__name__}

        # Preserve unavailable data as UNKNOWN; never infer that absent means healthy.
        for name, state in result["components"].items():
            if state == "UNAVAILABLE":
                result["warnings"].append(f"{name} unavailable; corresponding checks are UNKNOWN.")
        return result
