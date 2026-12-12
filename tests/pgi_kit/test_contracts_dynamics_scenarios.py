from datetime import datetime, timedelta, timezone

import pytest

from pgi.contracts import (
    MemoryJournalProbe, Threshold, ThresholdSource, default_contract,
    evaluate_report_scenarios, gradient,
)
from test_contracts_memory_journal import FakeJournal, FakeVault, T0, iso

W = Threshold(1.0, "seconds", ThresholdSource.POLICY, "test policy")


def at(s):
    return T0 + timedelta(seconds=s)


# ---------- gradient ----------

def test_gradient_matches_specification_example():
    # 0.2 -> 0.4 in one second gives 0.2 units per second.
    g = gradient([(iso(0), 0.2), (iso(1), 0.4)], metric="d", unit="u")
    assert g["status"] == "AVAILABLE"
    assert g["latest_velocity"] == pytest.approx(0.2)
    assert g["acceleration_status"] == "UNKNOWN_NEED_THREE_OBSERVATIONS"


def test_gradient_uses_uneven_intervals_explicitly():
    g = gradient([(iso(0), 0.0), (iso(1), 1.0), (iso(5), 2.0)], metric="d", unit="u")
    assert g["latest_velocity"] == pytest.approx(0.25)
    # v1 = 1.0 at midpoint 0.5 s, v2 = 0.25 at midpoint 3 s -> a = -0.75 / 2.5
    assert g["latest_acceleration"] == pytest.approx(-0.3)


def test_gradient_skips_missing_values_instead_of_zero():
    g = gradient([(iso(0), 0.1), (iso(1), None), ("bad", 5), (iso(2), 0.3)], metric="d", unit="u")
    assert g["observations"] == 2
    assert g["skipped_invalid"] == 2
    assert g["latest_velocity"] == pytest.approx(0.1)


def test_gradient_reports_largest_jump_not_hidden():
    g = gradient([(iso(0), 0.01), (iso(10), 0.01), (iso(20), 0.9), (iso(30), 0.02)],
                 metric="d", unit="u")
    assert g["largest_jump"]["delta"] == pytest.approx(0.89)


def test_gradient_with_one_point_is_unknown():
    assert gradient([(iso(0), 1.0)], metric="d", unit="u")["status"] == "UNKNOWN"


def test_probe_delay_series_is_ordered_and_single_metric():
    v, j = FakeVault(), FakeJournal()
    v.memory("b", 5); j.event("b", 5.03)
    v.memory("a", 0); j.event("a", 0.01)
    v.memory("c", 9, delivered=False)
    series = MemoryJournalProbe(v, j).delay_series()
    assert [round(d, 3) for _, d in series] == [0.01, 0.03]


# ---------- scenarios ----------

def scen(report, record_id):
    for item in evaluate_report_scenarios(report):
        if item["record_id"] == record_id:
            return {s["scenario"]: s for s in item["scenarios"]}
    return None


def check(v, j, now):
    return MemoryJournalProbe(v, j, default_contract(W)).check(now=now)


def test_pending_within_window_supports_a_and_weakens_b():
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    s = scen(check(v, j, at(0.4)), "m")
    assert s["A"]["assessment"] == "SUPPORTED"
    assert s["A"]["horizon_seconds"] == pytest.approx(0.6)
    assert s["B"]["assessment"] == "WEAKENED"
    assert s["C"]["assessment"] == "WEAKENED"


def test_acknowledged_missing_supports_b_and_c_weakens_a():
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=True)
    s = scen(check(v, j, at(10)), "m")
    assert s["A"]["assessment"] == "WEAKENED"
    assert s["B"]["assessment"] == "SUPPORTED"
    assert s["C"]["assessment"] == "SUPPORTED"


def test_overdue_with_delivery_error_supports_d():
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    v.journal_outbox_status = lambda: {"pending": 1, "last_error": "OSError: disk"}
    s = scen(check(v, j, at(5)), "m")
    assert s["A"]["assessment"] == "WEAKENED"
    assert s["D"]["assessment"] == "SUPPORTED"


def test_pre_contract_record_keeps_b_c_d_open():
    v, j = FakeVault(), FakeJournal()
    v.memory("old", -100, receipt=False)
    v.memory("m", 0); j.event("m", 0.01)
    r = check(v, j, at(10))
    s = scen(r, "old")
    assert s["A"]["assessment"] == "WEAKENED"
    assert {s[k]["assessment"] for k in "BCD"} == {"OPEN"}
    note = [x for x in evaluate_report_scenarios(r) if x["record_id"] == "old"][0]["note"]
    assert "до появления квитанций" in note


def test_scenarios_never_estimate_probability_or_act():
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=True)
    for item in evaluate_report_scenarios(check(v, j, at(10))):
        assert item["action"] == "NONE"
        assert {s["probability"] for s in item["scenarios"]} == {"NOT_ESTIMATED"}


def test_no_scenarios_for_delivered_records():
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0); j.event("m", 2.0)  # late but delivered
    assert evaluate_report_scenarios(check(v, j, at(10))) == []
