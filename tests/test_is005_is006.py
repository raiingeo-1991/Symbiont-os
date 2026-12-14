"""IS-005 (спорная доставка в Telegram) и IS-006 (молчаливый сбой журнала).

Обе слепые зоны нашёл полигон иммунитета. Здесь проверено:
предотвращение там, где оно возможно, и обнаружение там, где нет.
"""
import json
import urllib.error

import pytest

from core.work import WorkError
from pgi.contracts import IntegrationChainProbe
from pgi.contracts.integration_chain import EXPLAIN_RU, finding_keys
from gateway.telegram_bot import MAX_TEXT, REPEAT_MARK

from test_blind_spots_closed import probe_findings
from test_gateway import cycle, world

AMBIGUOUS = "service->gateway|outbox|DELIVERY_AMBIGUOUS"
JOURNAL = "work->journal|work_board|JOURNAL_WRITE_FAILED"


class FailOnce:
    """Telegram receives the n-th message, then the call fails with `exc`."""

    def __init__(self, tg, exc, nth=1, delivered=True):
        self.tg, self.exc, self.nth, self.delivered, self.calls = tg, exc, nth, delivered, 0

    def __call__(self, method, payload):
        if method != "sendMessage":
            return self.tg(method, payload)
        self.calls += 1
        if self.calls == self.nth:
            if self.delivered:
                self.tg(method, payload)
            raise self.exc
        return self.tg(method, payload)


def reply_waiting(w, text="Ответ клиенту"):
    w.tg.message(1, "/help")
    cycle(w)
    w.tg.sent.clear()
    w.desk.ensure_dirs()
    (w.desk.outbox / "00000000000000000001-x.json").write_text(
        json.dumps({"client": w.bot.client_code(1), "text": text}, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------ IS-005

def test_lost_answer_repeat_is_marked_and_seen_by_the_owner(tmp_path):
    w = world(tmp_path)
    reply_waiting(w)
    w.bot.http = FailOnce(w.tg, TimeoutError())
    w.bot.flush_outbox()
    w.bot.http = w.tg
    w.bot.flush_outbox()
    texts = [t for _c, t in w.tg.sent]
    assert texts == ["Ответ клиенту", REPEAT_MARK + "Ответ клиенту"]   # клиент видит, что это повтор
    assert AMBIGUOUS in probe_findings(w)
    assert w.desk.acknowledge_ambiguous() == 1                          # «сервис доставка ок»
    assert AMBIGUOUS not in probe_findings(w)


def test_telegram_refusal_is_not_ambiguous(tmp_path):
    w = world(tmp_path)
    reply_waiting(w)
    refusal = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
    w.bot.http = FailOnce(w.tg, refusal, delivered=False)
    w.bot.flush_outbox()
    w.bot.http = w.tg
    w.bot.flush_outbox()
    assert [t for _c, t in w.tg.sent] == ["Ответ клиенту"]              # без пометки: точно не дошло
    assert AMBIGUOUS not in probe_findings(w)


def test_delivered_parts_of_a_long_reply_are_not_sent_again(tmp_path):
    w = world(tmp_path)
    reply_waiting(w, "А" * MAX_TEXT + "Б" * 10)
    w.bot.http = FailOnce(w.tg, ConnectionResetError(), nth=2)          # вторая часть: ответ потерян
    w.bot.flush_outbox()
    w.bot.http = w.tg
    w.bot.flush_outbox()
    texts = [t for _c, t in w.tg.sent]
    assert texts.count("А" * MAX_TEXT) == 1                             # первая часть — ровно один раз
    assert texts[-1] == REPEAT_MARK + "Б" * 10


def test_crash_between_parts_resumes_from_the_next_part(tmp_path):
    w = world(tmp_path)
    reply_waiting(w, "А" * MAX_TEXT + "Б" * 10)
    w.bot.http = FailOnce(w.tg, urllib.error.HTTPError("u", 500, "x", {}, None), nth=2, delivered=False)
    w.bot.flush_outbox()
    item, = [json.loads(p.read_text(encoding="utf-8")) for p in w.desk.outbox.glob("*.json")]
    assert item["parts_sent"] == 1 and "ambiguous" not in item
    w.bot.http = w.tg
    w.bot.flush_outbox()
    assert [t for _c, t in w.tg.sent] == ["А" * MAX_TEXT, "Б" * 10]


def test_ambiguous_log_is_bounded(tmp_path):
    from gateway import telegram_bot
    w = world(tmp_path)
    for _ in range(telegram_bot.MAX_AMBIGUOUS + 5):
        w.bot._log_ambiguous({"client": "c", "ambiguous": {"error": "X", "part": 0}}, w.desk.outbox / "m.json")
    entries = json.loads((w.bot.dir / telegram_bot.AMBIGUOUS_LOG).read_text(encoding="utf-8"))
    assert len(entries) == telegram_bot.MAX_AMBIGUOUS


# ------------------------------------------------------------ IS-006

def journal_down(w):
    real = w.journal.append
    w.journal.append = lambda event_type, payload: (_ for _ in ()).throw(OSError("диск"))
    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    w.journal.append = real


def test_missing_journal_record_is_found_after_a_restart(tmp_path):
    from core.work import WorkBoard
    w = world(tmp_path)
    journal_down(w)
    assert len(w.board.journal_missing()) == 1
    w.tg.message(2, "ka pl\nGamarjoba")
    cycle(w)                                           # следующая запись прошла: last_journal_error сброшен
    again = WorkBoard(w.board.path, w.journal, w.root / "wp")
    assert len(again.journal_missing()) == 1           # но сверка всё равно видит пропуск
    assert JOURNAL in probe_findings(w)


def test_backfill_needs_the_owner_and_closes_the_gap(tmp_path):
    w = world(tmp_path)
    journal_down(w)
    with pytest.raises(WorkError):
        w.board.backfill_journal()
    assert w.board.backfill_journal(confirmed_by_owner=True) == 1
    assert w.board.journal_missing() == []
    assert JOURNAL not in probe_findings(w)
    late = [json.loads(l) for l in w.journal.path.read_text(encoding="utf-8").splitlines()]
    assert any(e["type"] == "work.created" and e["payload"].get("backfilled") for e in late)
    assert w.journal.verify()[0]                       # цепочка журнала цела


def test_healthy_service_has_neither_finding(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    found = probe_findings(w)
    assert AMBIGUOUS not in found and JOURNAL not in found


def test_new_findings_are_explained():
    for reason in ("DELIVERY_AMBIGUOUS", "JOURNAL_WRITE_FAILED"):
        assert reason in EXPLAIN_RU


def test_shell_commands(tmp_path, capsys):
    from types import SimpleNamespace
    from symbiont_core import Shell
    w = world(tmp_path)
    journal_down(w)
    reply_waiting(w)
    w.bot.http = FailOnce(w.tg, TimeoutError())
    w.bot.flush_outbox()
    w.bot.http = w.tg
    w.bot.flush_outbox()
    shell = SimpleNamespace(sym=SimpleNamespace(service_desk=w.desk, service_rules=w.rules),
                            _ask_owner=lambda question: "да")
    run = lambda arg: (Shell._cmd_service(shell, arg), capsys.readouterr().out)[1]
    assert "повторно после сбоя связи: 1" in run("доставка")
    assert "Отмечено как проверенное: 1" in run("доставка ок")
    assert "Спорных доставок нет" in run("доставка")
    assert "Заказов нет в журнале: 1" in run("журнал")
    assert "Дописано: 1" in run("журнал дописать")
    assert "Все заказы есть в журнале" in run("журнал")
