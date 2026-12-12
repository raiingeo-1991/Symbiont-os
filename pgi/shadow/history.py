"""In-memory shadow observation history with explicit uncertainty semantics."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Iterable


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Observation:
    observation_id: str
    captured_at: str
    source_version: str
    payload: dict[str, Any]
    payload_hash: str
    previous_hash: str
    record_hash: str


@dataclass(frozen=True)
class Change:
    path: str
    before: Any
    after: Any
    classification: str


class ShadowHistory:
    """Append-only in-memory snapshots; no file writes and no Symbiont mutation.

    The history is intentionally volatile. A missing field is UNKNOWN, not False.
    """

    GENESIS = "0" * 64

    def __init__(self, source_version: str = "unknown"):
        self.source_version = str(source_version)
        self._records: list[Observation] = []

    def append(self, snapshot: dict[str, Any], *, captured_at: str | None = None) -> Observation:
        if not isinstance(snapshot, dict):
            raise TypeError("snapshot must be a dict")
        captured_at = captured_at or datetime.now(timezone.utc).isoformat()
        payload = json.loads(_canonical(snapshot))
        payload_hash = _digest(payload)
        previous_hash = self._records[-1].record_hash if self._records else self.GENESIS
        observation_id = _digest({
            "captured_at": captured_at,
            "payload_hash": payload_hash,
            "sequence": len(self._records) + 1,
        })[:24]
        body = {
            "observation_id": observation_id,
            "captured_at": captured_at,
            "source_version": self.source_version,
            "payload": payload,
            "payload_hash": payload_hash,
            "previous_hash": previous_hash,
        }
        record_hash = _digest(body)
        record = Observation(**body, record_hash=record_hash)
        self._records.append(record)
        return record

    def records(self) -> tuple[Observation, ...]:
        return tuple(self._records)

    def verify(self) -> dict[str, Any]:
        previous = self.GENESIS
        for index, record in enumerate(self._records, 1):
            payload_hash = _digest(record.payload)
            body = {
                "observation_id": record.observation_id,
                "captured_at": record.captured_at,
                "source_version": record.source_version,
                "payload": record.payload,
                "payload_hash": record.payload_hash,
                "previous_hash": record.previous_hash,
            }
            if record.payload_hash != payload_hash:
                return {"valid": False, "failed_index": index, "reason": "PAYLOAD_HASH_MISMATCH"}
            if record.previous_hash != previous:
                return {"valid": False, "failed_index": index, "reason": "CHAIN_LINK_MISMATCH"}
            if record.record_hash != _digest(body):
                return {"valid": False, "failed_index": index, "reason": "RECORD_HASH_MISMATCH"}
            previous = record.record_hash
        return {"valid": True, "count": len(self._records), "head": previous}

    def compare_latest(self) -> dict[str, Any]:
        if len(self._records) < 2:
            return {"status": "INSUFFICIENT_HISTORY", "changes": [], "compared": False}
        before = self._records[-2].payload
        after = self._records[-1].payload
        changes = list(_diff(before, after))
        return {
            "status": "CHANGES_DETECTED" if changes else "NO_CHANGES_OBSERVED",
            "compared": True,
            "from_observation": self._records[-2].observation_id,
            "to_observation": self._records[-1].observation_id,
            "changes": [asdict(change) for change in changes],
        }


def _diff(before: Any, after: Any, prefix: str = "") -> Iterable[Change]:
    """Recursive diff; missing keys are UNKNOWN, never auto-classified as failure."""
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in before:
                yield Change(path, None, after[key], "APPEARED")
            elif key not in after:
                yield Change(path, before[key], None, "MISSING_OR_UNAVAILABLE")
            else:
                yield from _diff(before[key], after[key], path)
        return
    if isinstance(before, list) and isinstance(after, list):
        if before != after:
            yield Change(prefix, before, after, "VALUE_CHANGED")
        return
    if before != after:
        yield Change(prefix, before, after, "VALUE_CHANGED")
