import json

import pytest

from pgi.analytic.shadow import PGIShadowSession


class FakeAdapter:
    def __init__(self):
        self.calls = 0
        self.closed = False

    def inventory(self):
        return {"components": []}

    def observe_and_analyze(self, horizon_seconds=None):
        self.calls += 1
        return {
            "observation": {
                "schema": "PGI-OBSERVATION/1",
                "components": {
                    "journal": {"availability": "AVAILABLE"},
                    "sis": {"availability": "ERROR"},
                    "worker": {"availability": "UNAVAILABLE"},
                },
            },
            "analyses": {"B-1": {"status": "UNKNOWN"}},
            "registered_boundary_count": 1,
            "action": "NONE",
            "execution_permitted": False,
        }

    def close(self):
        self.closed = True
        return True


def test_shadow_sample_is_manual_and_read_only():
    adapter = FakeAdapter()
    session = PGIShadowSession(adapter)
    sample = session.sample()
    assert adapter.calls == 1
    assert sample["mode"] == "SHADOW_READ_ONLY"
    assert sample["unavailable_or_error_components"] == ["sis", "worker"]
    assert sample["analysis_statuses"]["B-1"] == "UNKNOWN"
    assert sample["execution_permitted"] is False
    assert adapter.closed is False


def test_report_does_not_convert_unknown_to_pass():
    session = PGIShadowSession(FakeAdapter())
    session.sample()
    report = session.report()
    assert report["sample_count"] == 1
    assert report["analysis_status_counts"] == {"UNKNOWN": 1}
    assert report["components"]["sis"]["error_samples"] == 1
    assert report["components"]["worker"]["unavailable_samples"] == 1


def test_export_is_explicit_and_contains_report(tmp_path):
    session = PGIShadowSession(FakeAdapter())
    session.sample()
    target = session.export_json(tmp_path / "pgi" / "shadow.json")
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["report"]["sample_count"] == 1
    assert len(payload["samples"]) == 1


def test_closed_session_rejects_sampling_and_export(tmp_path):
    session = PGIShadowSession(FakeAdapter())
    assert session.close() is True
    with pytest.raises(RuntimeError):
        session.sample()
    with pytest.raises(RuntimeError):
        session.export_json(tmp_path / "x.json")


def test_adapter_is_not_closed_unless_explicitly_requested():
    adapter = FakeAdapter()
    session = PGIShadowSession(adapter)
    assert session.close() is True
    assert adapter.closed is False


def test_close_adapter_is_explicit():
    adapter = FakeAdapter()
    session = PGIShadowSession(adapter)
    assert session.close(close_adapter=True) is True
    assert adapter.closed is True


def test_invalid_adapter_rejected():
    with pytest.raises(TypeError):
        PGIShadowSession(object())
