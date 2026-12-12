"""Crash-tolerant persistent shadow history.

Uses an append-only JSONL file and an adjacent lock file. This is a local
integrity mechanism, not an external trust anchor.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import threading
import uuid
from typing import Any


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PersistentObservation:
    observation_id: str
    captured_at: str
    source_version: str
    payload: dict[str, Any]
    payload_hash: str
    previous_hash: str
    record_hash: str


class PersistentShadowHistory:
    GENESIS = "0" * 64

    def __init__(self, path: str | os.PathLike, source_version: str = "unknown"):
        self.path = Path(path)
        self.source_version = str(source_version)
        self._thread_lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    def _locked(self):
        class _Lock:
            def __init__(inner, outer):
                inner.outer = outer
                inner.stream = None
            def __enter__(inner):
                inner.outer._thread_lock.acquire()
                inner.stream = open(inner.outer.lock_path, "a+")
                fcntl.flock(inner.stream.fileno(), fcntl.LOCK_EX)
                return inner
            def __exit__(inner, exc_type, exc, tb):
                try:
                    fcntl.flock(inner.stream.fileno(), fcntl.LOCK_UN)
                    inner.stream.close()
                finally:
                    inner.outer._thread_lock.release()
        return _Lock(self)

    def _read_unlocked(self) -> list[PersistentObservation]:
        records = []
        if not self.path.exists():
            return records
        with self.path.open("r", encoding="utf-8") as stream:
            for line_no, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    raw = json.loads(line)
                    records.append(PersistentObservation(**raw))
                except Exception as exc:
                    raise ValueError(f"Malformed shadow history at line {line_no}: {type(exc).__name__}") from exc
        return records

    @staticmethod
    def _record_body(record: PersistentObservation) -> dict[str, Any]:
        return {
            "observation_id": record.observation_id,
            "captured_at": record.captured_at,
            "source_version": record.source_version,
            "payload": record.payload,
            "payload_hash": record.payload_hash,
            "previous_hash": record.previous_hash,
        }

    def _verify_records(self, records: list[PersistentObservation]) -> dict[str, Any]:
        previous = self.GENESIS
        for index, record in enumerate(records, 1):
            if record.payload_hash != _digest(record.payload):
                return {"valid": False, "failed_index": index, "reason": "PAYLOAD_HASH_MISMATCH"}
            if record.previous_hash != previous:
                return {"valid": False, "failed_index": index, "reason": "CHAIN_LINK_MISMATCH"}
            if record.record_hash != _digest(self._record_body(record)):
                return {"valid": False, "failed_index": index, "reason": "RECORD_HASH_MISMATCH"}
            previous = record.record_hash
        return {"valid": True, "count": len(records), "head": previous}

    def append(self, snapshot: dict[str, Any], *, captured_at: str | None = None) -> PersistentObservation:
        if not isinstance(snapshot, dict):
            raise TypeError("snapshot must be a dict")
        captured_at = captured_at or datetime.now(timezone.utc).isoformat()
        payload = json.loads(_canonical(snapshot))
        with self._locked():
            records = self._read_unlocked()
            verification = self._verify_records(records)
            if not verification["valid"]:
                raise ValueError(f"Shadow history integrity failure: {verification['reason']}")
            previous_hash = records[-1].record_hash if records else self.GENESIS
            observation_id = uuid.uuid4().hex
            payload_hash = _digest(payload)
            body = {
                "observation_id": observation_id,
                "captured_at": captured_at,
                "source_version": self.source_version,
                "payload": payload,
                "payload_hash": payload_hash,
                "previous_hash": previous_hash,
            }
            record = PersistentObservation(**body, record_hash=_digest(body))
            encoded = _canonical(asdict(record)) + "\n"
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            return record

    def records(self) -> tuple[PersistentObservation, ...]:
        with self._locked():
            records = self._read_unlocked()
            verification = self._verify_records(records)
            if not verification["valid"]:
                raise ValueError(f"Shadow history integrity failure: {verification['reason']}")
            return tuple(records)

    def verify(self) -> dict[str, Any]:
        with self._locked():
            records = self._read_unlocked()
            return self._verify_records(records)

    def compare_latest(self) -> dict[str, Any]:
        records = self.records()
        if len(records) < 2:
            return {"status": "INSUFFICIENT_HISTORY", "changes": [], "compared": False}
        before, after = records[-2].payload, records[-1].payload
        changes = list(_diff(before, after))
        return {
            "status": "CHANGES_DETECTED" if changes else "NO_CHANGES_OBSERVED",
            "compared": True,
            "from_observation": records[-2].observation_id,
            "to_observation": records[-1].observation_id,
            "changes": changes,
        }


def _diff(before: Any, after: Any, prefix: str = "") -> list[dict[str, Any]]:
    changes = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in before:
                changes.append({"path": path, "before": None, "after": after[key], "classification": "APPEARED"})
            elif key not in after:
                changes.append({"path": path, "before": before[key], "after": None, "classification": "MISSING_OR_UNAVAILABLE"})
            else:
                changes.extend(_diff(before[key], after[key], path))
    elif before != after:
        changes.append({"path": prefix, "before": before, "after": after, "classification": "VALUE_CHANGED"})
    return changes
