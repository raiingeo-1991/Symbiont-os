"""Закон, статья 18: три способности под мандатами — каждая только в своих границах."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from core.autopilot import Autopilot
from core.event_journal import EventJournal
from core.income_ledger import IncomeLedger
from core.mandates import EVENT_ACTION, MandateBook
from core.night_schedule import NightReviewWorker
from core.service_desk import TM_NOTICE, ServiceDesk
from core.service_rules import ServiceRules
from core.translation_memory import TranslationMemory, eligible
from core.work import WorkBoard

SRC = "Здравствуйте. Я хочу снять квартиру на месяц."
OWNER_PL = "Dzień dobry. Chciałbym wynająć mieszkanie na miesiąc."


class NoLLM:
    model = "none"

    def chat(self, *a, **k):
        raise AssertionError("языковая модель не должна вызываться")


def world(tmp_path, mandates=()):
    root = tmp_path / "sim"
    journal = EventJournal(tmp_path / "events.log")
    board = WorkBoard(root / "work.json", journal, root / "wp")
    rules = ServiceRules(root / "service_rules.json", journal)
    rules.set("payment_instructions", "BLIK владельцу")
    rules.approve(confirmed_by_owner=True)
    income = IncomeLedger(root / "income.json", journal)
    book = MandateBook(root / "mandates.json", journal)
    for kind in mandates:
        book.configure(kind)
        book.approve(kind, confirmed_by_owner=True)
    tm = TranslationMemory(root / "translation_memory.json")
    pilot = Autopilot(rules, board, lambda: NoLLM(), journal)
    desk = ServiceDesk(root, rules, board, pilot, income, journal, mandates=book, memory=tm)
    said = []
    desk.say = lambda client, text, reply_to="": said.append(text)
    return SimpleNamespace(root=root, journal=journal, board=board, rules=rules, book=book,
                           tm=tm, desk=desk, said=said, income=income)


CLIENT = "c" * 16


def owner_translates_and_is_paid(w, text=SRC, translation=OWNER_PL):
    """Длинный заказ — владелец переводит сам, проверяет и подтверждает оплату."""
    work = w.desk.handle({"type": "order", "client": CLIENT, "src": "ru", "dst": "pl",
                          "text": text + " " + "Это длинный текст. " * 20})
    w.board.start(work["work_id"]) if work["status"] == "created" else None
    w.board.submit_result(work["work_id"], (translation + " " + "To długi tekst. " * 20).encode())
    sha = w.board.get(work["work_id"])["proof"]["result_sha256"]
    w.board.verify(work["work_id"], confirmed_by_owner=True, seen_sha256=sha)
    w.desk.confirm_payment(work["work_id"], "BLIK-1", confirmed_by_owner=True)
    return work


# ------------------------------------------------------------ translation memory

def test_memory_keeps_source_only_as_hash(tmp_path):
    tm = TranslationMemory(tmp_path / "tm.json")
    assert tm.learn("ru", "pl", SRC, OWNER_PL) == 2
    stored = (tmp_path / "tm.json").read_text(encoding="utf-8")
    assert "квартиру" not in stored and "wynająć" in stored
    assert tm.lookup("ru", "pl", "здравствуйте.  я хочу снять квартиру на месяц.") == OWNER_PL


def test_memory_is_all_or_nothing_and_skips_private_looking_phrases(tmp_path):
    tm = TranslationMemory(tmp_path / "tm.json")
    tm.learn("ru", "pl", SRC, OWNER_PL)
    assert tm.lookup("ru", "pl", SRC + " Спасибо.") is None
    assert tm.lookup("pl", "ru", SRC) is None
    assert not eligible("Мой телефон 600 100 200.") and not eligible("пишите на a@b.pl")
    assert tm.learn("ru", "pl", "Одна фраза. Вторая фраза.", "Jedno zdanie.") == 0   # нельзя сопоставить


def test_order_from_memory_needs_the_mandate(tmp_path):
    w = world(tmp_path)
    w.tm.learn("ru", "pl", SRC, OWNER_PL)
    w.rules.set("autonomous", False)
    w.rules.approve(confirmed_by_owner=True)
    work = w.desk.handle({"type": "order", "client": CLIENT, "src": "ru", "dst": "pl", "text": SRC})
    assert work["status"] != "verified" and TM_NOTICE not in w.said[-1]


def test_order_from_memory_with_the_mandate(tmp_path):
    w = world(tmp_path, mandates=["translation_memory"])
    w.tm.learn("ru", "pl", SRC, OWNER_PL)
    work = w.desk.handle({"type": "order", "client": CLIENT, "src": "ru", "dst": "pl", "text": SRC})
    assert work["status"] == "verified"
    assert work["proof"]["produced_by"] == "translation_memory"
    assert w.board.read_result(work["work_id"]).decode() == OWNER_PL
    assert TM_NOTICE in w.said[-1]
    actions = [e for e in w.journal.all_events() if e["type"] == EVENT_ACTION]
    assert [a["payload"]["kind"] for a in actions] == ["translation_memory"]
    assert "квартиру" not in str(actions)                     # текста клиента нет в журнале


def test_memory_learns_only_from_owner_checked_translations(tmp_path):
    w = world(tmp_path)
    owner_translates_and_is_paid(w)
    assert w.tm.lookup("ru", "pl", SRC) == OWNER_PL
    # Машинный результат (проверен правилами, а не владельцем) в память не попадает.
    w2 = world(tmp_path / "b")
    machine = {"work_id": "w0000000", "kind": "translation", "verified_by": "rules:abc",
               "meta": {"src": "ru", "dst": "pl"}}
    w2.desk._learn(machine, OWNER_PL)
    assert w2.tm.status()["phrases"] == 0


# ------------------------------------------------------------ client replies

def ask(w, text):
    w.desk.handle({"type": "question", "client": CLIENT, "text": text})
    return w.said[-1]


def test_without_mandate_client_gets_only_a_hint(tmp_path):
    w = world(tmp_path)
    assert "Чтобы заказать перевод" in ask(w, "Сколько стоит перевод 1500 символов?")


def test_with_mandate_price_is_quoted_from_the_rules(tmp_path):
    w = world(tmp_path, mandates=["client_replies"])
    reply = ask(w, "Сколько стоит перевод 1500 символов?")
    expected = w.rules.price_cents(1500, machine=False)
    assert "1500 символов" in reply and f"{expected // 100}" in reply
    assert "BLIK владельцу" in ask(w, "Как оплатить?")
    assert "az, en, ka, pl, ru, tr" in ask(w, "Ile kosztuje i jakie języki?")


def test_questions_outside_the_rules_are_not_answered_from_imagination(tmp_path):
    w = world(tmp_path, mandates=["client_replies"])
    reply = ask(w, "Вы можете заверить перевод у нотариуса?")
    assert "Чтобы заказать перевод" in reply
    assert not [e for e in w.journal.all_events() if e["type"] == EVENT_ACTION]


def test_client_replies_respect_the_stop_switch(tmp_path):
    w = world(tmp_path, mandates=["client_replies"])
    w.book.stop()
    assert "Чтобы заказать перевод" in ask(w, "Сколько стоит?")


# ------------------------------------------------------------ night review

class Memory:
    def __init__(self):
        self.reports = {}

    def night_report_for_date(self, day):
        return self.reports.get(day)


class Night:
    def __init__(self, memory):
        self.memory, self.runs = memory, 0

    def run(self):
        self.runs += 1
        self.memory.reports[datetime.now(timezone.utc).date().isoformat()] = {"text": "разбор"}
        return "разбор"


def night(tmp_path, hour, mandate=True):
    journal = EventJournal(tmp_path / "events.log")
    book = MandateBook(tmp_path / "mandates.json", journal)
    if mandate:
        book.configure("night_review")
        book.approve("night_review", confirmed_by_owner=True)
    memory = Memory()
    worker_ = Night(memory)
    clock = lambda: datetime.now().astimezone().replace(hour=hour, minute=30)
    return NightReviewWorker(book, worker_, memory, journal, hour=23, clock=clock), worker_


def test_night_review_waits_for_the_hour(tmp_path):
    w, n = night(tmp_path, hour=12)
    assert w.run_once() is False and n.runs == 0


def test_night_review_runs_once_a_day_with_the_mandate(tmp_path):
    w, n = night(tmp_path, hour=23)
    assert w.run_once() is True and n.runs == 1
    assert w.run_once() is False and n.runs == 1
    assert w.take_notice() and w.take_notice() is None


def test_night_review_needs_the_mandate(tmp_path):
    w, n = night(tmp_path, hour=23, mandate=False)
    assert w.run_once() is False and n.runs == 0


def test_owner_sees_and_clears_translation_memory(tmp_path, capsys, monkeypatch):
    import builtins
    from symbiont_core import Shell
    tm = TranslationMemory(tmp_path / "tm.json")
    tm.learn("ru", "pl", SRC, OWNER_PL)
    shell = Shell(SimpleNamespace(translation_memory=tm, service_rules=None,
                                  profile=SimpleNamespace(name=lambda: "Сим")))
    shell._cmd_service("память")
    assert "2 проверенных тобой фраз" in capsys.readouterr().out
    monkeypatch.setattr(builtins, "input", lambda prompt="": "да")
    shell._cmd_service("память очистить")
    assert tm.status()["phrases"] == 0
