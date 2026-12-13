"""Этап 3б: Telegram-шлюз ↔ стойка заказов. Telegram — поддельный."""

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.autopilot import Autopilot
from core.event_journal import EventJournal
from core.income_ledger import IncomeLedger
from core.service_desk import ServiceDesk
from core.service_rules import ServiceRules
from core.work import WorkBoard, WorkError
from gateway.telegram_bot import Gateway, parse

PROJECT = Path(__file__).resolve().parents[1]


class FakeTelegram:
    def __init__(self):
        self.updates = []
        self.sent = []          # (chat_id, text)
        self.next_id = 1

    def message(self, chat_id, text, chat_type="private"):
        self.updates.append({"update_id": self.next_id,
                             "message": {"chat": {"id": chat_id, "type": chat_type}, "text": text}})
        self.next_id += 1

    def __call__(self, method, payload):
        if method == "getUpdates":
            out = [u for u in self.updates if u["update_id"] >= payload["offset"]]
            return {"ok": True, "result": out}
        if method == "sendMessage":
            self.sent.append((payload["chat_id"], payload["text"]))
            return {"ok": True}
        raise AssertionError(method)

    def texts(self, chat_id):
        return "\n---\n".join(t for c, t in self.sent if c == chat_id)


class LLM:
    model = "fake"

    def chat(self, messages, timeout=60.0, max_tokens=None, temperature=None):
        if messages[0]["content"].startswith("You compare"):
            return "SAME"                             # проверка смысла
        return "Dzień dobry, jestem Nino"


def world(tmp_path, approve=True):
    root = tmp_path / "sim"
    journal = EventJournal(tmp_path / "events.log")
    board = WorkBoard(root / "work.json", journal, root / "wp")
    rules = ServiceRules(root / "service_rules.json", journal)
    if approve:
        rules.set("payment_instructions", "BLIK на номер владельца")
        rules.approve(confirmed_by_owner=True)
    income = IncomeLedger(root / "income.json", journal)
    pilot = Autopilot(rules, board, lambda: LLM(), journal)
    desk = ServiceDesk(root, rules, board, pilot, income, journal)
    tg = FakeTelegram()
    bot = Gateway(root, "123:" + "x" * 35, http=tg)
    return SimpleNamespace(root=root, board=board, rules=rules, income=income, desk=desk,
                           tg=tg, bot=bot, journal=journal)


def cycle(w):
    """Бот забирает апдейты → стойка обрабатывает → бот отправляет ответы."""
    w.bot.poll_once(timeout=0)
    w.desk.process_inbox()
    w.bot.flush_outbox()


# ------------------------------------------------------------ parsing

@pytest.mark.parametrize("text,kind,data", [
    ("ka pl\nGamarjoba", "order", {"src": "ka", "dst": "pl", "text": "Gamarjoba"}),
    ("KA>EN: Hello", "order", {"src": "ka", "dst": "en", "text": "Hello"}),
    ("ru-pl Привет", "order", {"src": "ru", "dst": "pl", "text": "Привет"}),
    ("/paid w1a2b3c BLIK-55", "paid", {"work_id": "w1a2b3c", "payment_ref": "BLIK-55"}),
    ("/status w1a2b3c", "status", {"work_id": "w1a2b3c"}),
    ("/start", "help", {}),
    ("просто привет", "unknown", {}),
])
def test_parse(text, kind, data):
    k, d = parse(text)
    assert k == kind
    for key, value in data.items():
        assert d[key] == value


# ------------------------------------------------------------ the whole path

def test_order_to_paid_translation_end_to_end(tmp_path):
    w = world(tmp_path)
    w.tg.message(777, "ka pl\nGamarjoba, me var Nino")
    cycle(w)
    quote = w.tg.texts(777)
    assert "Цена: 5.00 PLN" in quote                       # machine price: 10 PLN min, -50%
    assert "машинный перевод" in quote and "BLIK на номер владельца" in quote
    [order] = w.desk.orders()
    work = order[0]
    assert work["status"] == "verified" and work["verified_by"].startswith("rules:")
    assert "Dzień dobry" not in quote                       # nothing before payment

    w.tg.message(777, f"/paid {work['work_id']} BLIK-55")
    cycle(w)
    assert "Владелец проверит" in w.tg.texts(777)
    assert w.desk.orders()[0][1]["ref"] == "BLIK-55"

    with pytest.raises(WorkError):
        w.desk.confirm_payment(work["work_id"])            # owner only
    w.desk.confirm_payment(work["work_id"], confirmed_by_owner=True)
    w.bot.flush_outbox()
    assert "Перевод по заказу" in w.tg.texts(777) and "Dzień dobry, jestem Nino" in w.tg.texts(777)
    assert w.board.get(work["work_id"])["status"] == "paid"
    [entry] = w.income.list_entries()
    assert (entry["amount_cents"], entry["currency"], entry["payment_ref"], entry["work_id"]) == \
        (500, "PLN", "BLIK-55", work["work_id"])
    assert w.desk.orders() == []


def test_long_text_goes_to_owner_with_full_price(tmp_path):
    w = world(tmp_path)
    w.tg.message(5, "ru pl\n" + "Длинный текст. " * 40)
    cycle(w)
    [(work, _)] = w.desk.orders()
    assert work["mode"] == "with_owner" and work["status"] == "created"
    assert "проверит человек" in w.tg.texts(5)
    with pytest.raises(WorkError, match="работа начать"):
        w.desk.confirm_payment(work["work_id"], "x", confirmed_by_owner=True)


def test_clients_cannot_touch_each_others_orders(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl Gamarjoba")
    cycle(w)
    work_id = w.desk.orders()[0][0]["work_id"]
    w.tg.message(2, f"/paid {work_id} STEAL")
    w.tg.message(2, f"/status {work_id}")
    cycle(w)
    assert w.tg.texts(2).count("Нет такого заказа") == 2
    assert w.desk.orders()[0][1] is None


def test_stopped_service_refuses_orders(tmp_path):
    w = world(tmp_path)
    w.rules.stop()
    w.tg.message(9, "ka pl Gamarjoba")
    cycle(w)
    assert "не принимает заказы" in w.tg.texts(9)
    assert w.desk.orders() == []


def test_bad_language_and_help(tmp_path):
    w = world(tmp_path)
    w.tg.message(3, "ka ka Gamarjoba")
    w.tg.message(3, "что ты умеешь?")
    cycle(w)
    texts = w.tg.texts(3)
    # Вопрос уходит Симу: без мандата client_replies он отвечает подсказкой.
    assert "Языки:" in texts and "Чтобы заказать перевод" in texts


def test_group_chats_are_ignored_and_files_explained(tmp_path):
    w = world(tmp_path)
    w.tg.message(4, "ka pl Gamarjoba", chat_type="group")
    w.tg.updates.append({"update_id": 99, "message": {"chat": {"id": 6, "type": "private"},
                                                       "photo": [{}]}})
    cycle(w)
    assert w.tg.texts(4) == ""
    assert "только текст" in w.tg.texts(6)


def test_order_rate_limit(tmp_path):
    w = world(tmp_path)
    for i in range(7):
        w.tg.message(8, f"ka pl Gamarjoba {i}")
    cycle(w)
    assert len(w.board.list()) == 5
    assert "Слишком много заказов" in w.tg.texts(8)


def test_sim_never_sees_telegram_ids(tmp_path):
    w = world(tmp_path)
    w.tg.message(123456789, "ka pl Gamarjoba")
    cycle(w)
    work = w.desk.orders()[0][0]
    assert "123456789" not in json.dumps(work)
    assert "123456789" not in (w.root / "work.json").read_text(encoding="utf-8")
    assert "123456789" not in (tmp_path / "events.log").read_text(encoding="utf-8")


def test_decline(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl Gamarjoba")
    cycle(w)
    work_id = w.desk.orders()[0][0]["work_id"]
    w.desk.decline(work_id, "не мой профиль")
    w.bot.flush_outbox()
    assert "отменён" in w.tg.texts(1)
    assert w.board.get(work_id)["status"] == "cancelled"


def test_broken_inbox_file_does_not_stop_desk(tmp_path):
    w = world(tmp_path)
    w.desk.ensure_dirs()
    (w.desk.inbox / "bad.json").write_text("{", encoding="utf-8")
    w.tg.message(1, "ka pl Gamarjoba")
    cycle(w)
    assert len(w.desk.orders()) == 1
    assert not list(w.desk.inbox.glob("*.json"))
    # Испорченное сообщение не удалено, а отложено для владельца.
    assert [p.name for p in w.desk.failed_messages()] == ["bad.json"]


def test_gateway_code_does_not_import_the_core():
    tree = ast.parse((PROJECT / "gateway" / "telegram_bot.py").read_text(encoding="utf-8"))
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
              {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m and (m.startswith(("core", "pgi")) or m in ("symbiont_core", "tsk")) for m in modules)


def test_bot_refuses_to_start_without_token(monkeypatch, capsys):
    from gateway import telegram_bot
    monkeypatch.delenv("SYMBIONT_TG_TOKEN", raising=False)
    assert telegram_bot.main(["--root", "/tmp/nowhere"]) == 2
    assert "@BotFather" in capsys.readouterr().out


# ------------------------------------------------------------ shell

def test_shell_paid_command(tmp_path, capsys):
    from symbiont_core import Shell
    w = world(tmp_path)
    w.tg.message(1, "ka pl Gamarjoba")
    cycle(w)
    work_id = w.desk.orders()[0][0]["work_id"]
    sym = SimpleNamespace(service_rules=w.rules, service_desk=w.desk, work_board=w.board,
                          income=w.income, autopilot=w.desk.pilot, llm_provider=LLM())
    shell = Shell(sym)
    shell._ask_owner = lambda q: "да"
    shell.execute("сервис заказы")
    assert work_id in capsys.readouterr().out
    shell.execute(f"сервис оплачено {work_id} BLIK-1")
    out = capsys.readouterr().out
    assert "оплачена" in out and "5.00 PLN" in out


def test_messages_reach_client_in_order(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl Gamarjoba")
    cycle(w)
    work_id = w.desk.orders()[0][0]["work_id"]
    w.tg.message(1, f"/paid {work_id} B-1")
    w.bot.poll_once(timeout=0)
    w.desk.process_inbox()
    w.desk.confirm_payment(work_id, confirmed_by_owner=True)
    w.bot.flush_outbox()
    texts = [t for c, t in w.tg.sent if c == 1]
    assert texts[0].startswith("Заказ") and "Владелец проверит" in texts[1]
    assert texts[2].startswith("Перевод по заказу")


def test_paid_after_order_in_same_batch(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl Gamarjoba")
    w.bot.poll_once(timeout=0)
    # the client already knows the order number from a previous chat: simulate quick /paid
    w.desk.process_inbox()
    work_id = w.desk.orders()[0][0]["work_id"]
    w.tg.message(1, f"/status {work_id}")
    w.tg.message(1, f"/paid {work_id} B-2")
    w.bot.poll_once(timeout=0)
    w.desk.process_inbox()
    assert w.desk.orders()[0][1]["ref"] == "B-2"


# ------------------------------------------------------------ global limits & state growth

def test_many_accounts_cannot_flood_the_order_queue(tmp_path):
    from gateway import telegram_bot as tb
    w = world(tmp_path)
    for chat in range(1, tb.ALL_ORDERS_PER_HOUR + 6):
        w.tg.message(chat, "ka pl\nGamarjoba")
    w.bot.poll_once(timeout=0)
    inbox = list((w.root / "gateway" / "inbox").glob("*.json"))
    assert len(inbox) == tb.ALL_ORDERS_PER_HOUR
    assert "слишком много заказов" in w.tg.texts(tb.ALL_ORDERS_PER_HOUR + 5).lower()


def test_old_rate_counters_are_forgotten(tmp_path):
    clock = [1_000_000.0]
    root = tmp_path / "sim"
    tg = FakeTelegram()
    bot = Gateway(root, "123:" + "x" * 35, http=tg, now=lambda: clock[0])
    for chat in range(1, 21):
        tg.message(chat, "/help")
    bot.poll_once(timeout=0)
    assert len(bot.state["hits"]) == 20
    clock[0] += 3601
    bot.poll_once(timeout=0)
    state = json.loads((root / "gateway" / "bot_state.json").read_text(encoding="utf-8"))
    assert state["hits"] == {} and state["global"] == {}


# ------------------------------------------------------------ terminal-safe previews

def test_client_text_cannot_drive_the_owner_terminal():
    from core.utils import terminal_safe
    from symbiont_core import Shell
    evil = "ok\x1b[2J\x1b]0;title\x07\x9b31m‮evil\nnext\tline"
    shown = Shell._preview(evil.encode("utf-8"))
    assert "\x1b" not in shown and "\x07" not in shown and "\x9b" not in shown
    assert "‮" not in shown
    assert "next\tline" in shown and "ok" in shown
    assert terminal_safe("Gamarjoba, me var Nino") == "Gamarjoba, me var Nino"
