from pgi.analytic.predictive import PGIPredictiveModel


def valid(**overrides):
    value = {
        "status": "AVAILABLE", "boundary_id": "B-01", "unit": "score",
        "latest_gap": 10.0, "rate": 0.5, "acceleration": 0.1,
    }
    value.update(overrides)
    return value


def test_returns_conditional_scenarios_without_probabilities():
    result = PGIPredictiveModel().predict(valid(), 10)
    assert result["status"] == "AVAILABLE"
    assert result["classification"] == "HYPOTHESIS"
    assert result["probabilities"] is None
    assert result["scenario_count"] == 4
    assert result["scenarios"][0]["projected_gap"] == 15.0
    assert result["scenarios"][3]["projected_gap"] == 20.0
    assert result["uncertainty"]["status"] == "NOT_QUANTIFIED"


def test_without_acceleration_omits_acceleration_scenario():
    result = PGIPredictiveModel().predict(valid(acceleration=None), 10)
    assert result["status"] == "AVAILABLE"
    assert result["scenario_count"] == 3


def test_unavailable_gradient_returns_unknown():
    result = PGIPredictiveModel().predict({"status": "UNKNOWN"}, 10)
    assert result["status"] == "UNKNOWN"
    assert result["scenarios"] == []


def test_rejects_nonpositive_or_excessive_horizon():
    model = PGIPredictiveModel()
    assert model.predict(valid(), 0)["status"] == "UNKNOWN"
    assert model.predict(valid(), model.MAX_HORIZON_SECONDS + 1)["status"] == "UNKNOWN"


def test_rejects_missing_unit_and_nonfinite_values():
    model = PGIPredictiveModel()
    assert model.predict(valid(unit=None), 10)["status"] == "UNKNOWN"
    assert model.predict(valid(rate=float("nan")), 10)["status"] == "UNKNOWN"
