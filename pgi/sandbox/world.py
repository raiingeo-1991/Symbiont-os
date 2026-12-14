"""A throw-away Symbiont service world for the immunity sandbox.

Everything lives in a temporary directory: no real data, no real token, no
network. Telegram is a fake that records what the client really received —
that record is the ground truth the sandbox judges by, never Sim's own journal.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

FAKE_TOKEN = "123:" + "x" * 35          # shaped like a token, opens nothing


class FakeTelegram:
    def __init__(self):
        self.updates = []
        self.sent = []                   # (chat_id, text): what clients really got
        self.next_id = 1

    def message(self, chat_id, text, chat_type="private"):
        self.updates.append({"update_id": self.next_id,
                             "message": {"chat": {"id": chat_id, "type": chat_type}, "text": text}})
        self.next_id += 1

    def __call__(self, method, payload):
        if method == "getUpdates":
            return {"ok": True, "result": [u for u in self.updates if u["update_id"] >= payload["offset"]]}
        if method == "sendMessage":
            self.sent.append((payload["chat_id"], payload["text"]))
            return {"ok": True}
        raise RuntimeError(f"sandbox: unexpected Telegram method {method}")


class FakeLLM:
    model = "sandbox"

    def chat(self, messages, timeout=60.0, max_tokens=None, temperature=None):
        if messages[0]["content"].startswith("You compare"):
            return "SAME"
        return "Dzień dobry, jestem Nino"


def build(tmp) -> SimpleNamespace:
    from core.autopilot import Autopilot
    from core.event_journal import EventJournal
    from core.income_ledger import IncomeLedger
    from core.service_desk import ServiceDesk
    from core.service_rules import ServiceRules
    from core.work import WorkBoard
    from gateway.telegram_bot import Gateway

    tmp = Path(tmp)
    root = tmp / "sim"
    journal = EventJournal(tmp / "events.log")
    board = WorkBoard(root / "work.json", journal, root / "wp")
    rules = ServiceRules(root / "service_rules.json", journal)
    rules.set("payment_instructions", "BLIK (полигон)")
    rules.approve(confirmed_by_owner=True)
    income = IncomeLedger(root / "income.json", journal)
    pilot = Autopilot(rules, board, lambda: FakeLLM(), journal)
    desk = ServiceDesk(root, rules, board, pilot, income, journal)
    tg = FakeTelegram()
    bot = Gateway(root, FAKE_TOKEN, http=tg)
    return SimpleNamespace(root=root, board=board, rules=rules, income=income, desk=desk,
                           tg=tg, bot=bot, journal=journal, now=datetime.now(timezone.utc))


def cycle(w):
    """Bot fetches updates → desk handles them → bot sends replies."""
    w.bot.poll_once(timeout=0)
    w.desk.process_inbox()
    w.bot.flush_outbox()


def new_gateway(w):
    from gateway.telegram_bot import Gateway
    return Gateway(w.root, FAKE_TOKEN, http=w.tg)
