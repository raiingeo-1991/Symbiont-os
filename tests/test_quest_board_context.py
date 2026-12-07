import dataclasses
from types import SimpleNamespace

import pytest

import symbiont_core as sc
from symbiont_core import QuestBoard, QuestBoardContext


class Recorder:
    """Pure fakes: there is no node/Core object anywhere in this test."""

    def __init__(self, settlement=None, p2p_response=None):
        self.events = []
        self.sent = []
        self.settlement = settlement
        self.p2p_response = p2p_response or {"status": "REJECTED"}


def make_context(rec: Recorder) -> QuestBoardContext:
    return QuestBoardContext(
        node_id=lambda: "node-1",
        check_permission=lambda name: True,
        battery=lambda: 90.0,
        think=lambda text: {"response": "done: " + text},
        remember=lambda *args, **kwargs: "memory-id",
        append_event=lambda event_type, payload: rec.events.append((event_type, payload)),
        read_events=lambda: [],
        journal_path=lambda: None,
        get_settlement=lambda: rec.settlement,
        get_balance=lambda: 100.0,
        send_to_peer=lambda peer_id, packet: rec.sent.append((peer_id, packet)) or rec.p2p_response,
        finalize_payment=lambda *args, **kwargs: True,
    )


class FakeSettlement:
    def __init__(self):
        self.reserved, self.refunded = [], []

    def reserve(self, quest_id, reward, **kwargs):
        self.reserved.append(quest_id)
        return True

    def refund(self, quest_id):
        self.refunded.append(quest_id)
        return True

    def freeze(self, quest_id, reason):
        return True


def test_quest_board_rejects_non_context():
    with pytest.raises(TypeError):
        QuestBoard(SimpleNamespace())


def test_quest_board_context_is_immutable():
    context = make_context(Recorder())
    with pytest.raises(dataclasses.FrozenInstanceError):
        context.node_id = lambda: "other"


def test_quest_board_create_uses_context_without_core_reference(tmp_path):
    rec = Recorder()
    context = dataclasses.replace(make_context(rec), journal_path=lambda: tmp_path / "events.log")
    board = QuestBoard(context)
    assert not hasattr(board, "node")
    assert board.context is context

    quest = board.create("title", "description", 5, "creator")
    assert quest.quest_id in board.quests
    assert rec.events[0][0] == "quest.created"


def test_delegate_reads_settlement_late_and_refunds_when_peer_unavailable(tmp_path):
    rec = Recorder(settlement=None)
    context = dataclasses.replace(make_context(rec), journal_path=lambda: tmp_path / "events.log")
    board = QuestBoard(context)

    quest, error = board.delegate("title", "description", 5, "peer")
    assert quest is None and error == "SecureSettlement недоступен"

    # settlement appears after the board was created: it must be seen (late binding)
    rec.settlement = FakeSettlement()
    quest, message = board.delegate("title", "description", 5, "peer")
    assert quest is not None and message == "Пир недоступен"
    assert rec.settlement.refunded == [quest.quest_id]
    assert rec.sent and rec.sent[0][0] == "peer"
    assert rec.sent[0][1]["action"] == "QUEST_OFFER"


def test_incoming_quest_runs_through_context_only(tmp_path):
    rec = Recorder()
    context = dataclasses.replace(make_context(rec), journal_path=lambda: tmp_path / "events.log")
    board = QuestBoard(context)

    result = board.handle_incoming({
        "quest_id": "q-1", "description": "do it", "reward": 3,
        "sender": "creator", "title": "t",
    })
    assert result["status"] == "COMPLETED"
    assert result["worker"] == "node-1"
    assert [e[0] for e in rec.events] == ["quest.incoming.started", "quest.incoming.done"]


def test_symbiont_wires_quest_board_with_late_bound_p2p(tmp_path):
    sym = sc.Symbiont(root=tmp_path / "runtime", show_recovery_phrase=False)
    assert not hasattr(sym.quests, "node")
    assert isinstance(sym.quests.context, QuestBoardContext)

    calls = []
    sym.p2p = SimpleNamespace(send_to=lambda peer_id, packet: calls.append(peer_id) or {"ok": 1})
    assert sym.quests.context.send_to_peer("peer-x", {"action": "X"}) == {"ok": 1}
    assert calls == ["peer-x"]
    assert sym.quests.context.node_id() == sym.identity.id()
