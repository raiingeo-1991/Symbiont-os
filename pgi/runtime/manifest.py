"""Deterministic export for runtime interaction observations."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any


def build_manifest(events: list[dict[str, Any]], *, source_version: str) -> dict:
    if not isinstance(source_version, str) or not source_version.strip():
        raise ValueError("source_version is required")
    ordered = sorted(events, key=lambda e: (e.get("observed_at", ""), e.get("event_id", "")))
    payload = {
        "schema": "pgi.runtime-interactions.v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_version": source_version,
        "completeness": "PARTIAL",
        "events": ordered,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, default=str).encode("utf-8")
    payload["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
    return payload
