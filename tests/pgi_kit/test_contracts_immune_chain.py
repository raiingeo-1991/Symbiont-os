import json
from datetime import datetime, timedelta, timezone

from pgi.contracts import ImmuneChainProbe

T0 = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)


def iso(s):
    return (T0 + timedelta(seconds=s)).isoformat()


class Journal:
    def __init__(self):
        self.events, self.valid = [], True

    def add(self, eid, etype, t):
        self.events.append({"event_id": eid, "type": etype, "time": iso(t), "hash": "h-" + eid})

    def verify(self):
        return self.valid, len(self.events)

    def all_events(self):
        return list(self.events)


class Immune:
    def __init__(self):
        self.items, self.valid = [], True

    def add(self, eid, etype, t, kind="fact", h=None):
        self.items.append({"evidence_id": "ev-" + eid, "source_event_id": eid,
                           "source_event_type": etype, "source_event_hash": h or "h-" + eid,
                           "evidence_kind": kind, "incident_id": eid,
                           "record_hash": "r-" + eid, "observed_at": iso(t)})

    def verify(self):
        return self.valid, len(self.items)

    def list_evidence(self):
        return list(self.items)


class Ledger:
    def __init__(self):
        self.rows, self.valid = [], True

    def verify(self):
        return self.valid, len(self.rows)

    def entries(self):
        return list(self.rows)


class SIS:
    def __init__(self):
        self.ledger = Ledger()

    @staticmethod
    def _manifest(e):
        return {"evidence_id": e["evidence_id"], "memory_record_hash": e["record_hash"]}

    def anchor(self, e, tamper=False):
        m = self._manifest(e)
        if tamper:
            m["memory_record_hash"] = "forged"
        self.ledger.rows.append((e["evidence_id"], json.dumps(m)))


def chain():
    j, im, sis = Journal(), Immune(), SIS()
    j.add("e1", "security.x", 0); im.add("e1", "security.x", 0.01); sis.anchor(im.items[-1])
    return j, im, sis


def find(r, reason):
    return [f for f in r["findings"] if f["reason"] == reason]


def test_complete_chain_passes():
    j, im, sis = chain()
    r = ImmuneChainProbe(j, im, sis).check(include_pass=True)
    assert r["status"] == "PASS"
    assert r["recording_delay"]["samples"] == 1


def test_non_domain_events_are_not_required():
    j, im, sis = chain()
    j.add("e2", "memory.created", 1)
    assert ImmuneChainProbe(j, im, sis).check()["status"] == "PASS"


def test_unrecorded_event_after_contract_is_deviation_not_delay():
    j, im, sis = chain()
    j.add("e2", "economy.y", 5)
    r = ImmuneChainProbe(j, im, sis).check()
    assert find(r, "EVENT_NOT_RECORDED_NO_RETRY")[0]["status"] == "DEVIATION"


def test_event_before_contract_is_unknown():
    j, im, sis = chain()
    j.add("e0", "security.old", -100)
    r = ImmuneChainProbe(j, im, sis).check()
    assert find(r, "PRE_CONTRACT_EVENT_NOT_RECORDED")[0]["status"] == "UNKNOWN"


def test_hash_mismatch_is_violation():
    j, im, sis = Journal(), Immune(), SIS()
    j.add("e1", "security.x", 0); im.add("e1", "security.x", 0.01, h="other"); sis.anchor(im.items[-1])
    r = ImmuneChainProbe(j, im, sis).check()
    assert r["status"] == "VIOLATION"
    assert find(r, "EVIDENCE_HASH_DIFFERS_FROM_EVENT")


def test_evidence_without_journal_event_is_suspected():
    j, im, sis = chain()
    im.add("ghost", "quest.z", 1); sis.anchor(im.items[-1])
    r = ImmuneChainProbe(j, im, sis).check()
    assert find(r, "EVIDENCE_WITHOUT_JOURNAL_EVENT")[0]["status"] == "SUSPECTED"


def test_internal_immune_evidence_needs_no_journal_event():
    j, im, sis = chain()
    im.add("scan-1", "immune.scan.completed", 2); sis.anchor(im.items[-1])
    assert ImmuneChainProbe(j, im, sis).check()["status"] == "PASS"


def test_unanchored_evidence_is_deviation():
    j, im, sis = chain()
    im.add("scan-1", "immune.scan.completed", 2)
    r = ImmuneChainProbe(j, im, sis).check()
    assert find(r, "EVIDENCE_NOT_ANCHORED")[0]["status"] == "DEVIATION"


def test_tampered_anchor_is_violation():
    j, im, sis = Journal(), Immune(), SIS()
    j.add("e1", "security.x", 0); im.add("e1", "security.x", 0.01); sis.anchor(im.items[-1], tamper=True)
    assert find(ImmuneChainProbe(j, im, sis).check(), "ANCHOR_DIFFERS_FROM_EVIDENCE")


def test_anchor_without_evidence_is_violation():
    j, im, sis = chain()
    sis.ledger.rows.append(("ev-deleted", json.dumps({"evidence_id": "ev-deleted"})))
    assert find(ImmuneChainProbe(j, im, sis).check(), "ANCHOR_WITHOUT_EVIDENCE")[0]["status"] == "VIOLATION"


def test_missing_sis_gives_unknown_for_second_transition_only():
    j, im, _ = chain()
    r = ImmuneChainProbe(j, im, None).check(include_pass=True)
    assert find(r, "SIS_NOT_ENABLED")[0]["status"] == "UNKNOWN"
    assert find(r, "RECORDED_WITH_MATCHING_HASH")


def test_broken_sources_give_unknown_never_violation():
    for broken in ("journal", "immune", "ledger"):
        j, im, sis = chain()
        {"journal": j, "immune": im, "ledger": sis.ledger}[broken].valid = False
        r = ImmuneChainProbe(j, im, sis).check()
        assert r["status"] == "UNKNOWN"
        assert "VIOLATION" not in json.dumps(r["findings"])


def test_empty_chain_is_not_applicable():
    assert ImmuneChainProbe(Journal(), Immune(), SIS()).check()["status"] == "NOT_APPLICABLE"


def test_action_is_always_none():
    j, im, sis = chain()
    assert ImmuneChainProbe(j, im, sis).check()["action"] == "NONE"


def _law_approval(j, im, sis, event_type="security.law.approved", referenced="ev-law-approval-x"):
    # Как утверждение Закона: факт пишется первым, затем событие журнала называет его evidence_id.
    im.add("law-approval-x", "security.law.approved", 1); sis.anchor(im.items[-1])
    j.add("e-law", event_type, 1.5)
    j.events[-1]["payload"] = {"evidence_id": referenced}
    im.add("e-law", event_type, 1.6); sis.anchor(im.items[-1])     # мост журнал→иммунитет


def test_fact_named_by_its_journal_event_is_linked_not_orphaned():
    j, im, sis = chain()
    _law_approval(j, im, sis)
    r = ImmuneChainProbe(j, im, sis).check()
    assert not find(r, "EVIDENCE_WITHOUT_JOURNAL_EVENT")
    assert r["status"] == "PASS"


def test_reference_from_another_event_type_does_not_count():
    j, im, sis = chain()
    _law_approval(j, im, sis, event_type="security.other")
    r = ImmuneChainProbe(j, im, sis).check()
    assert find(r, "EVIDENCE_WITHOUT_JOURNAL_EVENT")[0]["status"] == "SUSPECTED"


def test_reference_to_another_evidence_does_not_count():
    j, im, sis = chain()
    _law_approval(j, im, sis, referenced="ev-something-else")
    r = ImmuneChainProbe(j, im, sis).check()
    assert find(r, "EVIDENCE_WITHOUT_JOURNAL_EVENT")[0]["status"] == "SUSPECTED"
