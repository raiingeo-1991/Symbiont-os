"""Typed runtime interaction events for PGI.

Events are observations, not proof of a complete dependency graph.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any, Mapping
import hashlib
import json


@dataclass(frozen=True)
class RuntimeInteraction:
    event_id: str
    source_component: str
    target_component: str
    interaction_type: str
    observed_at: str
    evidence_source: str
    evidence_ref: str
    confidence: str = "OBSERVED"
    metadata: Mapping[str, Any] | None = None

    def canonical_payload(self) -> dict[str, Any]:
        return asdict(self)

    def digest(self) -> str:
        raw = json.dumps(
            self.canonical_payload(), sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, default=str
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def make_interaction(
    *, event_id: str, source_component: str, target_component: str,
    interaction_type: str, evidence_source: str, evidence_ref: str,
    observed_at: str | None = None, metadata: Mapping[str, Any] | None = None
) -> RuntimeInteraction:
    required = (event_id, source_component, target_component,
                interaction_type, evidence_source, evidence_ref)
    if any(not isinstance(v, str) or not v.strip() for v in required):
        raise ValueError("interaction identifiers and provenance must be non-empty strings")
    stamp = observed_at or datetime.now(timezone.utc).isoformat()
    # Validate ISO timestamp; preserve original representation.
    datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return RuntimeInteraction(
        event_id=event_id, source_component=source_component,
        target_component=target_component, interaction_type=interaction_type,
        observed_at=stamp, evidence_source=evidence_source,
        evidence_ref=evidence_ref, metadata=dict(metadata or {})
    )
