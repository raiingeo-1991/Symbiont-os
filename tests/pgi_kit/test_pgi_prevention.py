from pgi.analytic.prevention import PGIPreventionAdvisor


def test_missing_inputs_are_unknown_and_non_executable():
    result = PGIPreventionAdvisor().evaluate(None, None)
    assert result["status"] == "UNKNOWN"
    assert result["action"] == "NONE"
    assert result["execution_permitted"] is False
    assert result["proposals"] == []


def test_deviation_and_worsening_produce_human_review_only():
    potential = {"findings": [{"classification": "DEVIATION"}]}
    gradient = {"status": "AVAILABLE", "trend": "WORSENING", "policy_events": []}
    prediction = {"status": "AVAILABLE", "classification": "HYPOTHESIS"}
    result = PGIPreventionAdvisor().evaluate(potential, gradient, prediction)
    assert result["status"] == "AVAILABLE"
    assert result["review_required"] is True
    assert "BOUNDARY_DEVIATION" in result["signals"]
    assert "WORSENING_GRADIENT" in result["signals"]
    assert result["prediction_context"] == "HYPOTHESIS_ONLY"
    assert result["action"] == "NONE"
    assert result["execution_permitted"] is False
    assert result["owner_approval_required"] is True
    assert all(p["executable"] is False for p in result["proposals"])


def test_unknown_boundary_is_not_pass():
    potential = {"findings": [{"classification": "UNKNOWN"}]}
    gradient = {"status": "UNKNOWN", "trend": "UNKNOWN"}
    result = PGIPreventionAdvisor().evaluate(potential, gradient)
    assert result["status"] == "UNKNOWN"
    assert result["review_required"] is False


def test_clean_stable_state_does_not_raise_review():
    potential = {"findings": [{"classification": "PASS"}]}
    gradient = {"status": "AVAILABLE", "trend": "STABLE", "policy_events": []}
    result = PGIPreventionAdvisor().evaluate(potential, gradient)
    assert result["status"] == "AVAILABLE"
    assert result["review_required"] is False
    assert result["proposals"] == []


def test_policy_event_requests_review_without_executing():
    potential = {"findings": [{"classification": "PASS"}]}
    gradient = {"status": "AVAILABLE", "trend": "STABLE", "policy_events": ["RATE_LIMIT_EXCEEDED"]}
    result = PGIPreventionAdvisor().evaluate(potential, gradient)
    assert result["review_required"] is True
    assert "RATE_LIMIT_EXCEEDED" in result["signals"]
    assert result["execution_permitted"] is False
