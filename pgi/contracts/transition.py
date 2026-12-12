"""Transition contracts: PGI "step voltage" as defined in section 6 of the specification.

Step voltage is a check of the boundary between two connected components:
the expected result of a transition i -> j is compared with what actually
happened. Raw numbers of different components are never compared.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .thresholds import Threshold


class TransitionStatus(str, Enum):
    PASS = "PASS"                      # transition matches the contract
    DELAYED = "DELAYED"                # not finished yet, still inside the allowed window
    DEVIATION = "DEVIATION"            # differs from expectation; breach not proven
    VIOLATION = "VIOLATION"            # breach confirmed by sufficient evidence
    SUSPECTED = "SUSPECTED"            # signs of a problem, evidence insufficient
    UNKNOWN = "UNKNOWN"                # cannot be checked with available data
    NOT_APPLICABLE = "NOT_APPLICABLE"  # contract does not apply to this item


# Order used to summarise many findings into one overall status.
# UNKNOWN is never promoted to VIOLATION; it only outranks PASS.
STATUS_SEVERITY = {
    TransitionStatus.NOT_APPLICABLE: 0,
    TransitionStatus.PASS: 1,
    TransitionStatus.DELAYED: 2,
    TransitionStatus.UNKNOWN: 3,
    TransitionStatus.SUSPECTED: 4,
    TransitionStatus.DEVIATION: 5,
    TransitionStatus.VIOLATION: 6,
}


@dataclass(frozen=True)
class TransitionContract:
    contract_id: str
    version: str
    source_component: str
    target_component: str
    correlation_key: str
    expected_event_type: str
    source_ref: str
    delivery_window: Threshold | None = None
    description: str = ""

    def __post_init__(self):
        for name in ("contract_id", "version", "source_component", "target_component",
                     "correlation_key", "expected_event_type", "source_ref"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
        if self.delivery_window is not None and not isinstance(self.delivery_window, Threshold):
            raise ValueError("delivery_window must be a Threshold with a declared source")

    def to_dict(self) -> dict:
        return {
            "contract_id": self.contract_id,
            "version": self.version,
            "source_component": self.source_component,
            "target_component": self.target_component,
            "correlation_key": self.correlation_key,
            "expected_event_type": self.expected_event_type,
            "source_ref": self.source_ref,
            "delivery_window": self.delivery_window.to_dict() if self.delivery_window else None,
            "description": self.description,
        }


def overall_status(statuses) -> TransitionStatus:
    statuses = list(statuses)
    if not statuses:
        return TransitionStatus.UNKNOWN
    worst = max(statuses, key=lambda s: STATUS_SEVERITY[s])
    if worst == TransitionStatus.NOT_APPLICABLE:
        return TransitionStatus.NOT_APPLICABLE
    return worst
