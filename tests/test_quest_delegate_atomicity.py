from types import SimpleNamespace

import pytest

from symbiont_core import QuestBoard, QuestBoardContext


def context_from(node):
    """Build a QuestBoardContext from a fake node (late-bound, like Symbiont)."""
    return QuestBoardContext(
        node_id=lambda: node.identity.id(),
        check_permission=lambda name: node.permissions.check(name),
        battery=lambda: node.bodies.battery(),
        think=lambda text: node.mind.think(text),
        remember=lambda *args, **kwargs: node.memory.remember(*args, **kwargs),
        append_event=lambda event_type, payload: node.journal.append(event_type, payload),
        read_events=lambda: node.journal.all_events(),
        journal_path=lambda: getattr(node.journal, "path", None),
        get_settlement=lambda: getattr(node, "settlement", None),
        get_balance=lambda: node.economy.snapshot()["balance"],
        send_to_peer=lambda peer_id, packet: node.p2p.send_to(peer_id, packet),
        finalize_payment=lambda *args, **kwargs: node.economy.finalize_quest_payment(*args, **kwargs),
    )


class FakeJournal:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    def append(self, event_type, payload):
        if self.fail:
            raise OSError("simulated journal write failure")
        self.events.append({"type": event_type, "payload": payload})


class FakeSettlement:
    def __init__(self, reserve_result=True, reserve_error=None, refund_result=True,
                 refund_error=None):
        self.reserve_result = reserve_result
        self.reserve_error = reserve_error
        self.refund_result = refund_result
        self.refund_error = refund_error
        self.reserved = []
        self.refunded = []

    def reserve(self, quest_id, reward, **kwargs):
        self.reserved.append((quest_id, reward, kwargs))
        if self.reserve_error:
            raise self.reserve_error
        return self.reserve_result

    def refund(self, quest_id):
        self.refunded.append(quest_id)
        if self.refund_error:
            raise self.refund_error
        return self.refund_result


class FakeEconomy:
    def snapshot(self):
        return {"balance": 100.0}


class FakeIdentity:
    def id(self):
        return "creator-node"


def make_board(tmp_path, settlement, journal=None):
    node = SimpleNamespace(
        settlement=settlement,
        economy=FakeEconomy(),
        identity=FakeIdentity(),
        journal=journal or FakeJournal(),
    )
    # Construct without __init__: these tests isolate outgoing delegation and
    # do not need the durable incoming-quest claim database.
    board = object.__new__(QuestBoard)
    board.context = context_from(node)
    import threading
    board.lock = threading.RLock()
    board.quests = {}
    return board, node


def test_missing_settlement_does_not_create_or_journal_quest(tmp_path):
    board, node = make_board(tmp_path, None)
    quest, error = board.delegate("title", "description", 5, "peer")
    assert quest is None
    assert error == "SecureSettlement недоступен"
    assert board.quests == {}
    assert node.journal.events == []


def test_failed_reservation_does_not_create_or_journal_quest(tmp_path):
    settlement = FakeSettlement(reserve_result=False)
    board, node = make_board(tmp_path, settlement)
    quest, error = board.delegate("title", "description", 5, "peer")
    assert quest is None
    assert error == "Не удалось зарезервировать награду"
    assert board.quests == {}
    assert node.journal.events == []
    assert len(settlement.reserved) == 1


def test_reservation_exception_attempts_compensation_and_does_not_create_quest(tmp_path):
    settlement = FakeSettlement(reserve_error=RuntimeError("audit failed"))
    board, node = make_board(tmp_path, settlement)
    quest, error = board.delegate("title", "description", 5, "peer")
    assert quest is None
    assert "Ошибка резервирования" in error
    assert len(settlement.refunded) == 1
    assert board.quests == {}
    assert node.journal.events == []


def test_journal_failure_refunds_reservation_and_does_not_publish_quest(tmp_path):
    settlement = FakeSettlement()
    journal = FakeJournal(fail=True)
    board, node = make_board(tmp_path, settlement, journal)
    quest, error = board.delegate("title", "description", 5, "peer")
    assert quest is None
    assert "Не удалось сохранить задание" in error
    assert len(settlement.reserved) == 1
    assert settlement.refunded == [settlement.reserved[0][0]]
    assert board.quests == {}
    assert node.journal.events == []


def test_journal_failure_with_failed_refund_reports_recovery_required(tmp_path):
    settlement = FakeSettlement(refund_result=False)
    journal = FakeJournal(fail=True)
    board, _node = make_board(tmp_path, settlement, journal)
    quest, error = board.delegate("title", "description", 5, "peer")
    assert quest is None
    assert "требуется восстановление" in error
    assert board.quests == {}


@pytest.mark.parametrize("reward", [0, -1, float("nan"), float("inf"), "bad", True])
def test_invalid_reward_is_rejected_without_reservation_or_quest(tmp_path, reward):
    settlement = FakeSettlement()
    board, node = make_board(tmp_path, settlement)
    quest, _error = board.delegate("title", "description", reward, "peer")
    assert quest is None
    assert settlement.reserved == []
    assert board.quests == {}
    assert node.journal.events == []
