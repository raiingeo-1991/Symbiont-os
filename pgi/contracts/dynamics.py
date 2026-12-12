"""Gradient of one transition metric (PGI specification, section 7).

V(t) = [D(t) - D(t - dt)] / dt   and   A(t) = [V(t) - V(t - dt)] / dt

Rules kept from the specification:
* only one metric with unchanged meaning and unit is used;
* uneven time intervals are used explicitly, never assumed equal;
* missing observations are skipped, never treated as zero change;
* nothing is smoothed away: the largest single jump is always reported.
"""
from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import Iterable

SCHEMA = "PGI-TRANSITION-GRADIENT/1"


def _time(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def gradient(points: Iterable[tuple], *, metric: str, unit: str) -> dict:
    clean = []
    skipped = 0
    for item in points:
        try:
            t, value = item
        except (TypeError, ValueError):
            skipped += 1
            continue
        t = _time(t)
        if t is None or isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not isfinite(float(value)):
            skipped += 1
            continue
        clean.append((t, float(value)))
    clean.sort(key=lambda p: p[0])

    base = {
        "schema": SCHEMA,
        "metric": metric,
        "unit": unit,
        "velocity_unit": f"{unit}/second",
        "acceleration_unit": f"{unit}/second^2",
        "observations": len(clean),
        "skipped_invalid": skipped,
        "action": "NONE",
    }
    velocities = []
    for (t0, v0), (t1, v1) in zip(clean, clean[1:]):
        dt = (t1 - t0).total_seconds()
        if dt <= 0:
            skipped += 1
            continue
        velocities.append({"from": t0, "to": t1, "dt_seconds": dt,
                           "delta": v1 - v0, "velocity": (v1 - v0) / dt})
    base["skipped_invalid"] = skipped
    if not velocities:
        return {**base, "status": "UNKNOWN", "reason": "NEED_AT_LEAST_TWO_OBSERVATIONS",
                "latest_velocity": None, "latest_acceleration": None, "largest_jump": None}

    accelerations = []
    for a, b in zip(velocities, velocities[1:]):
        mid_a = a["from"] + (a["to"] - a["from"]) / 2
        mid_b = b["from"] + (b["to"] - b["from"]) / 2
        dt = (mid_b - mid_a).total_seconds()
        if dt > 0:
            accelerations.append((b["velocity"] - a["velocity"]) / dt)

    jump = max(velocities, key=lambda v: abs(v["delta"]))
    latest = velocities[-1]
    return {
        **base,
        "status": "AVAILABLE",
        "latest_value": clean[-1][1],
        "latest_velocity": latest["velocity"],
        "latest_interval_seconds": latest["dt_seconds"],
        "latest_acceleration": accelerations[-1] if accelerations else None,
        "acceleration_status": "AVAILABLE" if accelerations else "UNKNOWN_NEED_THREE_OBSERVATIONS",
        "largest_jump": {
            "delta": jump["delta"],
            "at": jump["to"].isoformat(),
            "dt_seconds": jump["dt_seconds"],
        },
        "semantics": "Rates describe change of one metric; they are not predictions or proof of harm.",
    }
