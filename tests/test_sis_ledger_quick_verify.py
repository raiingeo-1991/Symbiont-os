"""SIS AnchorLedger: quick checks between full verifications, still fail-closed.

Before: every append (and every head_anchor) re-verified the whole ledger, so
startup replay of a journal with N events cost O(N^2) - about 50 s for 3000.
"""
import json
import sqlite3
import pytest

from core.sss import sis_anchor_ledger as ledger_module
from core.sss.sis_anchor_ledger import AnchorLedger, IntegrityError


def make(tmp_path, name="l"):
    base = tmp_path / name
    return AnchorLedger(base / "anchors.sqlite3", base / "checkpoint.json", base / "key.bin")


def raw(ledger):
    return sqlite3.connect(str(ledger.database))


def test_appends_and_redeliveries_do_linear_work(tmp_path, monkeypatch):
    # Count hash computations, not seconds (phones are slower; the work must not grow).
    calls = {"n": 0}
    real = AnchorLedger._record_hash

    def counting(sequence, event_id, summary, previous_hash):
        calls["n"] += 1
        return real(sequence, event_id, summary, previous_hash)

    monkeypatch.setattr(AnchorLedger, "_record_hash", staticmethod(counting))
    ledger = make(tmp_path)
    try:
        n = 1500
        for i in range(n):
            ledger.append(f"e{i}", f"summary {i}")
        for i in range(n):                      # startup replay: all idempotent
            ledger.append(f"e{i}", f"summary {i}")
            ledger.head_anchor()
        per_operation = calls["n"] / (3 * n)
        # A full verify per operation cost ~n hashes each (over 1000 here);
        # quick checks plus a full check every 256 quick checks cost ~20.
        assert per_operation < 60, per_operation
        assert ledger.verify() == (True, n)
    finally:
        ledger.close()


def test_forged_checkpoint_is_refused_at_once(tmp_path):
    ledger = make(tmp_path)
    try:
        for i in range(3):
            ledger.append(f"e{i}", "s")
        doc = json.loads(ledger.checkpoint.read_text("utf-8"))
        doc["sequence"] = 2
        ledger.checkpoint.write_text(json.dumps(doc), "utf-8")
        with pytest.raises(IntegrityError):
            ledger.append("e9", "s")
    finally:
        ledger.close()


def test_tampered_head_is_refused_at_once(tmp_path):
    ledger = make(tmp_path)
    try:
        for i in range(3):
            ledger.append(f"e{i}", "s")
        db = raw(ledger)
        db.execute("UPDATE evidence SET summary = 'forged' WHERE sequence = 3")
        db.commit(); db.close()
        with pytest.raises(IntegrityError):
            ledger.head_anchor()
    finally:
        ledger.close()


def test_deleted_row_is_refused_at_once(tmp_path):
    ledger = make(tmp_path)
    try:
        for i in range(4):
            ledger.append(f"e{i}", "s")
        db = raw(ledger)
        db.execute("DELETE FROM evidence WHERE sequence = 2")
        db.commit(); db.close()
        with pytest.raises(IntegrityError):
            ledger.append("e9", "s")
    finally:
        ledger.close()


def test_rows_from_another_instance_are_verified_and_accepted(tmp_path):
    first = make(tmp_path)
    second = AnchorLedger(first.database, first.checkpoint, first.key_file)
    try:
        first.append("a", "s")
        second.append("b", "s")
        first.append("c", "s")
        assert first.verify() == (True, 3)
        assert second.verify() == (True, 3)
    finally:
        first.close(); second.close()


def test_middle_edit_is_caught_by_full_checks(tmp_path):
    ledger = make(tmp_path)
    try:
        for i in range(5):
            ledger.append(f"e{i}", "s")
        db = raw(ledger)
        db.execute("UPDATE evidence SET summary = 'forged' WHERE sequence = 2")
        db.commit(); db.close()
        assert ledger.verify()[0] is False
        with pytest.raises(IntegrityError):
            ledger.entries()              # the SIS cross-check path is always full
        with pytest.raises(IntegrityError):
            ledger.append("e9", "s")      # verify() dropped the tip: full check again
    finally:
        ledger.close()


def test_middle_edit_is_caught_within_the_full_verify_interval(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger_module, "FULL_VERIFY_EVERY", 4)
    ledger = make(tmp_path)
    try:
        for i in range(5):
            ledger.append(f"e{i}", "s")
        db = raw(ledger)
        db.execute("UPDATE evidence SET summary = 'forged' WHERE sequence = 2")
        db.commit(); db.close()
        with pytest.raises(IntegrityError):
            for i in range(10):           # quick checks pass a few times, then a full one fails
                ledger.append(f"x{i}", "s")
    finally:
        ledger.close()
