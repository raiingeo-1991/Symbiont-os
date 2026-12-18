"""ImmuneMemory: appends check only what changed since the last verified tip.

Before: every append re-verified the whole chain, so N appends cost O(N^2).
These tests pin the speed-up and, more importantly, that tampering between
appends is still refused.
"""
import sqlite3
import pytest

from core.sss.immune_memory import ImmuneMemory, ImmuneMemoryIntegrityError

HASH = "a" * 64


def add(memory, i):
    return memory.record_evidence(
        source_event_id=f"e{i}", source_event_type="security.test",
        source_event_hash=HASH, evidence_kind="fact",
        summary="s", incident_id=f"i{i}", details={"n": i},
    )


def raw(memory):
    return sqlite3.connect(str(memory.path))


def test_appends_do_linear_work(tmp_path, monkeypatch):
    # Count hash computations, not seconds: a phone's flash storage is much slower
    # than a server, but the amount of work per append must not grow with the chain.
    calls = {"n": 0}
    real = ImmuneMemory._record_hash

    def counting(record):
        calls["n"] += 1
        return real(record)

    monkeypatch.setattr(ImmuneMemory, "_record_hash", staticmethod(counting))
    memory = ImmuneMemory(tmp_path / "im.sqlite3")
    try:
        n = 1500
        for i in range(n):
            add(memory, i)
        per_append = calls["n"] / n
        # Re-verifying the whole chain on every append cost ~n/2 = 750 hashes per
        # append here; quick checks plus a full check every 256 appends cost ~6.
        assert per_append < 20, per_append
        assert memory.verify() == (True, n)
    finally:
        memory.close()


def test_deleted_record_is_refused_on_next_append(tmp_path):
    memory = ImmuneMemory(tmp_path / "im.sqlite3")
    try:
        for i in range(5):
            add(memory, i)
        db = raw(memory)
        db.execute("DELETE FROM immune_evidence WHERE source_event_id = 'e2'")
        db.commit(); db.close()
        with pytest.raises(ImmuneMemoryIntegrityError):
            add(memory, 99)
    finally:
        memory.close()


def test_tampered_head_is_refused_on_next_append(tmp_path):
    memory = ImmuneMemory(tmp_path / "im.sqlite3")
    try:
        for i in range(3):
            add(memory, i)
        db = raw(memory)
        db.execute("UPDATE immune_evidence SET summary = 'forged' WHERE source_event_id = 'e2'")
        db.commit(); db.close()
        with pytest.raises(ImmuneMemoryIntegrityError):
            add(memory, 99)
    finally:
        memory.close()


def test_foreign_row_with_broken_link_is_refused(tmp_path):
    memory = ImmuneMemory(tmp_path / "im.sqlite3")
    try:
        add(memory, 0)
        db = raw(memory)
        db.execute(
            """INSERT INTO immune_evidence (evidence_id, source_event_id, source_event_type,
               source_event_hash, evidence_kind, incident_id, summary, details_json,
               observed_at, previous_hash, record_hash)
               VALUES ('x','ex','security.x',?, 'fact','ix','s','{}','2026-01-01T00:00:00+00:00',?,?)""",
            (HASH, "0" * 64, "b" * 64),
        )
        db.commit(); db.close()
        with pytest.raises(ImmuneMemoryIntegrityError):
            add(memory, 99)
    finally:
        memory.close()


def test_valid_rows_from_another_connection_are_accepted(tmp_path):
    path = tmp_path / "im.sqlite3"
    first = ImmuneMemory(path)
    second = ImmuneMemory(path)
    try:
        add(first, 0)
        add(second, 1)   # second's tip predates e0: it must verify e0, then append
        add(first, 2)    # first must verify e1 written by the other connection
        assert first.verify() == (True, 3)
    finally:
        first.close(); second.close()


def test_middle_tamper_still_caught_by_full_verify(tmp_path):
    memory = ImmuneMemory(tmp_path / "im.sqlite3")
    try:
        for i in range(5):
            add(memory, i)
        db = raw(memory)
        db.execute("UPDATE immune_evidence SET summary = 'forged' WHERE source_event_id = 'e1'")
        db.commit(); db.close()
        assert memory.verify()[0] is False
        with pytest.raises(ImmuneMemoryIntegrityError):
            add(memory, 99)  # verify() dropped the tip, so the append re-checks fully
    finally:
        memory.close()
