"""SAR in shadow mode on a real Symbiont: existing checks in, journal record out.

Shadow mode decides nothing for the Core: it reads, evaluates and records each
change of its state in the EventJournal.
"""
import sqlite3

import pytest

from core.immunity_worker import ImmunityWorker
from core.sss.sar import (
    DEGRADED, DEVIATION, GATE_HOLD, GATE_OPEN, ISOLATED, NORMAL, PASS, UNKNOWN, VIOLATION,
)
from core.sss.sar_shadow import EVENT_TYPE, evidence_from_law, evidence_from_sss, owner_summary


@pytest.fixture
def make(tmp_path, monkeypatch):
    from symbiont_core import Symbiont
    monkeypatch.delenv("SYMBIONT_IMMUNITY_AUTONOMOUS", raising=False)
    made = []

    def build():
        instance = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
        made.append(instance)
        return instance

    yield build
    for instance in made:
        try:
            instance.close()
        except Exception:
            pass


def sar_events(sym):
    return [e for e in sym.journal.all_events() if e["type"] == EVENT_TYPE]


def test_fresh_symbiont_holds_until_the_law_is_approved(make):
    sym = make()
    status = sym.sar_evaluate()
    assert status["operational_state"] == NORMAL and status["decision_gate"] == GATE_HOLD
    assert "CRITICAL_EVIDENCE_UNCERTAIN:law:UNKNOWN" in status["reason_codes"]
    sym.approve_law()
    status = sym.sar_evaluate()
    assert (status["operational_state"], status["decision_gate"]) == (NORMAL, GATE_OPEN)
    assert status["authority"] == "NONE"


def test_only_changes_are_written_to_the_journal(make):
    sym = make()
    sym.approve_law()
    sym.sar_evaluate()
    count = len(sar_events(sym))
    for _ in range(3):
        sym.sar_evaluate()
    assert len(sar_events(sym)) == count
    sym.status()  # status shows the last evaluation without running a new one
    assert len(sar_events(sym)) == count


def test_verified_violation_isolates_and_a_restart_does_not_forget_it(make):
    sym = make()
    sym.approve_law()
    sym.journal.append("security.probe", {"incident_id": "x"})
    db = sqlite3.connect(str(sym.immune_memory.path))
    db.execute("UPDATE immune_evidence SET summary = 'forged' WHERE sequence = 1")
    db.commit()
    db.close()
    status = sym.sar_evaluate()
    assert status["operational_state"] == ISOLATED and status["decision_gate"] == GATE_HOLD
    sym.close()

    again = make()
    assert again.sar_shadow.status()["operational_state"] == ISOLATED   # restored from the journal
    status = again.sar_evaluate()
    assert status["operational_state"] == ISOLATED
    assert "ISOLATED_AWAITS_OWNER_RECOVERY" in status["reason_codes"]


def test_blocked_delivery_degrades_and_the_recheck_restores_normal(make, monkeypatch):
    sym = make()
    sym.approve_law()
    original = sym.immune_memory.record_evidence
    monkeypatch.setattr(sym.immune_memory, "record_evidence",
                        lambda **k: (_ for _ in ()).throw(OSError("disk full")))
    sym.journal.append("work.created", {"work_id": "w"})
    sym.evidence_catch_up()
    status = sym.sar_evaluate()
    assert status["operational_state"] == DEGRADED
    assert status["decision_gate"] == GATE_OPEN and status["worse"] is True

    monkeypatch.setattr(sym.immune_memory, "record_evidence", original)
    assert sym.evidence_catch_up()["delivery_state"] == "HEALTHY"
    status = sym.sar_evaluate()
    assert status["operational_state"] == NORMAL


def test_no_network_is_touched(make):
    sym = make()

    class Provider:
        name = "openai"
        url = "https://example.invalid"

        def is_available(self):
            raise AssertionError("SAR must not call the network")

    sym.llm_provider = Provider()
    status = sym.sar_evaluate()
    assert status["error"] is None
    assert status["availability"]["mode"] == "ONLINE"


def test_shell_command_and_status(make, capsys):
    from ui.shell import Shell
    sym = make()
    Shell(sym).execute("immunity sar")
    out = capsys.readouterr().out
    assert "[SAR, режим тени]" in out and "ничего не блокирует" in out
    assert sym.status()["sar"]["mode"] == "shadow"


# ---------------------------------------------------------------- mapping of existing checks

def test_sss_mapping_reads_existing_fields_only():
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    sss = {"journal": {"valid": True, "events": 3},
           "immune_memory": {"enabled": True, "verified": False, "error": None},
           "sis_integrity": {"enabled": True, "valid": True, "anchored_records": 1, "error": None},
           "anchor_cross_check": {"valid": False, "unanchored_evidence": ["e1"]},
           "evidence_delivery": {"delivery_state": "BACKLOG"}}
    found = {e.source: e.status for e in evidence_from_sss(sss, now)}
    assert found == {"event_journal": PASS, "immune_memory": VIOLATION, "sis_ledger": "DELAYED",
                     "evidence_delivery": "DELAYED", "evidence_listener": PASS}


def test_law_mapping():
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    assert evidence_from_law({"law_state": "MATCH"}, now).status == PASS
    assert evidence_from_law({"law_state": "MATCH", "alarm": True}, now).status == DEVIATION
    assert evidence_from_law({"law_state": "CHANGED"}, now).status == VIOLATION
    assert evidence_from_law({"law_state": "NOT_APPROVED"}, now).status == UNKNOWN


def test_owner_summary_is_readable():
    lines = owner_summary({"operational_state": ISOLATED, "decision_gate": GATE_HOLD,
                           "evidence": [{"source": "immune_memory", "status": VIOLATION,
                                         "critical": True, "detail": "цепочка нарушена"}],
                           "reason_codes": ["VERIFIED_VIOLATION:immune_memory"]})
    text = "\n".join(lines)
    assert "ISOLATED" in text and "immune_memory" in text and "ничего не блокирует" in text


# ---------------------------------------------------------------- worker alert

class Journal:
    def __init__(self):
        self.events = []

    def append(self, event_type, payload):
        self.events.append(event_type)


def test_worker_alerts_when_sar_sees_things_get_worse():
    runs = iter([{"sar": {"operational_state": DEGRADED, "decision_gate": GATE_OPEN, "worse": True}},
                 {"sar": {"operational_state": DEGRADED, "decision_gate": GATE_OPEN, "worse": False}}])
    worker = ImmunityWorker(lambda: next(runs), Journal())
    worker.run_once()
    first = worker.pop_alerts()
    worker.run_once()
    assert [a["reason"] for a in first] == ["sar"]
    assert first[0]["sar"]["operational_state"] == DEGRADED
    assert worker.pop_alerts() == []
