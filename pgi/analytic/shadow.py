"""Manual, read-only Shadow Mode session for PGI integration v1.1.

No scheduler, background thread, automatic file writes, or Symbiont mutation.
Each sample is explicitly requested by the caller. Export is opt-in and writes
only to a caller-supplied PGI report path.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


class PGIShadowSession:
    VERSION = "PGI-SHADOW/1.1"

    def __init__(self, adapter: Any):
        if adapter is None:
            raise ValueError("adapter is required")
        if not callable(getattr(adapter, "observe_and_analyze", None)):
            raise TypeError("adapter must provide observe_and_analyze()")
        if not callable(getattr(adapter, "inventory", None)):
            raise TypeError("adapter must provide inventory()")
        self.adapter = adapter
        self._samples: list[dict] = []
        self._closed = False

    def sample(self, horizon_seconds: float | None = None) -> dict:
        """Take one explicitly requested sample; never schedules another."""
        if self._closed:
            raise RuntimeError("shadow session is closed")
        result = self.adapter.observe_and_analyze(horizon_seconds=horizon_seconds)
        observation = result.get("observation") or {}
        components = observation.get("components") or {}
        availability = {
            name: (item.get("availability", "UNKNOWN") if isinstance(item, dict) else "UNKNOWN")
            for name, item in components.items()
        }
        unavailable = sorted(name for name, state in availability.items() if state != "AVAILABLE")
        analyses = result.get("analyses") or {}
        analysis_statuses = {
            key: value.get("status", "UNKNOWN") if isinstance(value, dict) else "UNKNOWN"
            for key, value in analyses.items()
        }
        record = {
            "schema": "PGI-SHADOW-SAMPLE/1",
            "session_version": self.VERSION,
            "sample_index": len(self._samples) + 1,
            "sampled_at": datetime.now(timezone.utc).isoformat(),
            "mode": "SHADOW_READ_ONLY",
            "observation_schema": observation.get("schema", "UNKNOWN"),
            "component_availability": availability,
            "unavailable_or_error_components": unavailable,
            "analysis_statuses": analysis_statuses,
            "registered_boundary_count": result.get("registered_boundary_count", 0),
            "action": "NONE",
            "execution_permitted": False,
            "source_result": result,
        }
        self._samples.append(record)
        return record

    def report(self) -> dict:
        """Summarize collected samples without interpreting UNKNOWN as PASS."""
        total = len(self._samples)
        component_names = sorted({
            name for sample in self._samples
            for name in sample["component_availability"]
        })
        component_summary = {}
        for name in component_names:
            states = [s["component_availability"].get(name, "UNKNOWN") for s in self._samples]
            component_summary[name] = {
                "available_samples": sum(state == "AVAILABLE" for state in states),
                "error_samples": sum(state == "ERROR" for state in states),
                "unavailable_samples": sum(state == "UNAVAILABLE" for state in states),
                "unknown_samples": sum(state == "UNKNOWN" for state in states),
            }
        return {
            "schema": "PGI-SHADOW-REPORT/1",
            "version": self.VERSION,
            "mode": "SHADOW_READ_ONLY",
            "sample_count": total,
            "components": component_summary,
            "analysis_status_counts": self._analysis_counts(),
            "limitations": [
                "Samples are manually triggered; no background schedule is active.",
                "This report does not establish runtime causality or component safety.",
                "UNKNOWN and unavailable observations are not PASS.",
                "No Symbiont state, source code, permissions, or trust roots are changed.",
            ],
            "action": "NONE",
            "execution_permitted": False,
        }

    def export_json(self, path: str | Path) -> Path:
        """Explicitly export PGI-owned report data to a caller-selected path."""
        if self._closed:
            raise RuntimeError("shadow session is closed")
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"report": self.report(), "samples": self._samples}
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
        return target

    def close(self, close_adapter: bool = False) -> bool:
        """Close this session; adapter closure is opt-in and remains separate."""
        if self._closed:
            return True
        self._closed = True
        if close_adapter:
            close = getattr(self.adapter, "close", None)
            if callable(close):
                return bool(close())
        return True

    def _analysis_counts(self) -> dict:
        counts: dict[str, int] = {}
        for sample in self._samples:
            for status in sample["analysis_statuses"].values():
                counts[status] = counts.get(status, 0) + 1
        return counts
