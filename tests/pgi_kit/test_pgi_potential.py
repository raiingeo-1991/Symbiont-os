from datetime import datetime, timezone, timedelta
import pytest
from pgi.analytic.potential import PGIPotentialAnalyzer, PotentialBoundary


def snap(t, a, b):
    return {"observed_at": t.isoformat(), "metrics": {"a.state": a, "b.state": b}}


def analyzer(**kwargs):
    return PGIPotentialAnalyzer([PotentialBoundary(
        "E-01", "a.state", "b.state", "normalized_unit", 0.2,
        max_rate_per_second=0.1, **kwargs)])


def test_missing_comparable_metric_is_unknown():
    result = analyzer().analyze({"observed_at": "2026-12-09T10:00:00+00:00", "metrics": {"a.state": 1}})
    assert result["status"] == "UNKNOWN"
    assert result["findings"][0]["classification"] == "UNKNOWN"
    assert result["action"] == "NONE"


def test_threshold_crossing_is_reported_as_deviation():
    t = datetime(2026, 12, 9, 10, tzinfo=timezone.utc)
    previous = snap(t, 0.1, 0.2)
    current = snap(t + timedelta(seconds=2), 0.1, 0.6)
    result = analyzer().analyze(current, previous)
    finding = result["findings"][0]
    assert finding["step_event"] == "THRESHOLD_CROSSING"
    assert finding["classification"] == "DEVIATION"
    assert finding["potential_gap"] == pytest.approx(0.5)


def test_unrelated_metrics_are_never_compared_implicitly():
    result = PGIPotentialAnalyzer().analyze({"observed_at": "2026-12-09T10:00:00+00:00", "metrics": {"x": 1, "y": 100}})
    assert result["finding_count"] == 0
    assert result["status"] == "UNKNOWN"


def test_boolean_values_are_not_numeric_state_coordinates():
    result = analyzer().analyze({"observed_at": "2026-12-09T10:00:00+00:00", "metrics": {"a.state": True, "b.state": 0.0}})
    assert result["findings"][0]["classification"] == "UNKNOWN"


def test_non_monotonic_or_missing_time_does_not_invent_rate():
    current = {"observed_at": "2026-12-09T10:00:00+00:00", "metrics": {"a.state": 0.0, "b.state": 1.0}}
    previous = {"observed_at": "2026-12-09T10:00:00+00:00", "metrics": {"a.state": 0.0, "b.state": 0.0}}
    finding = analyzer().analyze(current, previous)["findings"][0]
    assert "gap_rate_per_second" not in finding
    assert finding["rate_status"] == "UNKNOWN_INSUFFICIENT_COMPARABLE_HISTORY"
