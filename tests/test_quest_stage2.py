"""Этап 2: квест на основе Work — награда только после проверки владельцем."""

from types import SimpleNamespace

import pytest

from core.event_journal import EventJournal
from core.quest_board import QuestBoard, QuestBoardContext
from core.work import WorkBoard


class Settlement:
    def __init__(self):
        self.reserved, self.refunded, self.frozen = [], [], []

    def reserve(self, quest_id, reward, **kw):
        self.reserved.append(quest_id)
        return True

    def refund(self, quest_id):
        self.refunded.append(quest_id)
        return True

    def freeze(self, quest_id, reason=""):
        self.frozen.append(quest_id)
        return True


class Peer:
    """Сосед: отвечает на предложение и на выплату, можно «выключить»."""

    def __init__(self, result="Перевод: Dzień dobry"):
        self.result = result
        self.online = True
        self.packets = []

    def send(self, peer_id, packet):
        self.packets.append(dict(packet))
        if not self.online:
            return None
        if packet["action"] == "QUEST_OFFER":
            return {"status": "COMPLETED", "result": self.result}
        if packet["action"] == "QUEST_PAYMENT":
            return {"status": "PAYMENT_RECEIVED"}
        return None


def make(tmp_path, peer=None, settlement=None, finalize=True):
    journal = EventJournal(tmp_path / "events.log")
    works = WorkBoard(tmp_path / "work.json", journal, tmp_path / "work_private")
    peer = peer or Peer()
    settlement = settlement or Settlement()
    finalized = []

    def finalize_payment(quest_id, worker_node=""):
        finalized.append(quest_id)
        return finalize

    ctx = QuestBoardContext(
        node_id=lambda: "node-A", check_permission=lambda n: True, battery=lambda: 90.0,
        think=lambda text: {"response": "ok"}, remember=lambda *a, **k: None,
        append_event=lambda t, p: journal.append(t, p), read_events=lambda: journal.all_events(),
        journal_path=lambda: journal.path, get_settlement=lambda: settlement,
        get_balance=lambda: 100.0, send_to_peer=peer.send, finalize_payment=finalize_payment,
        work_board=lambda: works,
    )
    board = QuestBoard(ctx)
    return SimpleNamespace(board=board, works=works, peer=peer, settlement=settlement,
                           finalized=finalized, journal=journal, ctx=ctx)


def types(env):
    return [e["type"] for e in env.journal.all_events()]


# ------------------------------------------------------------ the gate

def test_result_waits_for_owner_and_nothing_is_paid(tmp_path):
    env = make(tmp_path)
    q, message = env.board.delegate("CV ka→pl", "Переведи резюме", 5, "node-B")
    assert q.status == "result_ready"
    assert "квест проверить" in message
    assert [p["action"] for p in env.peer.packets] == ["QUEST_OFFER"]   # no payment yet
    assert env.finalized == [] and env.settlement.refunded == []
    # delegation carries the Work
    offer = env.peer.packets[0]
    w = env.works.get(q.work_id)
    assert offer["work_id"] == q.work_id and offer["kind"] == "quest_task"
    assert offer["input_sha256"] == w["input"]["sha256"]
    assert w["status"] == "result_ready" and w["assignee"] == "node-B"
    assert w["proof"]["produced_by"] == "peer:node-B"
    assert "quest.delegated.result_ready" in types(env)


def test_verify_needs_owner_and_matching_view(tmp_path):
    env = make(tmp_path)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    with pytest.raises(PermissionError):
        env.board.verify_result(q.quest_id, seen_sha256=q.result_sha256)
    with pytest.raises(ValueError):
        env.board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256="0" * 64)
    assert env.board.get(q.quest_id).status == "result_ready"
    assert env.finalized == []


def test_verified_result_is_paid_and_work_is_verified(tmp_path):
    env = make(tmp_path)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    q, message = env.board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=q.result_sha256)
    assert q.status == "completed" and message == "Проверено и оплачено"
    assert [p["action"] for p in env.peer.packets] == ["QUEST_OFFER", "QUEST_PAYMENT"]
    assert env.finalized == [q.quest_id]
    w = env.works.get(q.work_id)
    assert w["status"] == "verified" and w["verified_by"] == "owner"
    t = types(env)
    assert t.index("quest.result.verified") < t.index("quest.delegated.done")


def test_payment_retry_when_peer_was_offline(tmp_path):
    env = make(tmp_path)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    env.peer.online = False
    q, message = env.board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=q.result_sha256)
    assert q.status == "verified" and "оплатить" in message
    assert env.finalized == []
    env.peer.online = True
    q, message = env.board.pay(q.quest_id)
    assert q.status == "completed" and env.finalized == [q.quest_id]
    with pytest.raises(ValueError):
        env.board.pay(q.quest_id)            # never twice


def test_failed_finalization_freezes(tmp_path):
    env = make(tmp_path, finalize=False)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    q, _ = env.board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=q.result_sha256)
    assert q.status == "frozen" and env.settlement.frozen == [q.quest_id]


def test_rejected_result_refunds_and_cancels_work(tmp_path):
    env = make(tmp_path)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    q = env.board.reject_result(q.quest_id, "перевод неверный")
    assert q.status == "rejected"
    assert env.settlement.refunded == [q.quest_id]
    assert env.works.get(q.work_id)["status"] == "cancelled"
    assert [p["action"] for p in env.peer.packets] == ["QUEST_OFFER"]
    with pytest.raises(ValueError):
        env.board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=q.result_sha256)


def test_peer_unavailable_marks_failed_and_cancels_work(tmp_path):
    peer = Peer()
    peer.online = False
    env = make(tmp_path, peer=peer)
    q, message = env.board.delegate("t", "d", 5, "node-B")
    assert message == "Пир недоступен" and q.status == "failed"
    assert env.settlement.refunded == [q.quest_id]
    assert env.works.get(q.work_id)["status"] == "cancelled"


# ------------------------------------------------------------ restart

def test_quest_survives_restart_and_can_be_verified_after(tmp_path):
    env = make(tmp_path)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    again = QuestBoard(env.ctx)
    q2 = again.get(q.quest_id)
    assert q2.status == "result_ready" and q2.work_id == q.work_id
    assert again.result_text(q.quest_id) == "Перевод: Dzień dobry"
    q2, _ = again.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=q2.result_sha256)
    assert q2.status == "completed"


def test_unreadable_quest_file_is_not_overwritten(tmp_path):
    env = make(tmp_path)
    path = tmp_path / "events.log.quests.json"
    path.write_text("{broken", encoding="utf-8")
    board = QuestBoard(env.ctx)
    board.create("t", "d", 1, "me")
    assert path.read_text(encoding="utf-8") == "{broken"


# ------------------------------------------------------------ steps

def test_own_quest_is_verified_when_all_steps_are(tmp_path):
    env = make(tmp_path)
    q = env.board.create("Экспедиция", "", 0, "me")
    a = env.board.add_step(q.quest_id, "translation", "текст 1")
    b = env.board.add_step(q.quest_id, "translation", "текст 2")
    assert env.works.get(a["work_id"])["quest_id"] == q.quest_id
    for w in (a, b):
        env.works.start(w["work_id"])
        seen = env.works.submit_result(w["work_id"], "готово")["proof"]["result_sha256"]
        assert env.board.refresh_local_status(q.quest_id).status == "open"
        env.works.verify(w["work_id"], confirmed_by_owner=True, seen_sha256=seen)
    assert env.board.refresh_local_status(q.quest_id).status == "verified"


def test_steps_not_allowed_on_delegated_quest(tmp_path):
    env = make(tmp_path)
    q, _ = env.board.delegate("t", "d", 5, "node-B")
    with pytest.raises(ValueError):
        env.board.add_step(q.quest_id, "translation", "x")


# ------------------------------------------------------------ Law, art. 14

def test_law_economy_check_passes_on_real_symbiont(tmp_path):
    from core import law
    from symbiont_core import Symbiont
    sym = Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    try:
        assert law._check_economy(sym, None)["status"] == law.PASS
    finally:
        sym.close()


# ------------------------------------------------------------ shell

def test_shell_verify_and_reject(tmp_path, capsys):
    from symbiont_core import Shell
    env = make(tmp_path)
    shell = Shell(SimpleNamespace(quests=env.board, identity=SimpleNamespace(id=lambda: "node-A")))
    q1, _ = env.board.delegate("one", "d", 5, "node-B")
    q2, _ = env.board.delegate("two", "d", 5, "node-B")
    answers = iter(["да"])
    shell._ask_owner = lambda q: next(answers)
    shell.execute(f"квест проверить {q1.quest_id}")
    assert env.board.get(q1.quest_id).status == "completed"
    assert "Dzień dobry" in capsys.readouterr().out
    answers = iter(["отклонить", "плохо"])
    shell._ask_owner = lambda q: next(answers)
    shell.execute(f"квест проверить {q2.quest_id}")
    assert env.board.get(q2.quest_id).status == "rejected"
    shell.execute("квест")
    out = capsys.readouterr().out
    assert "выполнен и оплачен" in out and "результат отклонён" in out
    shell.execute("квест показать нет-такого")
    assert "Нет квеста" in capsys.readouterr().out
