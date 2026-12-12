"""Sanitized read-only adapter for an already-created Symbiont instance.

This is the PGI adapter exercised in the user's Termux integration. It never
imports or constructs Symbiont and never persists snapshots automatically.
"""
from datetime import datetime, timezone

class SymbiontSnapshotAdapter:
    VERSION = "PGI-SYMBIONT-ADAPTER/0.1"

    def __init__(self, symbiont):
        if symbiont is None:
            raise ValueError("An existing Symbiont instance is required")
        self.symbiont = symbiont

    @staticmethod
    def _error(exc):
        return {"status": "ERROR", "error_type": type(exc).__name__}

    def _capture_memory(self):
        memory = getattr(self.symbiont, "immune_memory", None)
        if memory is None or not callable(getattr(memory, "verify", None)):
            return {"status": "UNKNOWN"}
        try:
            result = memory.verify()
            if not isinstance(result, tuple) or len(result) < 2:
                return {"status": "UNKNOWN"}
            valid, count = result[0], result[1]
            state = "MATCH" if valid is True else "DEVIATION" if valid is False else "UNKNOWN"
            return {"status": state, "valid": valid if isinstance(valid, bool) else None,
                    "records_checked": int(count)}
        except Exception as exc:
            return self._error(exc)

    def _capture_sis(self):
        sis = getattr(self.symbiont, "sis_integrity", None)
        if sis is None or not callable(getattr(sis, "status", None)):
            return {"status": "UNKNOWN"}
        try:
            result = sis.status()
            if not isinstance(result, dict): return {"status": "UNKNOWN"}
            witness = result.get("witness_state")
            valid = result.get("valid")
            state = "RECOVERY_REQUIRED" if witness == "RECOVERY_REQUIRED" else (
                "MATCH" if valid is True else "DEVIATION" if valid is False else "UNKNOWN")
            return {"status": state, "enabled": result.get("enabled"), "valid": valid,
                    "anchored_records": result.get("anchored_records"),
                    "witness_enabled": result.get("witness_enabled"), "witness_state": witness}
        except Exception as exc:
            return self._error(exc)

    def _capture_cross_check(self):
        sis = getattr(self.symbiont, "sis_integrity", None)
        memory = getattr(self.symbiont, "immune_memory", None)
        method = getattr(sis, "cross_check", None) if sis is not None else None
        if memory is None or not callable(method): return {"status": "UNKNOWN"}
        try:
            result = method(memory)
            if not isinstance(result, dict): return {"status": "UNKNOWN"}
            valid = result.get("valid")
            state = "MATCH" if valid is True else "DEVIATION" if valid is False else "UNKNOWN"
            return {"status": state, "valid": valid,
                    "anchors_checked": result.get("anchors_checked"),
                    "evidence_checked": result.get("evidence_checked"),
                    "mismatched_count": len(result.get("mismatched") or []),
                    "anchors_without_evidence_count": len(result.get("anchors_without_evidence") or []),
                    "unanchored_evidence_count": len(result.get("unanchored_evidence") or [])}
        except Exception as exc:
            return self._error(exc)

    def _capture_worker(self):
        worker = getattr(self.symbiont, "immunity_worker", None)
        method = getattr(worker, "status", None)
        if not callable(method): return {"status": "UNKNOWN"}
        try:
            result = method()
            if not isinstance(result, dict): return {"status": "UNKNOWN"}
            return {"status": "OBSERVED", "running": result.get("running"),
                    "interval_seconds": result.get("interval_seconds"), "runs": result.get("runs"),
                    "last_run": result.get("last_run"), "unread_alerts": result.get("unread_alerts")}
        except Exception as exc:
            return self._error(exc)

    def capture_snapshot(self):
        return {"schema": self.VERSION, "captured_at": datetime.now(timezone.utc).isoformat(),
                "source": "existing_symbiont_instance", "components": {
                    "immune_memory": self._capture_memory(), "sis_integrity": self._capture_sis(),
                    "cross_check": self._capture_cross_check(), "immunity_worker": self._capture_worker()}}
