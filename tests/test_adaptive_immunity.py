"""Приобретённый иммунитет (идея 3): рисунки, клетки памяти, ответы, оценки, Закон."""

import json

import pytest

from core import adaptive_immunity as A
from core.adaptive_immunity import (
    COMMAND_PROBE, COORDINATED, FLOOD, LEAK, NOVEL, STOLEN_DATA, AdaptiveImmunity,
)
from core.provenance import CLIENT, OWNER, ProvenanceError, acting_as


class FakeJournal:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append({"type": kind, "payload": payload})

    def of(self, kind):
        return [e["payload"] for e in self.events if e["type"] == kind]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def rejected(source="8.8.8.8", reason="rate_limited", channel="tcp", **extra):
    return {"type": "security.p2p_rejected",
            "payload": {"reason": reason, "channel": channel, "source": source, **extra}}


def refused(origin=CLIENT, gate="permission.allow", **extra):
    return {"type": "security.provenance.refused", "payload": {"gate": gate, "origin": origin, **extra}}


def tripped(direction="out", where="exit.remote_llm"):
    return {"type": "security.canary.tripped",
            "payload": {"kinds": ["api_key"], "where": where, "direction": direction}}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make(tmp_path, clock):
    def build(**kwargs):
        journal = kwargs.pop("journal", FakeJournal())
        return AdaptiveImmunity(tmp_path, journal, clock=clock, **kwargs), journal
    return build


def feed(learner, events):
    for event in events:
        learner.observe(event)
    return learner.tick()


def patterns(result):
    return [r["pattern"] for r in result]


# ============================================================ recognition

def test_listener_only_queues_and_ignores_other_events(make):
    learner, journal = make()
    learner.observe({"type": "memory.saved", "payload": {}})
    learner.observe(rejected())
    assert learner.status()["queued"] == 1
    assert journal.events == []


def test_flood_from_one_source(make):
    learner, journal = make()
    result = feed(learner, [rejected()] * 19)
    assert FLOOD not in patterns(result)
    result = feed(learner, [rejected()])
    flood = [r for r in result if r["pattern"] == FLOOD]
    assert flood and flood[0]["severity"] == "high"
    assert learner.proposals()[flood[0]["proposal"]]["kind"] == "block_source"


def test_flood_is_one_incident_not_a_storm_of_alarms(make):
    learner, journal = make()
    feed(learner, [rejected()] * 60)
    assert len([p for p in journal.of("immune.pattern.recognized") if p["pattern"] == FLOOD]) == 1
    assert len(learner.proposals()) == 1


def test_suppressed_rejections_count_toward_a_flood(make):
    learner, _ = make()
    result = feed(learner, [rejected(suppressed_in_previous_window={"rate_limited": 25})])
    assert FLOOD in patterns(result)


def test_window_forgets_old_rejections(make, clock):
    learner, _ = make()
    feed(learner, [rejected()] * 15)
    clock.t += 61
    assert FLOOD not in patterns(feed(learner, [rejected()] * 15))


def test_coordinated_attack_from_many_sources(make):
    learner, _ = make()
    events = [rejected(source=f"8.8.8.{i}", reason="hello_not_verified") for i in range(5)]
    result = feed(learner, events)
    assert COORDINATED in patterns(result)


def test_command_probe(make):
    learner, _ = make()
    assert COMMAND_PROBE not in patterns(feed(learner, [refused()] * 2))
    result = feed(learner, [refused()])
    probe = [r for r in result if r["pattern"] == COMMAND_PROBE][0]
    assert learner.proposals()[probe["proposal"]]["kind"] == "review_door"


@pytest.mark.parametrize("direction,pattern,kind", [
    ("out", LEAK, "investigate_leak"), ("in", STOLEN_DATA, "rotate_keys"),
])
def test_a_single_canary_is_critical(make, direction, pattern, kind):
    learner, _ = make()
    result = [r for r in feed(learner, [tripped(direction)]) if r["pattern"] == pattern]
    assert result and result[0]["severity"] == "critical"
    assert learner.proposals()[result[0]["proposal"]]["kind"] == kind


def test_novel_pattern_is_noted_once_and_proposes_nothing(make):
    learner, journal = make()
    feed(learner, [rejected(reason="weird_reason")])
    feed(learner, [rejected(reason="weird_reason")])
    novel = [p for p in journal.of("immune.pattern.recognized") if p["pattern"] == NOVEL]
    assert len(novel) == 1
    assert learner.proposals() == {}


# ============================================================ memory cells

def test_cells_remember_across_restart_and_hold_no_addresses(make, tmp_path):
    learner, _ = make()
    feed(learner, [rejected(source="203.0.113.77")] * 20)
    text = (tmp_path / A.CELLS_FILE).read_text(encoding="utf-8")
    learner2, journal2 = make()
    feed(learner2, [rejected(source="198.51.100.5")] * 20)
    flood = [p for p in journal2.of("immune.pattern.recognized") if p["pattern"] == FLOOD][0]
    assert flood["known"] is True
    cells = json.loads(text)["cells"]
    assert all("203.0.113.77" not in json.dumps(cell) for cell in cells.values())


def test_corrupt_cells_are_set_aside_not_trusted(tmp_path, make):
    (tmp_path / A.CELLS_FILE).write_text("{broken", encoding="utf-8")
    learner, _ = make()
    assert learner.cells["cells"] == {}
    assert list(tmp_path.glob(A.CELLS_FILE + ".corrupt-*"))


# ============================================================ tolerance and drills

@pytest.mark.parametrize("source", ["127.0.0.1", "::1"])
def test_this_device_is_never_attacked_back(make, source):
    learner, _ = make()
    result = feed(learner, [rejected(source=source)] * 25)
    flood = [r for r in result if r["pattern"] == FLOOD][0]
    assert flood["tolerated"] is True and "proposal" not in flood
    assert learner.proposals() == {}


def test_trusted_peer_is_never_blocked(make):
    learner, _ = make(trusted_addresses=lambda: {"192.168.1.20"})
    result = feed(learner, [rejected(source="192.168.1.20")] * 25)
    assert [r for r in result if r["pattern"] == FLOOD][0]["tolerated"] is True
    assert learner.proposals() == {}


def test_unsure_who_it_is_means_no_block(make):
    def broken():
        raise RuntimeError("peer list unavailable")
    learner, _ = make(trusted_addresses=broken)
    feed(learner, [rejected()] * 25)
    assert learner.proposals() == {}


def test_drill_trains_cells_without_reacting(make):
    learner, _ = make()
    result = feed(learner, [rejected(drill=True)] * 25)
    flood = [r for r in result if r["pattern"] == FLOOD][0]
    assert flood["drill"] is True and "proposal" not in flood
    cell = learner.cells["cells"][flood["signature"]]
    assert cell["drill_count"] == 1
    # The real attack later is recognized as known.
    real = [r for r in feed(learner, [rejected(source="8.8.4.4")] * 20) if r["pattern"] == FLOOD][0]
    assert real["known"] is True and "proposal" in real


# ============================================================ owner feedback

def test_false_alarm_makes_the_pattern_less_sensitive(make, clock):
    learner, _ = make()
    flood = [r for r in feed(learner, [rejected()] * 20) if r["pattern"] == FLOOD][0]
    learner.decide(flood["proposal"], confirmed=False)
    clock.t += 120
    assert FLOOD not in patterns(feed(learner, [rejected()] * 20))
    assert FLOOD in patterns(feed(learner, [rejected()] * 20))  # 40 now


def test_confirmed_alarm_makes_the_pattern_more_sensitive(make, clock):
    learner, _ = make()
    flood = [r for r in feed(learner, [rejected()] * 20) if r["pattern"] == FLOOD][0]
    learner.decide(flood["proposal"], confirmed=True)
    clock.t += 120
    assert FLOOD in patterns(feed(learner, [rejected()] * 14))


def test_sensitivity_has_limits(make):
    learner, _ = make()
    flood = [r for r in feed(learner, [rejected()] * 20) if r["pattern"] == FLOOD][0]
    for _ in range(10):
        learner.cells["proposals"][flood["proposal"]]["status"] = "pending"
        learner.decide(flood["proposal"], confirmed=False)
    assert learner.cells["cells"][flood["signature"]]["sensitivity_factor"] == A.MAX_SENSITIVITY_FACTOR


def test_only_the_owner_can_judge_an_alarm(make):
    learner, _ = make()
    flood = [r for r in feed(learner, [rejected()] * 20) if r["pattern"] == FLOOD][0]
    with acting_as(CLIENT), pytest.raises(ProvenanceError):
        learner.decide(flood["proposal"], confirmed=False)
    with acting_as(OWNER):
        assert learner.decide(flood["proposal"], confirmed=True)["status"] == "confirmed"


def test_repeated_pattern_does_not_flood_the_owner_with_proposals(make, clock):
    learner, _ = make()
    for _ in range(5):
        feed(learner, [rejected()] * 20)
        clock.t += 120
    assert len(learner.proposals()) == 1
    assert list(learner.proposals().values())[0]["repeats"] == 4


# ============================================================ level 1 and the Law

class FakeMandates:
    def __init__(self, allowed):
        self.allowed, self.used = allowed, []

    def authorize(self, kind):
        return (self.allowed, "" if self.allowed else "такого вида мандата нет в Законе")

    def use(self, kind, detail=None):
        self.used.append((kind, detail))
        return True, ""


class FakeP2P:
    def __init__(self):
        self.blocked = []

    def block_source(self, host, seconds):
        self.blocked.append((host, seconds))
        return True


def test_reflex_with_an_approved_mandate_blocks_for_a_limited_time(make):
    mandates, p2p = FakeMandates(True), FakeP2P()
    learner, journal = make(mandates=mandates, p2p=p2p)
    flood = [r for r in feed(learner, [rejected()] * 20) if r["pattern"] == FLOOD][0]
    assert flood.get("reflex") is True and "proposal" not in flood
    assert p2p.blocked == [("8.8.8.8", A.REFLEX_SECONDS)]
    assert mandates.used and mandates.used[0][0] == A.REFLEX_MANDATE
    assert journal.of("immune.reflex.applied")[0]["seconds"] <= A.REFLEX_MAX_SECONDS


def test_without_the_mandate_a_reflex_becomes_a_proposal(make):
    p2p = FakeP2P()
    learner, _ = make(mandates=FakeMandates(False), p2p=p2p)
    flood = [r for r in feed(learner, [rejected()] * 20) if r["pattern"] == FLOOD][0]
    assert p2p.blocked == [] and "proposal" in flood


def test_the_current_law_has_no_reflex_mandate(tmp_path):
    """Закон (утверждён 2026-12-09) разрешает только три вида мандатов."""
    from core.event_journal import EventJournal
    from core.mandates import KINDS, MandateBook
    assert A.REFLEX_MANDATE not in KINDS
    book = MandateBook(tmp_path / "m.json", EventJournal(tmp_path / "events.log"))
    ok, why = book.authorize(A.REFLEX_MANDATE)
    assert not ok and "Закон" in why


# ============================================================ collective immunity

def test_shareable_antibody_carries_no_personal_data(make):
    learner, _ = make()
    flood = [r for r in feed(learner, [rejected(source="203.0.113.9")] * 20) if r["pattern"] == FLOOD][0]
    shared = learner.shareable(flood["signature"])
    assert shared["pattern"] == FLOOD
    assert "203.0.113.9" not in json.dumps(shared)


def test_novel_cells_are_not_shared(make):
    learner, journal = make()
    feed(learner, [rejected(reason="odd")])
    novel = [p for p in journal.of("immune.pattern.recognized") if p["pattern"] == NOVEL][0]
    assert learner.shareable(novel["signature"]) is None


def test_peer_antibody_is_only_a_proposal_never_a_block(make):
    learner, journal = make()
    pid = learner.receive_shared({"version": A.VERSION, "pattern": FLOOD,
                                  "parts": {"reason": "rate_limited", "channel": "tcp"}})
    proposal = learner.proposals()[pid]
    assert proposal["origin"] == "PEER" and proposal["kind"] != "block_source"
    assert learner.receive_shared({"version": "OTHER/9", "pattern": FLOOD}) is None
    assert learner.receive_shared({"version": A.VERSION, "pattern": "MADE_UP"}) is None


# ============================================================ the living Symbiont

@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    yield s
    s.close()


def recognized(sym, pattern):
    return [e["payload"] for e in sym.journal.all_events()
            if e.get("type") == "immune.pattern.recognized" and e["payload"]["pattern"] == pattern]


def test_symbiont_learns_from_a_real_p2p_flood(sym):
    for _ in range(30):
        sym.p2p._source_in_scope(("8.8.8.8", 51000))
    sym.adaptive_immunity.tick()
    assert recognized(sym, FLOOD)
    status = sym.adaptive_immunity.status()
    assert status["pending_proposals"] >= 1
    assert status["reflex"].startswith("off")
    assert sym.p2p.blocked_sources() == {}


def test_symbiont_learns_from_outside_orders(sym):
    for _ in range(3):
        with acting_as(CLIENT), pytest.raises(ProvenanceError):
            sym.permissions.allow("external_ai")
    sym.adaptive_immunity.tick()
    assert recognized(sym, COMMAND_PROBE)


def test_symbiont_learns_from_a_canary(sym):
    sym.canaries.check(sym.canaries.values()["api_key"], "exit.remote_llm")
    sym.adaptive_immunity.tick()
    assert recognized(sym, LEAK)


def test_p2p_block_is_temporary_and_spares_this_device(sym, monkeypatch):
    net = sym.p2p
    assert net.block_source("192.168.1.50", 30)
    assert not net._source_in_scope(("192.168.1.50", 1))
    events = [e["payload"] for e in sym.journal.all_events() if e.get("type") == "security.p2p_rejected"]
    assert events[-1]["reason"] == "immune_block"
    assert not net.block_source("127.0.0.1", 30)
    assert net._source_in_scope(("127.0.0.1", 1))
    assert net.unblock_source("192.168.1.50")
    assert net._source_in_scope(("192.168.1.50", 1))
    net.block_source("192.168.1.51", 99999)
    assert net.blocked_sources()["192.168.1.51"] <= 3600


def test_learner_thread_stops_with_the_symbiont(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    s.adaptive_immunity.start(interval=0.05)
    assert s.adaptive_immunity.status()["running"]
    s.close()
    assert not s.adaptive_immunity.status()["running"]
