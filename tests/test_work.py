import json

import pytest

from core.event_journal import EventJournal
from core.income_ledger import IncomeLedger
from core.work import (
    WorkBoard, WorkError, WorkStateError, sha256_bytes,
    CREATED, IN_PROGRESS, RESULT_READY, VERIFIED, DELIVERED, PAID, REJECTED, CANCELLED, FROZEN,
)

CLIENT_TEXT = "Gamarjoba! Секретный текст клиента: паспорт 1234"
RESULT_TEXT = "Dzień dobry! Перевод готов"


def board(tmp_path, journal=None):
    return WorkBoard(tmp_path / "work.json", journal, tmp_path / "work_private")


def full_cycle_until_verified(b, price=(2000, "PLN")):
    w = b.create("translation", CLIENT_TEXT, price_cents=price[0], currency=price[1])
    b.start(w["work_id"])
    w = b.submit_result(w["work_id"], RESULT_TEXT)
    return b.verify(w["work_id"], confirmed_by_owner=True, seen_sha256=w["proof"]["result_sha256"])


# ------------------------------------------------------------ create

def test_create_keeps_client_text_only_in_private_folder(tmp_path):
    journal = EventJournal(tmp_path / "journal.jsonl")
    b = board(tmp_path, journal)
    w = b.create("translation", CLIENT_TEXT, price_cents=2000, currency="pln", title="CV ka→pl")
    assert w["status"] == CREATED
    assert w["price"] == {"cents": 2000, "currency": "PLN"}
    assert w["input"]["sha256"] == sha256_bytes(CLIENT_TEXT.encode())
    assert b.read_input(w["work_id"]).decode() == CLIENT_TEXT
    assert "паспорт" not in (tmp_path / "work.json").read_text(encoding="utf-8")
    assert "паспорт" not in (tmp_path / "journal.jsonl").read_text(encoding="utf-8")
    assert w["work_id"].startswith("w") and len(w["work_id"]) == 7


def test_create_from_file(tmp_path):
    src = tmp_path / "order.txt"
    src.write_text(CLIENT_TEXT, encoding="utf-8")
    w = board(tmp_path).create("translation", src)
    assert w["input"]["bytes"] == len(CLIENT_TEXT.encode())
    assert w["price"] is None


def test_unapproved_kind_is_refused_until_owner_approves(tmp_path):
    b = board(tmp_path)
    with pytest.raises(WorkError):
        b.create("table_analysis", "a;b")
    b.approve_kind("table_analysis")
    assert b.create("table_analysis", "a;b")["kind"] == "table_analysis"
    assert "table_analysis" in board(tmp_path).kinds  # переживает перезапуск


@pytest.mark.parametrize("kwargs", [
    {"mode": "within_rules"},                                   # no approved rules
    {"mode": "within_rules", "rules_fingerprint": "not-a-hash"},
    {"mode": "autopilot"}, {"origin": "peer"},
    {"price_cents": 0, "currency": "PLN"}, {"price_cents": 20.5, "currency": "PLN"},
    {"price_cents": 2000, "currency": "zl"},
])
def test_create_rejects_what_is_not_allowed(tmp_path, kwargs):
    with pytest.raises(WorkError):
        board(tmp_path).create("translation", "text", **kwargs)


@pytest.mark.parametrize("data", ["", "   ", b""])
def test_empty_input_is_refused(tmp_path, data):
    with pytest.raises(WorkError):
        board(tmp_path).create("translation", data)


def test_too_big_input_is_refused(tmp_path):
    with pytest.raises(WorkError):
        board(tmp_path).create("translation", b"x" * 1_000_001)


# ------------------------------------------------------------ lifecycle

def test_full_cycle_to_paid_links_income(tmp_path):
    b = board(tmp_path)
    ledger = IncomeLedger(tmp_path / "income.json")
    w = full_cycle_until_verified(b)
    assert w["status"] == VERIFIED and w["verified_by"] == "owner"
    b.deliver(w["work_id"])
    ledger.record_income(2000, "PLN", "blik-77", confirmed_by_owner=True, work_id=w["work_id"])
    w = b.mark_paid(w["work_id"], "blik-77", ledger)
    assert w["status"] == PAID
    assert [h["status"] for h in w["history"]] == [
        CREATED, IN_PROGRESS, RESULT_READY, VERIFIED, DELIVERED, PAID]
    assert b.list() == []                     # оплаченная — не в активном списке
    assert len(b.list(include_finished=True)) == 1


def test_cannot_skip_verification(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    b.start(w["work_id"])
    b.submit_result(w["work_id"], RESULT_TEXT)
    with pytest.raises(WorkError):
        b.deliver(w["work_id"])


def test_cannot_submit_result_before_start(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    with pytest.raises(WorkError):
        b.submit_result(w["work_id"], RESULT_TEXT)
    assert b.get(w["work_id"])["status"] == CREATED


def test_verify_needs_owner(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    b.start(w["work_id"])
    w = b.submit_result(w["work_id"], RESULT_TEXT)
    with pytest.raises(WorkError):
        b.verify(w["work_id"], seen_sha256=w["proof"]["result_sha256"])
    assert b.get(w["work_id"])["status"] == RESULT_READY


def test_verify_refuses_if_result_changed_after_owner_looked(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    b.start(w["work_id"])
    seen = b.submit_result(w["work_id"], RESULT_TEXT)["proof"]["result_sha256"]
    b.submit_result(w["work_id"], "другой результат")
    with pytest.raises(WorkError):
        b.verify(w["work_id"], confirmed_by_owner=True, seen_sha256=seen)


def test_verify_refuses_if_result_file_was_tampered(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    b.start(w["work_id"])
    seen = b.submit_result(w["work_id"], RESULT_TEXT)["proof"]["result_sha256"]
    b.private_path(w["work_id"], "result").write_text("подмена", encoding="utf-8")
    with pytest.raises(WorkError):
        b.verify(w["work_id"], confirmed_by_owner=True, seen_sha256=seen)


def test_reject_then_rework(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    b.start(w["work_id"])
    b.submit_result(w["work_id"], RESULT_TEXT)
    w = b.reject(w["work_id"], "ошибка в дате")
    assert w["status"] == REJECTED and w["reject_reasons"][0]["reason"] == "ошибка в дате"
    b.start(w["work_id"])
    w = b.submit_result(w["work_id"], RESULT_TEXT + " (исправлено)")
    w = b.verify(w["work_id"], confirmed_by_owner=True, seen_sha256=w["proof"]["result_sha256"])
    assert w["status"] == VERIFIED


def test_paid_needs_matching_income_entry(tmp_path):
    b = board(tmp_path)
    ledger = IncomeLedger(tmp_path / "income.json")
    w = full_cycle_until_verified(b)
    b.deliver(w["work_id"])
    with pytest.raises(WorkError):
        b.mark_paid(w["work_id"], "nope", ledger)
    ledger.record_income(2000, "PLN", "other", confirmed_by_owner=True, work_id="w000000")
    with pytest.raises(WorkError):
        b.mark_paid(w["work_id"], "other", ledger)
    assert b.get(w["work_id"])["status"] == DELIVERED


def test_cancel_and_freeze(tmp_path):
    b = board(tmp_path)
    a = b.create("translation", CLIENT_TEXT)
    c = b.create("translation", CLIENT_TEXT)
    assert b.cancel(a["work_id"], "клиент передумал")["status"] == CANCELLED
    assert b.freeze(c["work_id"], "сбой")["status"] == FROZEN
    with pytest.raises(WorkError):
        b.start(c["work_id"])
    with pytest.raises(WorkError):
        b.cancel(a["work_id"])


def test_unknown_work(tmp_path):
    with pytest.raises(WorkError):
        board(tmp_path).start("w123456")


# ------------------------------------------------------------ private data

def test_purge_only_finished_and_keeps_hashes(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    with pytest.raises(WorkError):
        b.purge_private(w["work_id"])
    b.cancel(w["work_id"])
    w = b.purge_private(w["work_id"])
    assert w["input"]["sha256"] and w["input"]["purged_at"]
    assert not (tmp_path / "work_private" / w["work_id"]).exists()
    with pytest.raises(WorkError):
        b.read_input(w["work_id"])


# ------------------------------------------------------------ persistence

def test_state_survives_restart(tmp_path):
    w = full_cycle_until_verified(board(tmp_path))
    again = board(tmp_path)
    assert again.get(w["work_id"])["status"] == VERIFIED
    assert again.read_result(w["work_id"]).decode() == RESULT_TEXT


def test_forged_verified_status_is_detected(tmp_path):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)
    path = tmp_path / "work.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["works"][w["work_id"]]["status"] = "verified"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkStateError):
        board(tmp_path)


def test_corrupt_state_is_detected(tmp_path):
    (tmp_path / "work.json").write_text("{", encoding="utf-8")
    with pytest.raises(WorkStateError):
        board(tmp_path)


def test_failed_save_rolls_back_status(tmp_path, monkeypatch):
    b = board(tmp_path)
    w = b.create("translation", CLIENT_TEXT)

    def boom():
        raise OSError("disk full")

    monkeypatch.setattr(b, "_save", boom)
    with pytest.raises(OSError):
        b.start(w["work_id"])
    assert b.get(w["work_id"])["status"] == CREATED
    monkeypatch.undo()
    assert b.start(w["work_id"])["status"] == IN_PROGRESS


def test_failed_create_leaves_no_files(tmp_path, monkeypatch):
    b = board(tmp_path)
    monkeypatch.setattr(b, "_save", lambda: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        b.create("translation", CLIENT_TEXT)
    assert b.works == {}
    assert list((tmp_path / "work_private").iterdir()) == []


def test_journal_has_statuses_but_no_texts(tmp_path):
    journal = EventJournal(tmp_path / "journal.jsonl")
    full_cycle_until_verified(board(tmp_path, journal))
    types = [e["type"] for e in journal.all_events()]
    assert types.count("work.status") == 3 and "work.created" in types
    raw = (tmp_path / "journal.jsonl").read_text(encoding="utf-8")
    assert "Перевод готов" not in raw and "паспорт" not in raw
    assert journal.verify()[0]
