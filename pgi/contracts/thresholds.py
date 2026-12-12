"""Thresholds with a mandatory, declared source (PGI specification, section 4).

A threshold may not be invented: it must name where it came from — a contract,
a configuration, a test, a measured baseline or an approved policy.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from enum import Enum
from math import isfinite, ceil
from typing import Iterable


class ThresholdSource(str, Enum):
    CONTRACT = "CONTRACT"
    CONFIGURATION = "CONFIGURATION"
    TEST = "TEST"
    BASELINE = "BASELINE"
    POLICY = "POLICY"


@dataclass(frozen=True)
class Threshold:
    value: float
    unit: str
    source: ThresholdSource
    source_ref: str

    def __post_init__(self):
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ValueError("threshold value must be a number")
        if not isfinite(float(self.value)) or float(self.value) <= 0:
            raise ValueError("threshold value must be finite and positive")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("unit is required; implicit units are forbidden")
        if not isinstance(self.source, ThresholdSource):
            raise ValueError("source must be a ThresholdSource; undeclared thresholds are forbidden")
        if not isinstance(self.source_ref, str) or not self.source_ref.strip():
            raise ValueError("source_ref is required: say where the threshold came from")

    def to_dict(self) -> dict:
        data = asdict(self)
        data["source"] = self.source.value
        return data


def normalized_excess(value: float, limit: Threshold) -> float:
    """d = max(0, (value - limit) / limit), as in section 5 of the specification."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(float(value)):
        raise ValueError("value must be a finite number")
    return max(0.0, (float(value) - float(limit.value)) / float(limit.value))


def baseline_threshold(
    samples: Iterable[float],
    *,
    unit: str,
    multiplier: float,
    min_samples: int = 5,
    floor: float | None = None,
    description: str = "",
) -> Threshold:
    """Derive a threshold from measured samples: p95 x multiplier (optionally floored).

    Raises ValueError when there are too few valid samples: a baseline that was
    not measured cannot be used as a source.
    """
    values = sorted(
        float(x) for x in samples
        if not isinstance(x, bool) and isinstance(x, (int, float)) and isfinite(float(x)) and float(x) >= 0
    )
    if len(values) < max(1, int(min_samples)):
        raise ValueError(
            f"baseline needs at least {min_samples} valid samples, got {len(values)}"
        )
    if not isfinite(float(multiplier)) or float(multiplier) < 1:
        raise ValueError("multiplier must be finite and >= 1")
    p95 = values[min(len(values) - 1, max(0, ceil(0.95 * len(values)) - 1))]
    value = p95 * float(multiplier)
    if floor is not None:
        value = max(value, float(floor))
    if value <= 0:
        raise ValueError("baseline produced a non-positive threshold")
    ref = (
        f"measured baseline: n={len(values)}, p95={p95:.6g} {unit}, "
        f"max={values[-1]:.6g} {unit}, multiplier={multiplier}"
        + (f", floor={floor} {unit}" if floor is not None else "")
        + (f"; {description}" if description else "")
    )
    return Threshold(value=value, unit=unit, source=ThresholdSource.BASELINE, source_ref=ref)
