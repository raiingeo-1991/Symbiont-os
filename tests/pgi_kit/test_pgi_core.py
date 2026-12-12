from datetime import datetime, timezone, timedelta

from pgi.analytic import PGICore, PotentialBoundary


def history(gaps=(1.0, 1.5, 2.0)):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i, gap in enumerate(gaps):
        rows.append({
            "observed_at": (start + timedelta(seconds=i * 10)).isoformat(),
            "metrics": {"left.state": 0.0, "right.state": gap},
        })
    return rows


def make_core():
    return PGICore([PotentialBoundary(
        boundary_id="PGI-E-TEST", source_metric="left.state",
        target_metric="right.state", unit="normalized_state",
        threshold=1.25, max_rate_per_second=0.1,
    )])


def test_core_runs_all_ordered_stages():
    result = make_core().analyze_boundary("PGI-E-TEST", history(), 60)
    assert result["status"] == "AVAILABLE"
    stages = result["mechanisms"]
    assert stages["step_potential"]["status"] == "AVAILABLE"
    assert stages["gradient"]["status"] == "AVAILABLE"
    assert stages["scenario_prediction"]["classification"] == "HYPOTHESIS"
    assert stages["predictive_prevention"]["action"] == "NONE"


def test_no_horizon_keeps_prediction_unknown():
    result = make_core().analyze_boundary("PGI-E-TEST", history())
    assert result["mechanisms"]["scenario_prediction"]["status"] == "UNKNOWN"


def test_unknown_boundary_does_not_guess():
    result = make_core().analyze_boundary("missing", history(), 10)
    assert result["status"] == "UNKNOWN"
    assert result["reason"] == "BOUNDARY_NOT_REGISTERED"


def test_missing_observations_unknown():
    assert make_core().analyze_boundary("PGI-E-TEST", [], 10)["status"] == "UNKNOWN"


def test_single_observation_gradient_unknown_but_potential_available():
    result = make_core().analyze_boundary("PGI-E-TEST", history((1.0,)) , 10)
    assert result["mechanisms"]["gradient"]["status"] == "UNKNOWN"
    assert result["status"] == "AVAILABLE"


def test_duplicate_boundary_ids_rejected():
    boundary = PotentialBoundary("x", "a", "b", "u", 1)
    try:
        PGICore([boundary, boundary])
    except ValueError as exc:
        assert "unique" in str(exc)
    else:
        raise AssertionError("duplicate boundary ids must be rejected")


def test_status_declares_read_only_and_no_auto_updates():
    status = make_core().status()
    assert status["mode"] == "READ_ONLY"
    assert status["automatic_execution"] is False
    assert status["automatic_threshold_updates"] is False


def test_result_never_authorizes_execution():
    result = make_core().analyze_boundary("PGI-E-TEST", history(), 30)
    assert result["execution_permitted"] is False
    assert result["action"] == "NONE"


def test_projection_remains_hypothesis():
    result = make_core().analyze_boundary("PGI-E-TEST", history(), 30)
    prediction = result["mechanisms"]["scenario_prediction"]
    assert prediction["classification"] == "HYPOTHESIS"
    assert prediction["probabilities"] is None


def test_validator_is_separate_from_analysis():
    result = make_core().validate_proposal({})
    assert result["decision"] == "INSUFFICIENT_INFORMATION"
    assert result["execution_permitted"] is False
