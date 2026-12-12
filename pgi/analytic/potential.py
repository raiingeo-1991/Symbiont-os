"""Conservative Step Potential Analysis for PGI.

DEPRECATED (kept for history and its existing tests): this analyzer compares the
numeric gap between two metrics. The PGI specification (sections 2 and 6) defines
step voltage as a check of a transition contract between components, not as a
comparison of raw numbers. Use pgi.contracts (MemoryJournalProbe,
ImmuneChainProbe, ContinuityChainProbe, PermissionChainProbe) instead.

Thresholds must name their source (specification, section 4). Boundaries created
without threshold_source are still accepted for compatibility, but every finding
is marked threshold_source="UNDECLARED" and the report carries a warning.

A software "potential" is an explicitly declared, normalized state coordinate.
It is not a physical voltage and must never be inferred by comparing unrelated
metrics. The analyzer is read-only and produces findings, never actions.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from math import isfinite
from typing import Any, Iterable
import warnings

THRESHOLD_SOURCES = {"CONTRACT", "CONFIGURATION", "TEST", "BASELINE", "POLICY"}


@dataclass(frozen=True)
class PotentialBoundary:
    boundary_id: str
    source_metric: str
    target_metric: str
    unit: str
    threshold: float
    max_rate_per_second: float | None = None
    description: str = ""
    threshold_source: str | None = None
    threshold_source_ref: str = ""

    def __post_init__(self):
        if not self.boundary_id or not self.source_metric or not self.target_metric:
            raise ValueError("boundary_id and metric names are required")
        if not self.unit:
            raise ValueError("unit is required; implicit units are forbidden")
        if not isfinite(float(self.threshold)) or self.threshold < 0:
            raise ValueError("threshold must be a finite non-negative number")
        if self.max_rate_per_second is not None and (
            not isfinite(float(self.max_rate_per_second)) or self.max_rate_per_second < 0
        ):
            raise ValueError("max_rate_per_second must be finite and non-negative")
        if self.threshold_source is not None:
            if self.threshold_source not in THRESHOLD_SOURCES:
                raise ValueError("threshold_source must be one of " + ", ".join(sorted(THRESHOLD_SOURCES)))
            if not str(self.threshold_source_ref).strip():
                raise ValueError("threshold_source_ref is required when threshold_source is given")


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed
    except (TypeError, ValueError):
        return None


def _number(metrics: dict, key: str):
    value = metrics.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if isfinite(value) else None


class PGIPotentialAnalyzer:
    VERSION = "PGI-POTENTIAL/0.3"

    def __init__(self, boundaries: Iterable[PotentialBoundary] = ()):
        self.boundaries = tuple(boundaries)
        ids = [b.boundary_id for b in self.boundaries]
        if len(ids) != len(set(ids)):
            raise ValueError("boundary_id values must be unique")
        warnings.warn(
            "PGIPotentialAnalyzer compares metric gaps and is deprecated; "
            "use pgi.contracts transition probes (specification, section 6).",
            DeprecationWarning, stacklevel=2,
        )

    def analyze(self, current: dict, previous: dict | None = None) -> dict:
        """Analyze only explicitly paired, same-unit state coordinates.

        Missing, malformed, non-finite, or incomparable data yields UNKNOWN.
        A step event is a threshold crossing, not merely a large absolute value.
        """
        cur_metrics = current.get("metrics") if isinstance(current, dict) else None
        if not isinstance(cur_metrics, dict):
            cur_metrics = {}
        prev_metrics = previous.get("metrics", {}) if isinstance(previous, dict) else {}
        if not isinstance(prev_metrics, dict):
            prev_metrics = {}
        cur_time = _timestamp(current.get("observed_at")) if isinstance(current, dict) else None
        prev_time = _timestamp(previous.get("observed_at")) if isinstance(previous, dict) else None
        elapsed = (cur_time - prev_time).total_seconds() if cur_time and prev_time else None
        if elapsed is not None and elapsed <= 0:
            elapsed = None

        findings = []
        for boundary in self.boundaries:
            left = _number(cur_metrics, boundary.source_metric)
            right = _number(cur_metrics, boundary.target_metric)
            base = {
                "boundary_id": boundary.boundary_id,
                "source_metric": boundary.source_metric,
                "target_metric": boundary.target_metric,
                "unit": boundary.unit,
                "threshold": boundary.threshold,
                "classification": "UNKNOWN",
                "action": "NONE",
                "threshold_source": boundary.threshold_source or "UNDECLARED",
                "threshold_source_ref": boundary.threshold_source_ref or None,
            }
            if left is None or right is None:
                findings.append({**base, "reason": "MISSING_OR_INVALID_COMPARABLE_STATE"})
                continue

            gap = abs(left - right)
            item = {**base, "source_value": left, "target_value": right,
                    "potential_gap": gap,
                    "classification": "DEVIATION" if gap > boundary.threshold else "PASS",
                    "reason": "THRESHOLD_EXCEEDED" if gap > boundary.threshold else "WITHIN_THRESHOLD"}

            old_left = _number(prev_metrics, boundary.source_metric)
            old_right = _number(prev_metrics, boundary.target_metric)
            if old_left is not None and old_right is not None and elapsed is not None:
                old_gap = abs(old_left - old_right)
                rate = (gap - old_gap) / elapsed
                item.update({"previous_potential_gap": old_gap,
                             "elapsed_seconds": elapsed,
                             "gap_rate_per_second": rate,
                             "rate_unit": f"{boundary.unit}/second"})
                if old_gap <= boundary.threshold < gap:
                    item["step_event"] = "THRESHOLD_CROSSING"
                    item["classification"] = "DEVIATION"
                elif (boundary.max_rate_per_second is not None
                      and abs(rate) > boundary.max_rate_per_second):
                    item["step_event"] = "RATE_LIMIT_EXCEEDED"
                    item["classification"] = "DEVIATION"
                else:
                    item["step_event"] = "NO_THRESHOLD_CROSSING"
            else:
                item["step_event"] = "UNKNOWN"
                item["rate_status"] = "UNKNOWN_INSUFFICIENT_COMPARABLE_HISTORY"
            findings.append(item)

        status = "UNKNOWN" if not findings or all(x["classification"] == "UNKNOWN" for x in findings) else "AVAILABLE"
        return {
            "schema": "PGI-POTENTIAL-ANALYSIS/1",
            "version": self.VERSION,
            "status": status,
            "observed_at": current.get("observed_at") if isinstance(current, dict) else None,
            "finding_count": len(findings),
            "deviation_count": sum(x["classification"] == "DEVIATION" for x in findings),
            "findings": findings,
            "semantics": "Software state-coordinate gaps; not physical voltage or proof of harm.",
            "action": "NONE",
            "deprecated": True,
            "superseded_by": "pgi.contracts",
            "warnings": (["Some thresholds have no declared source (specification, section 4)."]
                         if any(b.threshold_source is None for b in self.boundaries) else []),
        }

    def describe_contracts(self) -> list[dict]:
        return [asdict(item) for item in self.boundaries]
