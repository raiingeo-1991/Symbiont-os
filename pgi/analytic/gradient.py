"""Conservative time-series gradient analysis for PGI (v0.4).

Rates and acceleration are computed only from consecutive, valid observations
of one explicitly declared PotentialBoundary. This is software telemetry,
not a physical voltage/current model. The analyzer is read-only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Iterable

from .potential import PGIPotentialAnalyzer, PotentialBoundary, _timestamp


@dataclass(frozen=True)
class GradientPolicy:
    """Optional alert limits; None means no policy threshold is configured."""
    max_abs_rate_per_second: float | None = None
    max_abs_acceleration_per_second2: float | None = None
    stable_rate_epsilon: float = 1e-9

    def __post_init__(self):
        for name in ("max_abs_rate_per_second", "max_abs_acceleration_per_second2"):
            value = getattr(self, name)
            if value is not None and (not isfinite(float(value)) or value < 0):
                raise ValueError(f"{name} must be finite and non-negative")
        if not isfinite(float(self.stable_rate_epsilon)) or self.stable_rate_epsilon < 0:
            raise ValueError("stable_rate_epsilon must be finite and non-negative")


class PGIGradientAnalyzer:
    VERSION = "PGI-GRADIENT/0.4"

    def __init__(self, boundary: PotentialBoundary, policy: GradientPolicy | None = None):
        self.boundary = boundary
        self.policy = policy or GradientPolicy()
        self._potential = PGIPotentialAnalyzer([boundary])

    def analyze(self, history: Iterable[dict]) -> dict:
        """Analyze chronological snapshots; input order is never silently fixed.

        At least two valid observations are needed for a rate and three for
        acceleration. Duplicate/out-of-order timestamps invalidate the series.
        """
        snapshots = list(history)
        points = []
        invalid_reason = None
        previous_time = None
        for index, snapshot in enumerate(snapshots):
            if not isinstance(snapshot, dict):
                invalid_reason = "INVALID_SNAPSHOT"
                break
            observed = _timestamp(snapshot.get("observed_at"))
            if observed is None:
                invalid_reason = "INVALID_OR_TIMEZONE_NAIVE_TIMESTAMP"
                break
            if previous_time is not None and (observed - previous_time).total_seconds() <= 0:
                invalid_reason = "NON_MONOTONIC_TIMESTAMP_ORDER"
                break
            result = self._potential.analyze(snapshot)
            finding = result["findings"][0] if result["findings"] else None
            if not finding or finding.get("classification") == "UNKNOWN":
                invalid_reason = "MISSING_OR_INVALID_COMPARABLE_STATE"
                break
            points.append({"index": index, "observed_at": snapshot["observed_at"],
                           "timestamp": observed,
                           "gap": finding["potential_gap"]})
            previous_time = observed

        base = {
            "schema": "PGI-GRADIENT-ANALYSIS/1",
            "version": self.VERSION,
            "boundary_id": self.boundary.boundary_id,
            "unit": self.boundary.unit,
            "observation_count": len(snapshots),
            "valid_point_count": len(points),
            "action": "NONE",
        }
        if invalid_reason:
            return {**base, "status": "UNKNOWN", "reason": invalid_reason,
                    "rate": None, "acceleration": None, "trend": "UNKNOWN",
                    "policy_events": []}
        if len(points) < 2:
            return {**base, "status": "UNKNOWN", "reason": "INSUFFICIENT_HISTORY_FOR_RATE",
                    "rate": None, "acceleration": None, "trend": "UNKNOWN",
                    "policy_events": []}

        rates = []
        for left, right in zip(points, points[1:]):
            dt = (right["timestamp"] - left["timestamp"]).total_seconds()
            rates.append((right["gap"] - left["gap"]) / dt)
        latest_rate = rates[-1]
        if abs(latest_rate) <= self.policy.stable_rate_epsilon:
            trend = "STABLE"
        elif latest_rate > 0:
            trend = "WORSENING"
        else:
            trend = "IMPROVING"

        acceleration = None
        if len(rates) >= 2:
            # Rates are located at the midpoint of their respective intervals.
            midpoints = []
            for left, right in zip(points, points[1:]):
                midpoints.append((left["timestamp"].timestamp() + right["timestamp"].timestamp()) / 2)
            midpoint_dt = midpoints[-1] - midpoints[-2]
            if midpoint_dt > 0:
                acceleration = (rates[-1] - rates[-2]) / midpoint_dt

        events = []
        if (self.policy.max_abs_rate_per_second is not None
                and abs(latest_rate) > self.policy.max_abs_rate_per_second):
            events.append("RATE_LIMIT_EXCEEDED")
        if (acceleration is not None
                and self.policy.max_abs_acceleration_per_second2 is not None
                and abs(acceleration) > self.policy.max_abs_acceleration_per_second2):
            events.append("ACCELERATION_LIMIT_EXCEEDED")

        return {**base, "status": "AVAILABLE", "reason": "VALID_COMPARABLE_TIME_SERIES",
                "latest_gap": points[-1]["gap"],
                "rate": latest_rate, "rate_unit": f"{self.boundary.unit}/second",
                "acceleration": acceleration,
                "acceleration_unit": f"{self.boundary.unit}/second^2" if acceleration is not None else None,
                "trend": trend, "policy_events": events,
                "series": [{"observed_at": p["observed_at"], "gap": p["gap"]} for p in points]}
