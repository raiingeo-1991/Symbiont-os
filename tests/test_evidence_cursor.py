"""Evidence delivery cursor (WP-SAR-03.4/03.5) on the real Symbiont classes.

EventJournal -> ImmuneMemory -> SIS, at least once, idempotent sinks, never
skipping an event. Includes the owner's five live tests (WP-SAR-03.5) and the
audit scenarios added on review.
"""
import json
import threading

import pytest

from core.event_journal import EventJournal
from core.immunity_worker import ImmunityWorker
from core.sss.evidence_cursor import (
    STATE_BACKLOG, STATE_BLOCKED, STATE_CURSOR_INVALID, STATE_HEALTHY, STATE_WAITING,
    CursorError, CursorStore, EvidenceDelivery, EvidenceDeliveryError,
    EvidenceReplayProcessor, deliver_evidence, evidence_fields,
)
from core.sss.immune_memory import ImmuneMemory
from core.sss.sis_integrity import SISIntegrity


@pytest.fixture
def rt(tmp_path):
    root = tmp_path / "rt"
    root.mkdir()
    journal = EventJournal(root / "events.jsonl")
    memory = ImmuneMemory(root / "immune_memory.sqlite3")
    sis = SISIntegrity(root / "sis_integrity")
    store = CursorStore(root / "cursor.json")
    yield journal, memory, sis, store
    memory.close()
    sis.close()


def processor(rt):
    journal, memory, sis, store = rt
    return EvidenceReplayProcessor(journal, memory, sis, store)


# ---------------------------------------------------------------- WP-SAR-03.5 live

def test_delivery_to_memory_and_sis_and_non_domain_ack(rt):
    journal, memory, sis, store = rt
    journal.append("security.live_test", {"incident_id": "live-1", "safe": True})
    journal.append("profile.updated", {"name": "not-evidence"})
    result = processor(rt).process()
    assert result["last_acked_ordinal"] == 2
    assert memory.verify() == (True, 1)
    assert sis.status()["anchored_records"] == 1
    assert sis.cross_check(memory)["valid"] is True


def test_sis_failure_keeps_cursor_and_replay_completes(rt, monkeypatch):
    journal, memory, sis, store = rt
    journal.append("economy.live_test", {"incident_id": "live-2", "amount": 1})
    original = sis.anchor_evidence
    monkeypatch.setattr(sis, "anchor_evidence", lambda _e: (_ for _ in ()).throw(OSError("SIS down")))
    p = processor(rt)
    with pytest.raises(EvidenceDeliveryError) as info:
        p.process()
    assert info.value.stage == "SIS_ANCHOR"
    assert memory.verify() == (True, 1)
    assert store.load()["last_acked_ordinal"] == 0
    monkeypatch.setattr(sis, "anchor_evidence", original)
    assert p.process()["last_acked_ordinal"] == 1
    assert sis.status()["anchored_records"] == 1
    assert sis.cross_check(memory)["valid"] is True


def test_cursor_save_failure_after_sinks_is_idempotent(rt, monkeypatch):
    journal, memory, sis, store = rt
    journal.append("work.live_test", {"work_id": "work-3"})
    store.initialize()
    original = store.save
    calls = {"n": 0}

    def fail_once(state):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("injected cursor disk failure")
        original(state)

    monkeypatch.setattr(store, "save", fail_once)
    p = processor(rt)
    with pytest.raises(EvidenceDeliveryError) as info:
        p.process()
    assert info.value.stage == "CURSOR_SAVE"
    assert memory.verify() == (True, 1)
    assert sis.status()["anchored_records"] == 1
    assert store.load()["last_acked_ordinal"] == 0
    assert p.process()["last_acked_ordinal"] == 1
    assert memory.verify() == (True, 1)
    assert sis.status()["anchored_records"] == 1


def test_redelivery_is_a_no_op(rt):
    journal, memory, sis, store = rt
    journal.append("income.live_test", {"incident_id": "income-4"})
    p = processor(rt)
    p.process()
    assert p.process()["processed_this_run"] == 0
    assert memory.verify() == (True, 1)
    assert sis.status()["anchored_records"] == 1


def test_corrupt_journal_blocks_before_anything(rt):
    journal, memory, sis, store = rt
    journal.append("security.live_test", {"incident_id": "live-5"})
    with journal.path.open("a", encoding="utf-8") as stream:
        stream.write('{"broken": true}\n')
    with pytest.raises(EvidenceDeliveryError) as info:
        processor(rt).process()
    assert info.value.stage == "JOURNAL_VERIFY"
    assert memory.verify() == (True, 0)
    assert not store.exists()


# ---------------------------------------------------------------- audit scenarios

def test_corrupt_cursor_file_fails_closed(rt):
    journal, memory, sis, store = rt
    journal.append("security.a", {"incident_id": "x"})
    processor(rt).process()
    store.path.write_text("{not json", encoding="utf-8")
    journal.append("security.b", {"incident_id": "y"})
    with pytest.raises(CursorError):
        processor(rt).process()
    assert memory.verify() == (True, 1)


def test_cursor_from_another_journal_is_refused(rt, tmp_path):
    journal, memory, sis, store = rt
    journal.append("security.a", {"incident_id": "x"})
    processor(rt).process()
    other = EventJournal(tmp_path / "other.jsonl")
    other.append("security.a", {"incident_id": "x"})
    with pytest.raises(CursorError):
        EvidenceReplayProcessor(other, memory, sis, store).process()


def test_tampered_journal_blocks(rt):
    journal, memory, sis, store = rt
    journal.append("economy.a", {"amount": 1})
    journal.append("economy.b", {"amount": 2})
    lines = journal.path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["payload"]["amount"] = 999
    lines[0] = json.dumps(first, ensure_ascii=False)
    journal.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(EvidenceDeliveryError):
        processor(rt).process()
    assert memory.verify() == (True, 0)


def test_poison_event_blocks_and_is_never_skipped(rt):
    journal, memory, sis, store = rt
    good = journal.append("security.good", {"incident_id": "g"})
    bad = journal.append("security.bad", {"incident_id": "b"})
    journal.append("security.after", {"incident_id": "a"})
    # Conflicting evidence already sits under the bad event's id.
    fields = evidence_fields(bad)
    fields["summary"] = "something else"
    memory.record_evidence(**fields)
    p = processor(rt)
    with pytest.raises(EvidenceDeliveryError) as info:
        p.process()
    assert info.value.stage == "MEMORY_WRITE"
    assert p.last_failure["event_id"] == bad["event_id"]
    assert store.load()["last_acked_event_id"] == good["event_id"]
    with pytest.raises(EvidenceDeliveryError):
        p.process()  # still waiting on the same event, nothing skipped
    assert store.load()["last_acked_ordinal"] == 1


def test_two_processors_at_once_never_double_ack(rt):
    journal, memory, sis, store = rt
    for i in range(30):
        journal.append("quest.step", {"quest_id": f"q{i}"})
    errors = []

    def run(cursor_store):
        try:
            p = EvidenceReplayProcessor(journal, memory, sis, cursor_store)
            while p.process(max_events=3)["pending_event_count"]:
                pass
        except Exception as exc:  # noqa: BLE001 - collected for the assertion
            errors.append(repr(exc))

    threads = [threading.Thread(target=run, args=(s,)) for s in (store, CursorStore(store.path))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert store.load()["last_acked_ordinal"] == 30
    assert memory.verify() == (True, 30)
    assert sis.status()["anchored_records"] == 30
    assert sis.cross_check(memory)["valid"] is True


def test_backlog_resumes_after_restart(rt):
    journal, memory, sis, store = rt
    for i in range(10):
        journal.append("tsk.e", {"incident_id": f"t{i}"})
    result = processor(rt).process(max_events=4)
    assert result["delivery_state"] == STATE_BACKLOG and result["pending_event_count"] == 6
    result = processor(rt).process()
    assert result["delivery_state"] == STATE_HEALTHY and result["last_acked_ordinal"] == 10


def test_listener_and_cursor_write_identical_evidence(rt):
    journal, memory, sis, store = rt
    event = journal.append("work.done", {"work_id": "w1", "chars": 10})
    first = deliver_evidence(event, memory, sis)       # what the live listener does
    processor(rt).process()                            # then the cursor: no conflict
    assert memory.verify() == (True, 1)
    assert memory.get_evidence(first["evidence_id"])["source_event_id"] == event["event_id"]


# ---------------------------------------------------------------- EvidenceDelivery

def test_delivery_status_never_raises(rt):
    journal, memory, sis, store = rt
    journal.append("security.a", {"incident_id": "x"})
    delivery = EvidenceDelivery(store.path, journal, lambda: memory, lambda: sis)
    assert delivery.catch_up()["delivery_state"] == STATE_HEALTHY
    assert delivery.problem() is None
    store.path.write_text("[]", encoding="utf-8")
    status = delivery.catch_up()
    assert status["delivery_state"] == STATE_CURSOR_INVALID
    assert "курсор" in delivery.problem()


def test_delivery_waits_when_a_sink_is_off(rt):
    journal, memory, sis, store = rt
    journal.append("security.a", {"incident_id": "x"})
    delivery = EvidenceDelivery(store.path, journal, lambda: memory, lambda: None)
    status = delivery.catch_up()
    assert status["delivery_state"] == STATE_WAITING
    assert status["waiting_for"] == ["sis_integrity"]
    assert not store.exists()


# ---------------------------------------------------------------- Core

@pytest.fixture
def sym(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    monkeypatch.delenv("SYMBIONT_IMMUNITY_AUTONOMOUS", raising=False)
    instance = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield instance
    instance.close()


def test_core_starts_with_a_healthy_cursor(sym):
    status = sym.status()["sss"]["evidence_delivery"]
    assert status["delivery_state"] == STATE_HEALTHY
    assert (sym.root / "immune_evidence.cursor.json").exists()


def test_core_catches_up_a_failed_listener_write_without_restart(sym, monkeypatch):
    original = sym.immune_memory.record_evidence

    def fail(**kwargs):
        raise OSError("injected ImmuneMemory disk failure")

    monkeypatch.setattr(sym.immune_memory, "record_evidence", fail)
    event = sym.journal.append("work.created", {"work_id": "w-1"})
    assert "injected ImmuneMemory disk failure" in sym.immune_memory_error
    blocked = sym.evidence_catch_up()
    assert blocked["delivery_state"] == STATE_BLOCKED
    assert blocked["pending_event_count"] == 1
    assert blocked["last_failure"]["event_id"] == event["event_id"]
    assert "доставка доказательств" in " ".join(sym.startup_faults())

    monkeypatch.setattr(sym.immune_memory, "record_evidence", original)
    assert sym.evidence_catch_up()["delivery_state"] == STATE_HEALTHY
    found = [e for e in sym.immune_memory.list_evidence() if e["source_event_id"] == event["event_id"]]
    assert len(found) == 1
    assert sym.sis_integrity.cross_check(sym.immune_memory)["valid"] is True


def test_probe_now_checks_income_and_work(sym, monkeypatch):
    from pgi.contracts import ImmuneChainProbe
    sym.journal.append("security.warmup", {})
    monkeypatch.setattr(sym.immune_memory, "record_evidence",
                        lambda **k: (_ for _ in ()).throw(OSError("down")))
    sym.journal.append("work.created", {"work_id": "w-2"})
    report = ImmuneChainProbe(sym.journal, sym.immune_memory, sym.sis_integrity).check(include_pass=True)
    missing = [f for f in report["findings"] if f["reason"] == "EVENT_NOT_RECORDED_NO_RETRY"]
    assert report["status"] == "DEVIATION"
    assert missing and missing[0]["evidence"]["event_type"] == "work.created"


# ---------------------------------------------------------------- ImmunityWorker

class FlakyJournal:
    def __init__(self):
        self.fail = False
        self.events = []

    def append(self, event_type, payload):
        if self.fail:
            raise OSError("journal disk full")
        self.events.append(event_type)


def test_worker_counts_journal_failures_instead_of_hiding_them():
    journal = FlakyJournal()
    worker = ImmunityWorker(lambda: {"errors": ["boom"]}, journal)
    journal.fail = True
    worker.run_once()
    status = worker.status()
    assert status["journal_failures"] == 2  # cycle.completed + the alert
    assert status["last_journal_error"]["event_type"] == "security.immunity.alert"
    alert = worker.pop_alerts()[0]
    assert alert["journal_recorded"] is False


def test_worker_alerts_once_when_delivery_stops():
    journal = FlakyJournal()
    summaries = iter([{"evidence_delivery": "BLOCKED"}, {"evidence_delivery": "BLOCKED"},
                      {"evidence_delivery": "HEALTHY"}, {"evidence_delivery": "CURSOR_INVALID"}])
    worker = ImmunityWorker(lambda: next(summaries), journal)
    reasons = []
    for _ in range(4):
        worker.run_once()
        reasons.append([a["reason"] for a in worker.pop_alerts()])
    assert reasons == [["evidence_delivery"], [], [], ["evidence_delivery"]]
