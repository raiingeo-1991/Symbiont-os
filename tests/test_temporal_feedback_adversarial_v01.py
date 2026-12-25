from pathlib import Path
import importlib.util
import json
import subprocess
import sys

SCRIPT = Path(__file__).resolve().parents[1] / "experiments" / "research" / "temporal_feedback_adversarial_v01.py"


def load_module():
    spec = importlib.util.spec_from_file_location("temporal_feedback_adversarial_v01", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_real_search_marks_retrieved_record_and_updates_recall_history():
    mod = load_module()
    result = mod.run_case("A", correction=False)
    first = result["rounds"][0]
    assert first["top1"] == "wrong-repeated"
    assert first["recall"]["wrong-repeated"]["recall_count"] == 1
    assert first["recall"]["wrong-repeated"]["last_recall"] is not None


def test_all_arms_run_six_dynamic_retrieval_rounds():
    mod = load_module()
    for arm in ("A", "B", "C"):
        result = mod.run_case(arm, correction=False)
        assert len(result["rounds"]) == 6
        assert all(item["top1"] for item in result["rounds"])


def test_owner_correction_is_present_in_results_for_all_arms():
    mod = load_module()
    for arm in ("A", "B", "C"):
        result = mod.run_case(arm, correction=True)
        assert "owner-correction" in result["after_owner_correction_top3"]


def test_report_is_json_serializable():
    mod = load_module()
    payload = {arm: mod.run_case(arm, correction=True) for arm in ("A", "B", "C")}
    encoded = json.dumps(payload)
    assert json.loads(encoded).keys() == {"A", "B", "C"}


def test_repeated_retrieval_can_reinforce_wrong_top1_in_adversarial_case():
    mod = load_module()
    result = mod.run_case("C", correction=True)
    assert [item["top1"] for item in result["rounds"]] == ["wrong-repeated"] * 6
    assert result["rounds"][-1]["recall"]["wrong-repeated"]["recall_count"] == 6
    assert result["after_owner_correction_top3"][0] == "wrong-repeated"
