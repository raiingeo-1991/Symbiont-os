from datetime import datetime, timedelta, timezone
import pytest

from pgi.analytic.gradient import GradientPolicy, PGIGradientAnalyzer
from pgi.analytic.potential import PotentialBoundary


def boundary():
    return PotentialBoundary("E-01", "a.state", "b.state", "normalized_unit", 0.2)


def snap(t, a, b):
    return {"observed_at": t.isoformat(), "metrics": {"a.state": a, "b.state": b}}


def test_worsening_rate_and_acceleration_are_computed_from_history():
    t = datetime(2026, 12, 9, tzinfo=timezone.utc)
    history = [snap(t, 0, 0.1), snap(t + timedelta(seconds=1), 0, 0.2),
               snap(t + timedelta(seconds=3), 0, 0.6)]
    result = PGIGradientAnalyzer(boundary()).analyze(history)
    assert result["status"] == "AVAILABLE"
    assert result["trend"] == "WORSENING"
    assert result["rate"] == pytest.approx(0.2)
    assert result["acceleration"] == pytest.approx(0.06666666666666667)
    assert result["action"] == "NONE"


def test_improving_trend():
    t = datetime(2026, 12, 9, tzinfo=timezone.utc)
    result = PGIGradientAnalyzer(boundary()).analyze([
        snap(t, 0, 0.8), snap(t + timedelta(seconds=2), 0, 0.4)])
    assert result["trend"] == "IMPROVING"
    assert result["acceleration"] is None


def test_acceleration_limit_is_only_checked_with_three_points():
    t = datetime(2026, 12, 9, tzinfo=timezone.utc)
    analyzer = PGIGradientAnalyzer(boundary(), GradientPolicy(max_abs_acceleration_per_second2=0.01))
    two = analyzer.analyze([snap(t, 0, 0), snap(t + timedelta(seconds=1), 0, 1)])
    assert two["policy_events"] == []
    three = analyzer.analyze([snap(t, 0, 0), snap(t + timedelta(seconds=1), 0, 0.1),
                              snap(t + timedelta(seconds=2), 0, 0.5)])
    assert "ACCELERATION_LIMIT_EXCEEDED" in three["policy_events"]


def test_non_monotonic_history_is_unknown_not_reordered():
    t = datetime(2026, 12, 9, tzinfo=timezone.utc)
    result = PGIGradientAnalyzer(boundary()).analyze([
        snap(t + timedelta(seconds=1), 0, 0.2), snap(t, 0, 0.3)])
    assert result["status"] == "UNKNOWN"
    assert result["reason"] == "NON_MONOTONIC_TIMESTAMP_ORDER"


def test_missing_metric_invalidates_series():
    t = datetime(2026, 12, 9, tzinfo=timezone.utc)
    result = PGIGradientAnalyzer(boundary()).analyze([
        snap(t, 0, 0.1), {"observed_at": (t + timedelta(seconds=1)).isoformat(), "metrics": {"a.state": 0}}])
    assert result["status"] == "UNKNOWN"
    assert result["rate"] is None


def test_policy_rejects_negative_threshold():
    with pytest.raises(ValueError):
        GradientPolicy(max_abs_rate_per_second=-1)
