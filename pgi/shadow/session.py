"""Explicit, in-process, read-only Shadow Mode for Symbiont."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
import hashlib
import json


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _pick(mapping: Any, *keys: str) -> dict:
    if not isinstance(mapping, dict):
        return {}
    return {key: mapping.get(key) for key in keys if key in mapping}


@dataclass(frozen=True)
class ShadowObservation:
    observation_id: str
    captured_at: str
    source_version: str
    data: dict
    content_hash: str


class PGIShadowSession:
    """Capture selected Symbiont status fields; never starts/stops workers or writes to Symbiont."""
    MODE = "READ_ONLY_SHADOW"

    def __init__(self, symbiont: Any, source_version: str = "unknown"):
        if symbiont is None or not callable(getattr(symbiont, "status", None)):
            raise TypeError("symbiont must expose a callable status() method")
        self._symbiont = symbiont
        self.source_version = str(source_version)
        self._observations: list[ShadowObservation] = []

    def capture(self) -> ShadowObservation:
        """Call the project's documented status surface and retain only PGI-relevant fields."""
        status = self._symbiont.status()
        if not isinstance(status, dict):
            raise TypeError("Symbiont.status() must return a dict")

        sss = status.get("sss") if isinstance(status.get("sss"), dict) else {}
        journal = sss.get("journal") if isinstance(sss.get("journal"), dict) else status.get("journal", {})
        worker = status.get("immunity_worker", {})
        data = {
            "mode": self.MODE,
            "core_version": status.get("core"),
            "journal": _pick(journal, "valid", "events", "observer_error_count"),
            "immune_memory": _pick(sss.get("immune_memory", status.get("immune_memory", {})), "enabled", "verified", "evidence_count", "error"),
            "sis_integrity": _pick(sss.get("sis_integrity", status.get("sis_integrity", {})), "enabled", "valid", "anchored_records", "witness_enabled", "witness_valid", "witness_state", "error"),
            "anchor_cross_check": _pick(sss.get("anchor_cross_check", {}), "valid", "checked", "mismatches", "error"),
            "evidence_count_mismatch": sss.get("evidence_count_mismatch"),
            "immunity_worker": _pick(worker, "running", "runs", "last_run", "last_error", "unread_alerts"),
        }
        captured = datetime.now(timezone.utc).isoformat()
        observation_id = _digest({"captured_at": captured, "source_version": self.source_version, "data": data})[:24]
        obs = ShadowObservation(observation_id, captured, self.source_version, data, _digest(data))
        self._observations.append(obs)
        return obs

    def report(self) -> dict:
        """Return an in-memory report; this method does not persist or export it."""
        items = [
            {"observation_id": o.observation_id, "captured_at": o.captured_at,
             "source_version": o.source_version, "data": o.data, "content_hash": o.content_hash}
            for o in self._observations
        ]
        return {
            "mode": self.MODE,
            "source_version": self.source_version,
            "observation_count": len(items),
            "observations": items,
            "report_hash": _digest(items),
            "persistence": "NONE",
            "autonomous_actions": False,
        }

    def clear(self) -> None:
        """Clear only this session's in-memory observations."""
        self._observations.clear()
