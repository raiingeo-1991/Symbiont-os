import json

import pytest

from symbiont_core import CognitiveState, CognitiveStateError


def test_missing_state_file_uses_defaults(tmp_path):
    state = CognitiveState(tmp_path / "cognitive_state.json")
    assert state.data == CognitiveState.DEFAULT


def test_valid_partial_state_preserves_defaults_for_missing_fields(tmp_path):
    path = tmp_path / "cognitive_state.json"
    path.write_text(json.dumps({"stress": 0.75}), encoding="utf-8")

    state = CognitiveState(path)

    assert state.data["stress"] == 0.75
    assert state.data["confidence"] == CognitiveState.DEFAULT["confidence"]


@pytest.mark.parametrize("value", ["corrupt", None, True, [], {}])
def test_non_numeric_state_value_is_rejected(tmp_path, value):
    path = tmp_path / "cognitive_state.json"
    path.write_text(json.dumps({"stress": value}), encoding="utf-8")

    with pytest.raises(CognitiveStateError, match="stress"):
        CognitiveState(path)


@pytest.mark.parametrize("value", [-0.01, 1.01, float("inf"), float("nan")])
def test_out_of_range_or_non_finite_state_value_is_rejected(tmp_path, value):
    path = tmp_path / "cognitive_state.json"
    path.write_text(json.dumps({"confidence": value}), encoding="utf-8")

    with pytest.raises(CognitiveStateError, match="confidence"):
        CognitiveState(path)


def test_malformed_json_is_not_silently_replaced_with_defaults(tmp_path):
    path = tmp_path / "cognitive_state.json"
    original = '{"stress": '
    path.write_text(original, encoding="utf-8")

    with pytest.raises(CognitiveStateError, match="Unable to read"):
        CognitiveState(path)

    assert path.read_text(encoding="utf-8") == original


def test_unknown_fields_are_preserved_without_becoming_cognitive_parameters(tmp_path):
    path = tmp_path / "cognitive_state.json"
    future_value = {"schema": 2, "payload": ["opaque", 7, True]}
    path.write_text(
        json.dumps({"stress": 0.2, "future_field": future_value}),
        encoding="utf-8",
    )

    state = CognitiveState(path)

    assert state.data["future_field"] == future_value
    assert state.data["stress"] == 0.2
    assert "future_field" not in CognitiveState.DEFAULT


def test_unknown_fields_survive_adapt_save_and_reload(tmp_path):
    path = tmp_path / "cognitive_state.json"
    future_value = {"schema": 2, "payload": ["keep", 42]}
    path.write_text(
        json.dumps({"stress": 0.2, "future_field": future_value}),
        encoding="utf-8",
    )

    state = CognitiveState(path)
    # CD-09: чувства владельца («устал») больше не меняют состояние Сима; дело — меняет.
    state.adapt_from_text("проблема с насосом")
    reloaded = CognitiveState(path)

    assert reloaded.data["future_field"] == future_value
    assert reloaded.data["urgency"] == pytest.approx(0.1, abs=1e-3)
    assert reloaded.data["stress"] == pytest.approx(0.2, abs=1e-3)


def test_update_cannot_mutate_unknown_fields(tmp_path):
    path = tmp_path / "cognitive_state.json"
    future_value = {"schema": 2, "payload": ["immutable-to-this-version"]}
    path.write_text(
        json.dumps({"stress": 0.2, "future_field": future_value}),
        encoding="utf-8",
    )

    state = CognitiveState(path)
    state.update(future_field="overwritten", stress=0.4)
    reloaded = CognitiveState(path)

    assert reloaded.data["future_field"] == future_value
    assert reloaded.data["stress"] == pytest.approx(0.4)
