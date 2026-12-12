import json
import pytest
from pgi.analytic.runtime_interactions import (
    RuntimeInteractionRecorder, trace_interaction, build_runtime_graph
)


def test_records_only_explicitly_observed_edge():
    recorder = RuntimeInteractionRecorder()
    recorder.record(source_component="journal", target_component="memory",
                    operation="append")
    report = recorder.report()
    assert report["observed_event_count"] == 1
    assert report["edges"][0]["evidence_type"] == "RUNTIME_OBSERVED"
    assert "NOT_PROOF" in report["absence_semantics"]


def test_disabled_recorder_does_not_record():
    recorder = RuntimeInteractionRecorder(enabled=False)
    assert recorder.record(source_component="a", target_component="b",
                           operation="call") is None
    assert recorder.snapshot() == ()


def test_decorator_records_success_and_error():
    recorder = RuntimeInteractionRecorder()

    @trace_interaction(recorder, source_component="api", target_component="vault",
                       operation="read")
    def read():
        return 7

    assert read() == 7
    assert recorder.snapshot()[-1].outcome == "SUCCESS"

    @trace_interaction(recorder, source_component="api", target_component="vault",
                       operation="write")
    def fail():
        raise RuntimeError("expected")

    with pytest.raises(RuntimeError):
        fail()
    assert recorder.snapshot()[-1].outcome == "ERROR"


def test_jsonl_persistence_and_graph(tmp_path):
    path = tmp_path / "trace" / "events.jsonl"
    recorder = RuntimeInteractionRecorder(jsonl_path=path)
    recorder.record(source_component="worker", target_component="sis",
                    operation="cross_check")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[0]["source_component"] == "worker"
    graph = build_runtime_graph(recorder.snapshot())
    assert graph["completeness"] == "PARTIAL"
    assert graph["edges"][0]["target"] == "sis"


def test_capacity_is_explicitly_reported():
    recorder = RuntimeInteractionRecorder(max_events=1)
    recorder.record(source_component="a", target_component="b", operation="1")
    recorder.record(source_component="a", target_component="c", operation="2")
    report = recorder.report()
    assert report["dropped_event_count"] == 1
    assert report["status"] == "PARTIAL"
