import json
from datetime import date, timedelta

import pytest

from core.event_journal import EventJournal
from core.income_ledger import (
    IncomeLedger,
    IncomeLedgerError,
    IncomeLedgerStateError,
    format_amount,
    parse_amount,
)


def make(tmp_path, journal=None):
    return IncomeLedger(tmp_path / "income.json", journal)


def record(ledger, cents=400, ref="pay-1", day="2026-12-12", **kw):
    return ledger.record_income(cents, "USD", ref, confirmed_by_owner=True,
                                received_on=day, **kw)


# ------------------------------------------------------------ amounts

@pytest.mark.parametrize("text,cents", [("4", 400), ("4.5", 450), ("4,50", 450), ("0.01", 1)])
def test_parse_amount_gives_integer_cents(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize("text", ["", "abc", "-4", "0", "4.555", "nan", "inf", None, True])
def test_parse_amount_rejects_bad_input(text):
    with pytest.raises(IncomeLedgerError):
        parse_amount(text)


def test_format_amount():
    assert format_amount(450, "USD") == "4.50 USD"
    assert format_amount(5, "PLN") == "0.05 PLN"


# ------------------------------------------------------------ owner rule

def test_income_requires_owner_confirmation(tmp_path):
    ledger = make(tmp_path)
    with pytest.raises(IncomeLedgerError):
        ledger.record_income(400, "USD", "pay-1")
    with pytest.raises(IncomeLedgerError):
        ledger.record_income(400, "USD", "pay-1", confirmed_by_owner="yes")
    assert ledger.list_entries() == []
    assert not (tmp_path / "income.json").exists()


@pytest.mark.parametrize("cents", [0, -1, 4.0, True, "400"])
def test_amount_must_be_positive_int_cents(tmp_path, cents):
    with pytest.raises(IncomeLedgerError):
        record(make(tmp_path), cents=cents)


@pytest.mark.parametrize("currency", ["US", "usdd", "4$", "", None])
def test_currency_must_be_three_letters(tmp_path, currency):
    with pytest.raises(IncomeLedgerError):
        make(tmp_path).record_income(400, currency, "p", confirmed_by_owner=True)


def test_currency_is_normalised(tmp_path):
    entry = make(tmp_path).record_income(400, " pln ", "p", confirmed_by_owner=True)
    assert entry["currency"] == "PLN"


# ------------------------------------------------------------ replay protection

def test_same_payment_twice_is_recorded_once(tmp_path):
    ledger = make(tmp_path)
    first = record(ledger)
    second = record(ledger)
    assert first["entry_id"] == second["entry_id"]
    assert len(ledger.list_entries()) == 1
    assert ledger.total("USD") == 400


def test_same_payment_ref_with_other_amount_is_rejected(tmp_path):
    ledger = make(tmp_path)
    record(ledger, cents=400)
    with pytest.raises(IncomeLedgerError):
        record(ledger, cents=900)
    assert ledger.total("USD") == 400


# ------------------------------------------------------------ persistence

def test_entries_survive_restart(tmp_path):
    record(make(tmp_path), work_id="work-7", note="перевод резюме ka→pl")
    reopened = make(tmp_path)
    [entry] = reopened.list_entries()
    assert entry["amount_cents"] == 400
    assert entry["work_id"] == "work-7"
    # повтор после перезапуска тоже не задваивает
    record(reopened, work_id="work-7")
    assert reopened.total("USD") == 400


def test_corrupt_file_is_detected(tmp_path):
    (tmp_path / "income.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(IncomeLedgerStateError):
        make(tmp_path)


def test_tampered_entry_without_owner_is_detected(tmp_path):
    record(make(tmp_path))
    path = tmp_path / "income.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["entries"][0]["confirmed_by"] = "network"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(IncomeLedgerStateError):
        make(tmp_path)


def test_float_amount_in_file_is_detected(tmp_path):
    record(make(tmp_path))
    path = tmp_path / "income.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["entries"][0]["amount_cents"] = 4.5
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(IncomeLedgerStateError):
        make(tmp_path)


def test_failed_save_rolls_back_memory(tmp_path, monkeypatch):
    ledger = make(tmp_path)

    def boom():
        raise OSError("disk full")

    monkeypatch.setattr(ledger, "_save", boom)
    with pytest.raises(OSError):
        record(ledger)
    assert ledger.list_entries() == []
    monkeypatch.undo()
    record(ledger)  # тот же платёж можно записать после сбоя
    assert ledger.total("USD") == 400


# ------------------------------------------------------------ journal

def test_income_goes_to_event_journal_without_note(tmp_path):
    journal = EventJournal(tmp_path / "journal.jsonl")
    record(make(tmp_path, journal), note="личная заметка")
    events = [e for e in journal.all_events() if e["type"] == "income.recorded"]
    assert len(events) == 1
    assert events[0]["payload"]["amount_cents"] == 400
    assert "note" not in events[0]["payload"]
    assert journal.verify()[0]


def test_journal_failure_does_not_lose_income(tmp_path):
    class BrokenJournal:
        def append(self, *a):
            raise RuntimeError("journal down")

    ledger = make(tmp_path, BrokenJournal())
    record(ledger)
    assert ledger.total("USD") == 400
    assert "journal down" in ledger.status()["last_journal_error"]


# ------------------------------------------------------------ totals & threshold

def test_daily_totals_and_currencies_do_not_mix(tmp_path):
    ledger = make(tmp_path)
    record(ledger, 300, "a", "2026-12-01")
    record(ledger, 200, "b", "2026-12-01")
    ledger.record_income(1000, "PLN", "c", confirmed_by_owner=True, received_on="2026-12-01")
    assert ledger.daily_totals("USD") == {"2026-12-01": 500}
    assert ledger.daily_totals("PLN") == {"2026-12-01": 1000}
    assert ledger.total("USD", start="2026-12-02") == 0


def fill(ledger, start, cents_per_day):
    for i, cents in enumerate(cents_per_day):
        if cents:
            day = (date.fromisoformat(start) + timedelta(days=i)).isoformat()
            record(ledger, cents, f"p{i}", day)


def test_threshold_passed_after_two_weeks_of_average_4_usd(tmp_path):
    ledger = make(tmp_path)
    # неровный доход: в одни дни 0, в другие больше — среднее ровно 4 $
    fill(ledger, "2026-12-01", [800, 0] * 7)
    status = ledger.threshold_status(400, "USD", today="2026-12-14")
    assert status["enough_history"]
    assert status["average_cents"] == 400
    assert status["passed"]
    assert status["days_meeting_threshold"] == 7


def test_threshold_not_passed_with_short_history(tmp_path):
    ledger = make(tmp_path)
    fill(ledger, "2026-12-10", [2000] * 5)  # много денег, но только 5 дней
    status = ledger.threshold_status(400, "USD", today="2026-12-14")
    assert not status["enough_history"]
    assert not status["passed"]


def test_threshold_not_passed_below_average(tmp_path):
    ledger = make(tmp_path)
    fill(ledger, "2026-12-01", [399] * 14)
    status = ledger.threshold_status(400, "USD", today="2026-12-14")
    assert status["enough_history"]
    assert not status["passed"]


def test_threshold_empty_ledger(tmp_path):
    status = make(tmp_path).threshold_status(400, "USD", today="2026-12-14")
    assert status["window_total_cents"] == 0
    assert not status["passed"]


# ------------------------------------------------------------ saved threshold

def test_default_threshold_is_stage1_goal(tmp_path):
    ledger = make(tmp_path)
    assert ledger.threshold == {"cents": 400, "currency": "USD", "days": 14}
    assert ledger.threshold_status(today="2026-12-14")["threshold_cents"] == 400


def test_set_threshold_persists_and_is_used_by_default(tmp_path):
    ledger = make(tmp_path)
    ledger.set_threshold(1600, "pln", 7)
    reopened = make(tmp_path)
    assert reopened.threshold == {"cents": 1600, "currency": "PLN", "days": 7}
    status = reopened.threshold_status(today="2026-12-14")
    assert (status["currency"], status["days"], status["threshold_cents"]) == ("PLN", 7, 1600)


@pytest.mark.parametrize("cents,currency,days", [(0, "USD", 14), (400, "XX", 14), (400, "USD", 0), (400, "USD", True)])
def test_bad_threshold_is_rejected(tmp_path, cents, currency, days):
    ledger = make(tmp_path)
    with pytest.raises(IncomeLedgerError):
        ledger.set_threshold(cents, currency, days)
    assert ledger.threshold["cents"] == 400


def test_corrupt_threshold_in_file_is_detected(tmp_path):
    make(tmp_path).set_threshold(500, "USD")
    path = tmp_path / "income.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["threshold"]["cents"] = 4.5
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(IncomeLedgerStateError):
        make(tmp_path)


def test_old_file_without_threshold_loads_with_default(tmp_path):
    (tmp_path / "income.json").write_text('{"schema": 1, "entries": []}', encoding="utf-8")
    assert make(tmp_path).threshold["cents"] == 400
