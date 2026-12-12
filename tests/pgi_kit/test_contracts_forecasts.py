import hashlib
import hmac
import json
from datetime import timedelta

import pytest

from pgi.contracts import (
    ForecastLedger, ForecastLedgerError, MemoryJournalProbe, Threshold, ThresholdSource,
    default_contract, evaluate_report_scenarios,
)
from test_contracts_memory_journal import FakeJournal, FakeVault, T0

W = Threshold(1.0, "seconds", ThresholdSource.POLICY, "test policy")


class FakeSigner:
    def __init__(self, key=b"k"):
        self.key = key

    def sign(self, text):
        return hmac.new(self.key, text.encode(), hashlib.sha256).hexdigest()

    def verify(self, text, signature):
        return hmac.compare_digest(self.sign(text), signature)

    def node_id(self):
        return "node-test"


def at(s):
    return T0 + timedelta(seconds=s)


def run(ledger, v, j, now):
    probe = MemoryJournalProbe(v, j, default_contract(W))
    report = probe.check(now=now)
    new = ledger.record_forecasts(report, evaluate_report_scenarios(report))
    done = ledger.evaluate(probe.check(now=now, include_pass=True))
    return new, done


def outcomes(ledger, reason="PENDING_WITHIN_WINDOW"):
    forecasts, evaluations = ledger.forecasts()
    return {f["scenario"]: evaluations.get(fid, {}).get("outcome", "PENDING")
            for fid, f in forecasts.items() if f["reason"] == reason}


def test_forecast_is_recorded_once_before_outcome(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    ledger = ForecastLedger(tmp_path / "f.jsonl", signer=FakeSigner())
    new, done = run(ledger, v, j, at(0.3))
    assert {f["scenario"] for f in new} == {"A", "B", "C", "D"}
    assert done == []
    again, _ = run(ledger, v, j, at(0.5))
    assert again == []


def test_event_arrival_confirms_a_and_refutes_b(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    ledger = ForecastLedger(tmp_path / "f.jsonl")
    run(ledger, v, j, at(0.3))
    j.event("m", 0.6)
    v.db.execute("UPDATE journal_outbox SET delivered = 1"); v.db.commit()
    run(ledger, v, j, at(2))
    assert outcomes(ledger) == {"A": "CONFIRMED", "B": "NOT_CONFIRMED",
                                "C": "UNVERIFIED", "D": "UNVERIFIED"}


def test_window_expiry_without_event_refutes_a_only(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    ledger = ForecastLedger(tmp_path / "f.jsonl")
    run(ledger, v, j, at(0.3))
    run(ledger, v, j, at(5))
    o = outcomes(ledger)
    assert o["A"] == "NOT_CONFIRMED"
    assert o["B"] == o["C"] == o["D"] == "PENDING"
    # The new situation (overdue) gets its own forecast set, still open.
    assert set(outcomes(ledger, "DELIVERY_OVERDUE").values()) == {"PENDING"}


def test_pre_contract_records_are_not_forecast(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("old", -100, receipt=False)
    v.memory("m", 0); j.event("m", 0.01)
    ledger = ForecastLedger(tmp_path / "f.jsonl")
    new, _ = run(ledger, v, j, at(10))
    assert new == []


def test_no_forecasts_when_journal_is_damaged(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=True)
    j.valid = False
    ledger = ForecastLedger(tmp_path / "f.jsonl")
    assert run(ledger, v, j, at(10)) == ([], [])
    assert not (tmp_path / "f.jsonl").exists()


def test_signed_entries_verify_and_wrong_key_is_detected(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    path = tmp_path / "f.jsonl"
    run(ForecastLedger(path, signer=FakeSigner()), v, j, at(0.3))
    good = ForecastLedger(path, signer=FakeSigner()).verify()
    assert good["valid"] and good["signed"] == 4 and good["unsigned"] == 0
    bad = ForecastLedger(path, signer=FakeSigner(b"other")).verify()
    assert not bad["valid"] and bad["signature_failures"] == 4


def test_without_signer_entries_are_marked_unsigned(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    ledger = ForecastLedger(tmp_path / "f.jsonl")
    run(ledger, v, j, at(0.3))
    state = ledger.verify()
    assert state["valid"] and state["unsigned"] == 4 and state["signatures_checked"] is False


def test_tampered_ledger_refuses_writes_and_summary(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    path = tmp_path / "f.jsonl"
    ledger = ForecastLedger(path)
    run(ledger, v, j, at(0.3))
    lines = path.read_text(encoding="utf-8").splitlines()
    entry = json.loads(lines[0]); entry["payload"]["assessment"] = "SUPPORTED_LATER"
    lines[0] = json.dumps(entry, ensure_ascii=False)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert ledger.verify()["valid"] is False
    assert ledger.summary()["status"] == "UNKNOWN"
    v.memory("m2", 1, delivered=False)
    with pytest.raises(ForecastLedgerError):
        run(ledger, v, j, at(1.2))


def test_ledger_is_append_only(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    path = tmp_path / "f.jsonl"
    ledger = ForecastLedger(path)
    run(ledger, v, j, at(0.3))
    first = path.read_text(encoding="utf-8")
    run(ledger, v, j, at(5))
    assert path.read_text(encoding="utf-8").startswith(first)


def test_summary_reports_calibration_by_assessment(tmp_path):
    v, j = FakeVault(), FakeJournal()
    v.memory("m", 0, delivered=False)
    ledger = ForecastLedger(tmp_path / "f.jsonl")
    run(ledger, v, j, at(0.3))
    j.event("m", 0.6)
    run(ledger, v, j, at(2))
    s = ledger.summary()
    assert s["forecasts"] == 4 and s["evaluated"] == 4 and s["pending"] == 0
    a = [row for row in s["calibration"] if row["scenario"] == "A"][0]
    assert a["assessment"] == "SUPPORTED" and a["confirmed_share"] == 1.0
