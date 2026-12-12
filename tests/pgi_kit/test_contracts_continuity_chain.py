import json
from types import SimpleNamespace

from pgi.contracts import ContinuityChainProbe


class Journal:
    def __init__(self, n=4):
        self.valid = True
        self.events = [{"event_id": f"e{i}", "type": "memory.created" if i % 2 else "symbiont.initialized",
                        "time": f"2026-12-10T08:00:0{i}+00:00", "hash": f"h{i}"} for i in range(n)]

    def verify(self):
        return self.valid, len(self.events)

    def all_events(self):
        return list(self.events)


class Ledger:
    def __init__(self, payloads):
        self.payloads, self.valid = payloads, True

    def verify(self):
        return self.valid

    def events(self):
        return [SimpleNamespace(payload=p) for p in self.payloads]


class Shadow:
    def __init__(self, payloads, health="healthy"):
        self.ledger, self.health = Ledger(payloads), health

    def status(self):
        return {"health": self.health}


def mirror(events, upto=None):
    return [{"core_event_id": e["event_id"], "core_event_hash": e["hash"], "core_event_type": e["type"]}
            for e in events[:upto]]


def reasons(r):
    return {f["reason"]: f["status"] for f in r["findings"]}


def test_full_mirror_passes():
    j = Journal()
    r = ContinuityChainProbe(j, Shadow(mirror(j.events))).check()
    assert r["status"] == "PASS" and r["signatures_verified"]


def test_non_core_ledger_events_are_ignored():
    j = Journal()
    payloads = mirror(j.events)
    payloads.insert(2, {"body_id": "phone"})
    assert ContinuityChainProbe(j, Shadow(payloads)).check()["status"] == "PASS"


def test_tail_while_shadow_off_is_delayed_not_lost(tmp_path):
    j = Journal(6)
    path = tmp_path / "ledger.jsonl"
    path.write_text("".join(json.dumps({"payload": p}) + "\n" for p in mirror(j.events, 4)))
    r = ContinuityChainProbe(j, None, ledger_path=path).check()
    assert reasons(r) == {"SHADOW_OFF_TAIL_REPLAYED_AT_NEXT_ENABLE": "DELAYED"}
    assert r["lag"]["events"] == 2 and r["signatures_verified"] is False


def test_active_shadow_behind_journal_is_deviation():
    j = Journal(6)
    r = ContinuityChainProbe(j, Shadow(mirror(j.events, 4))).check()
    assert reasons(r)["ACTIVE_SHADOW_BEHIND_JOURNAL"] == "DEVIATION"


def test_degraded_shadow_tail_is_deviation():
    j = Journal(6)
    r = ContinuityChainProbe(j, Shadow(mirror(j.events, 4), health="degraded")).check()
    assert "SHADOW_DEGRADED_TAIL_NOT_MIRRORED" in reasons(r)


def test_hash_mismatch_is_violation_with_verified_ledger():
    j = Journal()
    payloads = mirror(j.events); payloads[1]["core_event_hash"] = "forged"
    assert reasons(ContinuityChainProbe(j, Shadow(payloads)).check())["MIRROR_HASH_DIFFERS_FROM_EVENT"] == "VIOLATION"


def test_hash_mismatch_from_unverified_file_is_only_suspected(tmp_path):
    j = Journal()
    payloads = mirror(j.events); payloads[1]["core_event_hash"] = "forged"
    path = tmp_path / "ledger.jsonl"
    path.write_text("".join(json.dumps({"payload": p}) + "\n" for p in payloads))
    r = ContinuityChainProbe(j, None, ledger_path=path).check()
    assert reasons(r)["MIRROR_HASH_DIFFERS_FROM_EVENT"] == "SUSPECTED"


def test_order_mismatch_is_detected():
    j = Journal()
    payloads = mirror(j.events); payloads[1], payloads[2] = payloads[2], payloads[1]
    assert "MIRROR_ORDER_DIFFERS_FROM_JOURNAL" in reasons(ContinuityChainProbe(j, Shadow(payloads)).check())


def test_mirror_of_unknown_event_and_duplicates():
    j = Journal()
    payloads = mirror(j.events) + [{"core_event_id": "e1", "core_event_hash": "h1"},
                                   {"core_event_id": "ghost", "core_event_hash": "x"}]
    r = reasons(ContinuityChainProbe(j, Shadow(payloads)).check())
    assert r["MIRRORED_MORE_THAN_ONCE"] == "DEVIATION"
    assert r["MIRROR_WITHOUT_JOURNAL_EVENT"] == "VIOLATION"


def test_never_enabled_is_not_applicable(tmp_path):
    r = ContinuityChainProbe(Journal(), None, ledger_path=tmp_path / "missing.jsonl").check()
    assert r["status"] == "NOT_APPLICABLE" and r["reason"] == "SHADOW_NEVER_ENABLED"


def test_broken_sources_are_unknown(tmp_path):
    j = Journal(); j.valid = False
    assert ContinuityChainProbe(j, Shadow([])).check()["status"] == "UNKNOWN"
    j = Journal(); s = Shadow(mirror(j.events)); s.ledger.valid = False
    assert ContinuityChainProbe(j, s).check()["reason"] == "SHADOW_LEDGER_INTEGRITY_FAILED"
    bad = tmp_path / "bad.jsonl"; bad.write_text("{not json\n")
    assert ContinuityChainProbe(Journal(), None, ledger_path=bad).check()["status"] == "UNKNOWN"
