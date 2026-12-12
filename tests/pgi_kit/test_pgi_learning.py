from pgi.analytic.learning import PGIPredictiveLearning


def prediction(pid="p1", **kw):
    value = {"prediction_id": pid, "boundary_id": "B-1", "target_time": 100.0,
             "forecast_value": 12.0, "unit": "ms", "source_refs": ["event:1"],
             "classification": "HYPOTHESIS"}
    value.update(kw)
    return value


def outcome(pid="p1", **kw):
    value = {"prediction_id": pid, "observed_time": 110.0, "actual_value": 15.0,
             "unit": "ms", "source_refs": ["event:2"]}
    value.update(kw)
    return value


def test_prediction_and_outcome_are_compared():
    learning = PGIPredictiveLearning()
    assert learning.record_prediction(prediction())["status"] == "RECORDED"
    result = learning.record_outcome(outcome())
    assert result["status"] == "EVALUATED"
    assert result["signed_error"] == 3.0
    assert learning.summary("B-1", "ms")["mean_absolute_error"] == 3.0


def test_outcome_requires_provenance_and_matching_units():
    learning = PGIPredictiveLearning()
    learning.record_prediction(prediction())
    assert learning.record_outcome(outcome(unit="s"))["reason"] == "UNIT_MISMATCH"
    assert learning.record_outcome(outcome(source_refs=[]))["reason"] == "OUTCOME_PROVENANCE_REQUIRED"


def test_early_outcome_and_duplicate_are_rejected():
    learning = PGIPredictiveLearning()
    learning.record_prediction(prediction())
    assert learning.record_outcome(outcome(observed_time=99))["reason"] == "OUTCOME_PRECEDES_FORECAST_TARGET"
    assert learning.record_outcome(outcome())["status"] == "EVALUATED"
    assert learning.record_outcome(outcome())["reason"] == "OUTCOME_ALREADY_RECORDED"


def test_ledger_persists_across_instances(tmp_path):
    path = tmp_path / "learning.jsonl"
    first = PGIPredictiveLearning(path)
    first.record_prediction(prediction())
    first.record_outcome(outcome())
    second = PGIPredictiveLearning(path)
    assert second.summary()["evaluated_count"] == 1
    assert second.status()["automatic_model_updates"] is False


def test_missing_comparable_history_is_unknown():
    result = PGIPredictiveLearning().summary()
    assert result["status"] == "UNKNOWN"
