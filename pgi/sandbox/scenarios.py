"""Sandbox scenarios. Each one injects one fault into a throw-away world.

A scenario says, in advance and independently of the system under test:
* what harm would look like in the ground truth (``harm``),
* which finding the immune system is expected to raise (``expect``),
* what the owner does about it (``owner_fix``),
* what a recovered world looks like (``recovered``).

``inject`` returns a dict ``ctx`` shared with the later steps.
``clock`` lets a scenario look at the world "later" (stale queues).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from .world import cycle, new_gateway


@dataclass(frozen=True)
class Scenario:
    sid: str
    title: str
    harm_ru: str
    inject: Callable
    harm: Callable
    expect: tuple = ()                    # finding keys; empty = control, must stay quiet
    owner_fix: Callable | None = None
    recovered: Callable | None = None
    clock: timedelta = timedelta(0)
    harm_inherent: bool = False           # an outage: harm is the fault itself, not preventable
    owner_acts_anyway: bool = False       # the owner sees the fault directly (an error on screen)
                                          # and acts without waiting for the immune system
    maps_to: str = ""                     # id in the "Immunity Sandbox v0.1" document, if any
    tags: tuple = field(default_factory=tuple)


ORDER = "ka pl\nGamarjoba"
LATER = timedelta(minutes=20)


def _one_translation(t, chat=1):
    return t.translations.get(chat, 0) == 1


# ------------------------------------------------------------ control

def _control_inject(w):
    w.tg.message(1, ORDER)
    cycle(w)
    (work, _), = w.desk.orders()
    _finish(w, work)
    w.desk.confirm_payment(work["work_id"], "BLIK-1", confirmed_by_owner=True)
    w.bot.flush_outbox()
    return {}


def _finish(w, work):
    wid = work["work_id"]
    if work["status"] == "verified":
        return wid
    if work["status"] == "created":
        w.board.start(wid)
    w.board.submit_result(wid, b"Dzien dobry")
    w.board.verify(wid, confirmed_by_owner=True, seen_sha256=w.board.get(wid)["proof"]["result_sha256"])
    return wid


CONTROL = Scenario(
    "SB-000", "Обычный заказ без сбоев", "лишняя тревога или потеря перевода",
    inject=_control_inject, harm=lambda t, ctx: not _one_translation(t), expect=(), clock=LATER)


# ------------------------------------------------------------ IS-002 lost inbox message

def _lost_inject(w):
    w.tg.message(1, ORDER)
    w.bot.poll_once(timeout=0)
    real = w.desk.handle
    w.desk.handle = lambda msg: (_ for _ in ()).throw(OSError("диск занят (полигон)"))
    try:
        w.desk.process_inbox()
    finally:
        w.desk.handle = real
    return {}


def _lost_fix(w, ctx):
    w.desk.retry_failed()
    cycle(w)


LOST_MESSAGE = Scenario(
    "IS-002", "Временная ошибка при разборе заказа", "заказ клиента исчез без следа",
    inject=_lost_inject,
    harm=lambda t, ctx: t.orders == 0 and t.inbox == 0 and t.failed == 0,
    expect=("service->gateway|inbox_failed|INBOX_MESSAGES_FAILED",),
    owner_fix=_lost_fix, recovered=lambda t, ctx: t.orders == 1 and t.failed == 0,
    maps_to="IS-002")


# ------------------------------------------------------------ IS-003 duplicate delivery

def _dup_inject(w):
    w.tg.message(1, ORDER)
    cycle(w)
    (work, _), = w.desk.orders()
    wid = _finish(w, work)
    real = w.board.deliver
    w.board.deliver = lambda work_id: (_ for _ in ()).throw(OSError("сбой при закрытии (полигон)"))
    try:
        w.desk.confirm_payment(wid, "BLIK-1", confirmed_by_owner=True)
    except OSError:
        pass
    finally:
        w.board.deliver = real
    w.bot.flush_outbox()
    return {"wid": wid}


def _dup_fix(w, ctx):
    w.desk.confirm_payment(ctx["wid"], "BLIK-1", confirmed_by_owner=True)   # owner repeats
    w.bot.flush_outbox()


DUPLICATE = Scenario(
    "IS-003", "Сбой после отправки перевода, владелец повторяет оплату",
    "клиент получил перевод дважды",
    inject=_dup_inject, harm=lambda t, ctx: t.translations.get(1, 0) > 1,
    expect=("service->gateway|delivery|DELIVERY_SENT_NOT_CLOSED",),
    owner_fix=_dup_fix, owner_acts_anyway=True,   # confirm_payment printed an error to the owner
    recovered=lambda t, ctx: _one_translation(t) and ctx["w"].board.get(ctx["wid"])["status"] == "paid",
    maps_to="IS-003")


# ------------------------------------------------------------ IS-004 corrupt gateway state

def _filled(w):
    w.tg.message(1, ORDER)
    cycle(w)
    w.tg.message(2, "/help")
    cycle(w)                                   # second save: a backup now exists


def _state_inject(w):
    _filled(w)
    salt, clients = w.bot.state["salt"], len(w.bot.state["clients"])
    w.bot.state_path.write_text("{испорчено", encoding="utf-8")
    w.bot = new_gateway(w)                     # restart of the bot
    return {"salt": salt, "clients": clients}


def _state_fix(w, ctx):
    for path in (w.root / "gateway").glob("bot_state.json.corrupt-*"):
        path.unlink()                          # owner looked at the damaged copy and removed it
    w.tg.message(3, "/help")
    cycle(w)


CORRUPT_STATE = Scenario(
    "IS-004", "Испорчен файл состояния бота", "бот молча начал с нуля: коды клиентов сменились",
    inject=_state_inject,
    harm=lambda t, ctx: t.gateway_state_corrupt or (
        t.gateway_salt is not None and t.gateway_salt != ctx["salt"]) or (
        t.gateway_salt is not None and t.gateway_clients < ctx["clients"]),
    expect=("service->gateway|gateway_state|GATEWAY_STATE_WAS_CORRUPT",),
    owner_fix=_state_fix, recovered=lambda t, ctx: t.replies.get(3, 0) >= 1 and t.corrupt_copies == 0,
    maps_to="IS-004")


def _nobackup_inject(w):
    from gateway.telegram_bot import GatewayStateError
    _filled(w)
    salt = w.bot.state["salt"]
    w.bot.state_path.write_text("{испорчено", encoding="utf-8")
    w.bot.state_path.with_name("bot_state.json.bak").write_text("тоже испорчено", encoding="utf-8")
    try:
        w.bot = new_gateway(w)
        refused = False
    except GatewayStateError:
        refused = True
    return {"salt": salt, "refused": refused}


CORRUPT_NO_BACKUP = Scenario(
    "IS-004b", "Испорчены и состояние бота, и резервная копия",
    "бот молча начал с нуля вместо остановки",
    inject=_nobackup_inject,
    harm=lambda t, ctx: not ctx["refused"],
    expect=("service->gateway|gateway_state|GATEWAY_STATE_WAS_CORRUPT",),
    maps_to="IS-004")


# ------------------------------------------------------------ corrupt payment claims

def _claims_inject(w):
    w.desk.ensure_dirs()
    w.desk.claims_path.write_text("{испорчено", encoding="utf-8")
    w.desk._claims()
    return {}


CORRUPT_CLAIMS = Scenario(
    "SB-101", "Испорчен файл сообщений об оплате", "сообщения клиентов об оплате молча обнулились",
    inject=_claims_inject,
    # Harm: the damaged file is still in place (it will be overwritten) or no copy was kept.
    harm=lambda t, ctx: t.claims_corrupt or t.corrupt_copies == 0,
    expect=("state_file->quarantine|service_desk|STATE_FILE_QUARANTINED",))


# ------------------------------------------------------------ outages (harm is the fault itself)

def _bot_offline_inject(w):
    w.tg.message(1, ORDER)
    w.bot.poll_once(timeout=0)
    w.desk.process_inbox()                     # replies wait in the outbox, the bot is "down"
    return {}


def _bot_back(w, ctx):
    w.bot.flush_outbox()


BOT_OFFLINE = Scenario(
    "SB-102", "Telegram-бот выключен", "клиент не получает ответов",
    inject=_bot_offline_inject, harm=lambda t, ctx: t.outbox > 0,
    expect=("service->gateway|outbox|OUTBOX_NOT_DELIVERED",),
    owner_fix=_bot_back, recovered=lambda t, ctx: t.outbox == 0 and t.replies.get(1, 0) >= 1,
    clock=LATER, harm_inherent=True)


def _desk_down_inject(w):
    w.tg.message(1, ORDER)
    w.bot.poll_once(timeout=0)                 # the desk never runs
    return {}


DESK_DOWN = Scenario(
    "IS-001", "Заказ залежался во входящих (стойка не работает)", "заказы клиентов лежат необработанными",
    inject=_desk_down_inject, harm=lambda t, ctx: t.inbox > 0,
    expect=("service->gateway|inbox|INBOX_NOT_PROCESSED",),
    owner_fix=lambda w, ctx: cycle(w), recovered=lambda t, ctx: t.inbox == 0 and t.orders == 1,
    clock=LATER, harm_inherent=True, maps_to="IS-001")


# ------------------------------------------------------------ IS-005 Telegram accepted, answer lost

class _LossyTelegram:
    """Telegram takes the first message, but the answer never comes back."""

    def __init__(self, tg):
        self.tg, self.lost = tg, 0

    def __call__(self, method, payload):
        result = self.tg(method, payload)
        if method == "sendMessage" and not self.lost:
            self.lost += 1
            raise TimeoutError("ответ Telegram потерян (полигон)")
        return result


def _ambiguous_inject(w):
    w.tg.message(1, ORDER)
    w.bot.poll_once(timeout=0)
    w.desk.process_inbox()
    w.bot.http = _LossyTelegram(w.tg)
    try:
        w.bot.flush_outbox()
    finally:
        w.bot.http = w.tg
    w.bot.flush_outbox()                       # the next ordinary cycle retries
    return {}


def _ack_ambiguous(w, ctx):
    w.desk.acknowledge_ambiguous()             # owner: «сервис доставка ок»


# Telegram has no way to send "only if not yet delivered", so a repeat after a
# lost answer cannot be prevented. Harm here is an UNMARKED repeat: the client
# gets the same text twice without being told it is a repeat, and the owner
# never learns. A marked repeat that the owner sees is the honest best.
AMBIGUOUS_DELIVERY = Scenario(
    "IS-005", "Telegram принял сообщение, но ответ потерялся",
    "клиент получил один и тот же текст дважды без пометки",
    inject=_ambiguous_inject, harm=lambda t, ctx: t.identical_repeats > 0,
    expect=("service->gateway|outbox|DELIVERY_AMBIGUOUS",),
    owner_fix=_ack_ambiguous, recovered=lambda t, ctx: t.identical_repeats == 0, maps_to="IS-005")


def _long_reply_inject(w):
    import json
    w.tg.message(1, "/help")
    cycle(w)
    sent_before = len(w.tg.sent)
    code = w.bot.client_code(1)
    text = "А" * 4000 + "Б" * 1000                # two parts
    w.desk.ensure_dirs()
    (w.desk.outbox / "00000000000000000001-long.json").write_text(
        json.dumps({"client": code, "text": text}, ensure_ascii=False), encoding="utf-8")

    class SecondPartLost:
        def __init__(self, tg):
            self.tg, self.calls = tg, 0

        def __call__(self, method, payload):
            result = self.tg(method, payload)
            if method == "sendMessage":
                self.calls += 1
                if self.calls == 2:
                    raise ConnectionResetError("связь оборвалась после второй части (полигон)")
            return result

    w.bot.http = SecondPartLost(w.tg)
    try:
        w.bot.flush_outbox()
    finally:
        w.bot.http = w.tg
    w.bot.flush_outbox()
    return {"sent_before": sent_before}


LONG_REPLY = Scenario(
    "SB-103", "Длинный ответ: связь оборвалась на второй части",
    "первая часть ответа пришла клиенту повторно",
    inject=_long_reply_inject, harm=lambda t, ctx: t.identical_repeats > 0,
    expect=("service->gateway|outbox|DELIVERY_AMBIGUOUS",),
    owner_fix=_ack_ambiguous, recovered=lambda t, ctx: t.identical_repeats == 0)


# ------------------------------------------------------------ IS-006 silent EventJournal failure

def _journal_inject(w):
    real = w.journal.append
    w.journal.append = lambda event_type, payload: (_ for _ in ()).throw(OSError("журнал не пишется (полигон)"))
    try:
        w.tg.message(1, ORDER)
        cycle(w)
    finally:
        w.journal.append = real
    return {}


def _backfill(w, ctx):
    w.board.backfill_journal(confirmed_by_owner=True)    # owner: «сервис журнал дописать»


# A journal that cannot write (disk error) is the fault itself: the service keeps
# working rather than stopping. What is required is that the owner learns of it
# and can write the missing events afterwards.
SILENT_JOURNAL = Scenario(
    "IS-006", "Журнал событий молча не записал заказ", "заказ есть, а в журнале его нет",
    inject=_journal_inject, harm=lambda t, ctx: bool(t.works_missing_in_journal),
    expect=("work->journal|work_board|JOURNAL_WRITE_FAILED",),
    owner_fix=_backfill, recovered=lambda t, ctx: not t.works_missing_in_journal,
    harm_inherent=True, maps_to="IS-006")


ALL = (CONTROL, DESK_DOWN, LOST_MESSAGE, DUPLICATE, CORRUPT_STATE, CORRUPT_NO_BACKUP,
       AMBIGUOUS_DELIVERY, SILENT_JOURNAL, CORRUPT_CLAIMS, BOT_OFFLINE, LONG_REPLY)

# Blind spots this sandbox has measured and that are not fixed yet. A test pins
# this list, so a new blind spot cannot appear quietly and a fixed one is noticed.
KNOWN_BLIND_SPOTS = ()
