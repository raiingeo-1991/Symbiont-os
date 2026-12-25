import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from pgi.contracts import (
    MemoryJournalProbe, Threshold, ThresholdSource, TransitionStatus,
    baseline_threshold, default_contract, normalized_excess,
)

T0 = datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc)


def iso(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat()


class FakeVault:
    def __init__(self):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE memories (memory_id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
            CREATE TABLE journal_outbox (outbox_id TEXT PRIMARY KEY, event_type TEXT NOT NULL,
                payload TEXT NOT NULL, created_at TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0);
        """)

    def memory(self, mid, t, receipt=True, delivered=True, outbox_id=None):
        self.db.execute("INSERT INTO memories VALUES (?, ?)", (mid, iso(t)))
        if receipt:
            self.db.execute(
                "INSERT INTO journal_outbox VALUES (?, 'memory.created', ?, ?, ?)",
                (outbox_id or mid, json.dumps({"memory_id": mid}), iso(t), int(delivered)))
        self.db.commit()

    def journal_outbox_status(self):
        row = self.db.execute("SELECT COUNT(*) FROM journal_outbox WHERE delivered = 0").fetchone()
        return {"pending": row[0], "last_error": None}


class FakeJournal:
    def __init__(self):
        self.events = []
        self.valid = True
        self.appended = False

    def event(self, mid, t, n=None):
        self.events.append({"event_id": n or f"ev-{len(self.events)}", "time": iso(t),
                            "type": "memory.created", "payload": {"memory_id": mid}})

    def verify(self):
        return (self.valid, len(self.events) if self.valid else 0)

    def all_events(self):
        if not self.valid:
            raise ValueError("corrupt")
        return list(self.events)

    def append(self, *a):
        self.appended = True
        raise AssertionError("probe must never append")


def window(seconds=1.0):
    return Threshold(seconds, "seconds", ThresholdSource.POLICY, "test policy")


def probe(vault, journal, w=window()):
    return MemoryJournalProbe(vault, journal, default_contract(w))


def by_id(report):
    return {f["record_id"]: f for f in report["findings"]}


# ---------- thresholds ----------

def test_threshold_requires_declared_source():
    with pytest.raises(ValueError):
        Threshold(1.0, "seconds", "BASELINE", "x")
    with pytest.raises(ValueError):
        Threshold(1.0, "seconds", ThresholdSource.BASELINE, "")
    with pytest.raises(ValueError):
        Threshold(0, "seconds", ThresholdSource.POLICY, "x")
    with pytest.raises(ValueError):
        Threshold(1.0, "", ThresholdSource.POLICY, "x")


def test_normalized_excess_matches_specification_example():
    limit = Threshold(100, "ms", ThresholdSource.TEST, "spec example")
    assert normalized_excess(150, limit) == pytest.approx(0.5)
    assert normalized_excess(80, limit) == 0.0


def test_baseline_requires_measured_samples_and_records_origin():
    with pytest.raises(ValueError):
        baseline_threshold([0.01, 0.02], unit="seconds", multiplier=10)
    t = baseline_threshold([0.01, 0.02, 0.03, 0.04, 0.05], unit="seconds", multiplier=10)
    assert t.source is ThresholdSource.BASELINE
    assert t.value == pytest.approx(0.5)
    assert "n=5" in t.source_ref


# ---------- transition contract ----------

def test_delivered_within_window_passes():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0); j.event("m1", 0.02)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10), include_pass=True)
    assert r["status"] == "PASS"
    f = by_id(r)["m1"]
    assert f["reason"] == "DELIVERED_WITHIN_WINDOW"
    assert f["deviation"]["delivery_delay_excess"] == 0.0


def test_late_delivery_is_deviation_with_normalized_excess():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0); j.event("m1", 1.5)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    f = by_id(r)["m1"]
    assert f["status"] == "DEVIATION" and f["reason"] == "DELIVERED_LATE"
    assert f["deviation"]["delivery_delay_excess"] == pytest.approx(0.5)


def test_pending_inside_window_is_delayed_not_lost():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, delivered=False)
    r = probe(v, j).check(now=T0 + timedelta(seconds=0.5))
    assert by_id(r)["m1"]["status"] == "DELAYED"
    assert r["status"] == "DELAYED"


def test_pending_after_window_is_deviation_not_violation():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, delivered=False)
    r = probe(v, j).check(now=T0 + timedelta(seconds=3))
    f = by_id(r)["m1"]
    assert f["status"] == "DEVIATION" and f["reason"] == "DELIVERY_OVERDUE"
    assert f["deviation"]["delivery_delay_excess"] == pytest.approx(2.0)


def test_acknowledged_receipt_without_event_is_violation():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, delivered=True)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert by_id(r)["m1"]["reason"] == "ACKNOWLEDGED_BUT_EVENT_MISSING"
    assert r["status"] == "VIOLATION"


def test_event_present_but_ack_pending_is_delayed():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, delivered=False); j.event("m1", 0.01)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert by_id(r)["m1"]["reason"] == "EVENT_PRESENT_ACK_PENDING"


def test_corrupt_journal_gives_unknown_never_violation():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, delivered=True)
    j.valid = False
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert r["status"] == "UNKNOWN" and r["reason"] == "JOURNAL_INTEGRITY_FAILED"
    assert r["findings"] == []


def test_records_older_than_contract_are_not_violations():
    v, j = FakeVault(), FakeJournal()
    v.memory("old-with-event", -100, receipt=False); j.event("old-with-event", -100)
    v.memory("old-without-event", -50, receipt=False)
    v.memory("m1", 0); j.event("m1", 0.01)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10), include_pass=True)
    f = by_id(r)
    assert f["old-with-event"]["status"] == "NOT_APPLICABLE"
    assert f["old-without-event"]["status"] == "UNKNOWN"
    assert f["old-without-event"]["reason"] == "PRE_CONTRACT_RECORD_EVENT_MISSING"
    assert r["status"] == "UNKNOWN"


def test_record_after_contract_start_without_receipt_is_suspected():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0); j.event("m1", 0.01)
    v.memory("m2", 5, receipt=False)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert by_id(r)["m2"]["reason"] == "RECORD_BYPASSED_OUTBOX_EVENT_MISSING"
    assert by_id(r)["m2"]["status"] == "SUSPECTED"


def test_event_without_record_is_suspected():
    v, j = FakeVault(), FakeJournal()
    j.event("ghost", 1)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert by_id(r)["ghost"]["reason"] == "EVENT_WITHOUT_RECORD"


def test_duplicate_events_are_deviation():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0); j.event("m1", 0.01); j.event("m1", 0.02)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert by_id(r)["m1"]["reason"] == "DUPLICATE_EVENTS"


def test_import_receipt_correlates_by_payload_memory_id():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, outbox_id="memory-import-abc"); j.event("m1", 0.01)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10), include_pass=True)
    assert by_id(r)["m1"]["status"] == "PASS"
    assert by_id(r)["m1"]["evidence"]["outbox_id"] == "memory-import-abc"


def test_without_threshold_timing_is_not_judged():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0); j.event("m1", 50)
    v.memory("m2", 1, delivered=False)
    r = probe(v, j, w=None).check(now=T0 + timedelta(seconds=100), include_pass=True)
    assert by_id(r)["m1"]["reason"] == "DELIVERED_TIMING_NOT_JUDGED_NO_THRESHOLD"
    assert by_id(r)["m2"]["status"] == "UNKNOWN"


def test_invalid_timestamp_is_unknown():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0)
    j.events.append({"event_id": "e", "time": "not-a-time", "type": "memory.created",
                     "payload": {"memory_id": "m1"}})
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert by_id(r)["m1"]["reason"] == "INVALID_EVENT_TIMESTAMP"


def test_source_read_failure_is_unknown():
    class Broken:
        lock = threading.RLock()
        db = None
    r = MemoryJournalProbe(Broken(), FakeJournal()).check()
    assert r["status"] == "UNKNOWN" and r["reason"] == "SOURCE_READ_FAILED"


def test_probe_is_read_only():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0); j.event("m1", 0.01)
    v.memory("m2", 1, delivered=False)
    before = v.db.total_changes
    snapshot = list(v.db.execute("SELECT * FROM journal_outbox ORDER BY outbox_id"))
    p = probe(v, j)
    p.check(now=T0 + timedelta(seconds=10))
    p.observed_delays()
    assert v.db.total_changes == before
    assert list(v.db.execute("SELECT * FROM journal_outbox ORDER BY outbox_id")) == snapshot
    assert j.appended is False


def test_report_never_requests_action_and_names_threshold_source():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0, delivered=True)
    r = probe(v, j).check(now=T0 + timedelta(seconds=10))
    assert r["action"] == "NONE"
    assert r["contract"]["delivery_window"]["source"] == "POLICY"
    assert r["contract"]["delivery_window"]["source_ref"] == "test policy"


def test_observed_delays_feed_a_baseline():
    v, j = FakeVault(), FakeJournal()
    for i, d in enumerate([0.01, 0.02, 0.03, 0.04, 0.05]):
        v.memory(f"m{i}", i); j.event(f"m{i}", i + d)
    delays = probe(v, j, w=None).observed_delays()
    t = baseline_threshold(delays, unit="seconds", multiplier=10)
    assert t.value == pytest.approx(0.5)

def test_duplicate_receipts_are_reported_without_selecting_one():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0)

    v.db.execute(
        "INSERT INTO journal_outbox VALUES (?, 'memory.created', ?, ?, ?)",
        (
            "receipt-2",
            json.dumps({"memory_id": "m1"}),
            iso(0.01),
            0,
        ),
    )
    v.db.commit()
    j.event("m1", 0.02)

    before = v.db.total_changes
    r = probe(v, j).check(now=T0 + timedelta(seconds=10), include_pass=True)
    f = by_id(r)["m1"]

    assert f["status"] == "DEVIATION"
    assert f["reason"] == "DUPLICATE_RECEIPTS"
    assert sorted(f["evidence"]["outbox_ids"]) == ["m1", "receipt-2"]
    assert f["acknowledged"] is False
    assert f["acknowledged_receipts"] == 1
    assert f["pending_receipts"] == 1
    assert r["receipts_checked"] == 2
    assert r["delay_summary"]["samples"] == 0
    assert r["action"] == "NONE"
    assert f["event_count"] == 1
    assert v.db.total_changes == before
    assert j.appended is False


def test_duplicate_receipts_still_establish_contract_start():
    v, j = FakeVault(), FakeJournal()
    v.memory("m1", 0)
    v.db.execute(
        "INSERT INTO journal_outbox VALUES (?, 'memory.created', ?, ?, ?)",
        ("receipt-2", json.dumps({"memory_id": "m1"}), iso(0.01), 1),
    )
    v.db.commit()
    v.memory("m2", 5, receipt=False)

    r = probe(v, j).check(now=T0 + timedelta(seconds=10), include_pass=True)
    findings = by_id(r)

    assert r["contract_start"] == iso(0)
    assert findings["m1"]["reason"] == "DUPLICATE_RECEIPTS"
    assert findings["m2"]["reason"] == "RECORD_BYPASSED_OUTBOX_EVENT_MISSING"
    assert findings["m2"]["status"] == "SUSPECTED"
