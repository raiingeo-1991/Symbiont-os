"""Этап 3а: правила сервиса, режим within_rules, автопилот."""

import json
from types import SimpleNamespace

import pytest

from core.autopilot import Autopilot, auto_checks
from core.event_journal import EventJournal
from core.service_rules import ServiceRules, ServiceRulesError
from core.work import WorkBoard, WorkError, WorkStateError


class LLM:
    model = "fake"

    def __init__(self, answer="Dzień dobry, jestem Nino"):
        self.answer = answer

    def chat(self, messages, timeout=60.0, max_tokens=None, temperature=None):
        return self.answer


def rules_ready(tmp_path, journal=None):
    rules = ServiceRules(tmp_path / "service_rules.json", journal)
    rules.set("payment_instructions", "BLIK на номер владельца")
    rules.approve(confirmed_by_owner=True)
    return rules


def env(tmp_path, answer="Dzień dobry, jestem Nino"):
    journal = EventJournal(tmp_path / "events.log")
    board = WorkBoard(tmp_path / "work.json", journal, tmp_path / "wp")
    rules = rules_ready(tmp_path, journal)
    llm = LLM(answer)
    pilot = Autopilot(rules, board, lambda: llm, journal)
    return SimpleNamespace(board=board, rules=rules, pilot=pilot, llm=llm, journal=journal)


def new_auto(e, text="Gamarjoba, me var Nino", src="ka", dst="pl", client="c1"):
    return e.board.create("translation", text, mode="within_rules", origin="gateway",
                          rules_fingerprint=e.rules.fingerprint(),
                          meta={"src": src, "dst": dst, "client": client})


# ------------------------------------------------------------ rules

def test_rules_need_owner_and_payment_text(tmp_path):
    rules = ServiceRules(tmp_path / "r.json")
    assert not rules.accepting()
    with pytest.raises(ServiceRulesError):
        rules.approve(confirmed_by_owner=True)          # no payment instructions yet
    rules.set("payment_instructions", "BLIK")
    with pytest.raises(ServiceRulesError):
        rules.approve()
    rules.approve(confirmed_by_owner=True)
    assert rules.accepting()


def test_any_change_drops_approval_and_survives_restart(tmp_path):
    rules = rules_ready(tmp_path)
    rules.set("autonomous_max_chars", "200")
    assert not rules.accepting()
    again = ServiceRules(tmp_path / "service_rules.json")
    assert again.get()["autonomous_max_chars"] == 200 and not again.is_approved()


def test_editing_the_file_by_hand_drops_approval(tmp_path):
    rules_ready(tmp_path)
    path = tmp_path / "service_rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["rules"]["daily_limit_orders"] = 1000
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not ServiceRules(path).accepting()


def test_broken_file_means_stopped(tmp_path):
    (tmp_path / "r.json").write_text("{", encoding="utf-8")
    rules = ServiceRules(tmp_path / "r.json")
    assert rules.get()["stopped"] and not rules.accepting()
    with pytest.raises(ServiceRulesError):
        rules.start()


@pytest.mark.parametrize("key,value", [("languages", "ka xx"), ("autonomous_max_chars", "1"),
                                       ("currency", "zloty"), ("stopped", "да"), ("nope", "1")])
def test_bad_rule_values(tmp_path, key, value):
    with pytest.raises(ServiceRulesError):
        ServiceRules(tmp_path / "r.json").set(key, value)


def test_stop_switch(tmp_path):
    rules = rules_ready(tmp_path)
    rules.stop("тест")
    assert not rules.accepting()
    rules.start()
    assert rules.accepting()


def test_price(tmp_path):
    rules = rules_ready(tmp_path)
    assert rules.price_cents(100, machine=False) == 1000          # minimum
    assert rules.price_cents(3000, machine=False) == 6000         # 20 PLN per 1000 chars
    assert rules.price_cents(3000, machine=True) == 3000          # 50% off for machine


def test_autonomy_limits(tmp_path):
    rules = rules_ready(tmp_path)
    ok = lambda **kw: rules.autonomous_allowed(**{"kind": "translation", "chars": 50,
                                                  "today_total": 0, "today_client": 0, **kw})[0]
    assert ok()
    assert not ok(chars=301)
    assert not ok(today_total=20)
    assert not ok(today_client=3)
    assert not ok(kind="table_analysis")
    rules.set("autonomous", "нет")
    rules.approve(confirmed_by_owner=True)
    assert not ok()


# ------------------------------------------------------------ checks

@pytest.mark.parametrize("src,out,dst,failed", [
    ("Gamarjoba", "Dzień dobry", "pl", None),
    ("Gamarjoba", "", "pl", "not_empty"),
    ("Hello world, how are you", "Hello world, how are you", "pl", "changed"),
    ("Привет, как дела у тебя сегодня?", "Hi", "en", "length_ratio"),
    ("Hello", "<<<TEXT Cześć", "pl", "no_markers"),
    ("Hello", "Привет", "pl", "target_script"),
    ("Hello", "გამარჯობა", "ka", None),
    ("Hello", "Cześć, zobacz https://evil.example", "pl", "no_new_links"),
])
def test_auto_checks(src, out, dst, failed):
    ok, passed, problems = auto_checks(src, out, dst)
    if failed is None:
        assert ok and not problems
    else:
        assert not ok and any(p.startswith(failed) for p in problems)


# ------------------------------------------------------------ autopilot

def test_autopilot_translates_and_verifies_by_rules(tmp_path):
    e = env(tmp_path)
    w = e.pilot.run(new_auto(e)["work_id"])
    assert w["status"] == "verified"
    assert w["verified_by"] == f"rules:{e.rules.fingerprint()}"
    assert "target_script" in w["proof"]["checks"]
    # still valid after restart (the store accepts rules-verified works)
    again = WorkBoard(tmp_path / "work.json", None, tmp_path / "wp")
    assert again.get(w["work_id"])["status"] == "verified"


def test_bad_translation_goes_to_owner(tmp_path):
    e = env(tmp_path, answer="Привет")              # wrong alphabet for Polish
    w = e.pilot.run(new_auto(e)["work_id"])
    assert w["mode"] == "with_owner" and w["status"] == "result_ready"
    assert "target_script" in w["history"][-1]["reason"]
    with pytest.raises(WorkError):
        e.board.verify_by_rules(w["work_id"], rules_fingerprint=e.rules.fingerprint(), checks=["x"])


def test_changed_rules_send_work_to_owner(tmp_path):
    e = env(tmp_path)
    w = new_auto(e)
    e.rules.set("autonomous_max_chars", "250")
    e.rules.approve(confirmed_by_owner=True)
    w = e.pilot.run(w["work_id"])
    assert w["mode"] == "with_owner"


def test_stop_switch_stops_autopilot(tmp_path):
    e = env(tmp_path)
    w = new_auto(e)
    e.rules.stop()
    assert e.pilot.run(w["work_id"])["mode"] == "with_owner"


def test_no_llm_goes_to_owner(tmp_path):
    e = env(tmp_path)
    e.pilot.provider_getter = lambda: None
    w = e.pilot.run(new_auto(e)["work_id"])
    assert w["mode"] == "with_owner" and w["status"] == "in_progress"


def test_daily_counts_per_client(tmp_path):
    e = env(tmp_path)
    for _ in range(2):
        new_auto(e, client="c1")
    new_auto(e, client="c2")
    assert e.pilot.today_counts("c1") == (3, 2)
    assert e.pilot.decide("translation", 50, client="c1")[0]
    new_auto(e, client="c1")
    assert not e.pilot.decide("translation", 50, client="c1")[0]


def test_forged_rules_verification_in_file_is_detected(tmp_path):
    e = env(tmp_path)
    w = e.board.create("translation", "текст", origin="owner")      # with_owner work
    e.board.start(w["work_id"])
    e.board.submit_result(w["work_id"], "wynik")
    path = tmp_path / "work.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    item = data["works"][w["work_id"]]
    item["status"] = "verified"
    item["verified_by"] = "rules:abcdef123456"
    item["proof"]["verified_sha256"] = item["proof"]["result_sha256"]
    item["proof"]["checks"] = ["not_empty"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkStateError):
        WorkBoard(path, None, tmp_path / "wp")


# ------------------------------------------------------------ shell

def test_service_commands(tmp_path, capsys):
    from symbiont_core import Shell
    e = env(tmp_path)
    rules = ServiceRules(tmp_path / "fresh.json", e.journal)
    sym = SimpleNamespace(service_rules=rules, autopilot=Autopilot(rules, e.board, lambda: e.llm),
                          work_board=e.board, llm_provider=e.llm)
    shell = Shell(sym)
    shell._ask_owner = lambda q: "да"
    shell.execute("сервис")
    assert "правила не утверждены" in capsys.readouterr().out
    shell.execute("сервис утвердить")
    assert "payment_instructions" in capsys.readouterr().out and not rules.accepting()
    shell.execute("сервис настроить payment_instructions BLIK на мой номер")
    shell.execute("сервис утвердить")
    assert rules.accepting()
    shell.execute("сервис проба ka pl | Gamarjoba")
    out = capsys.readouterr().out
    assert "Проверки пройдены" in out and "Dzień dobry" in out
    shell.execute("сервис стоп тест")
    assert not rules.accepting()
    shell.execute("сервис проба ka pl | Gamarjoba")
    assert "Сам не возьмётся" in capsys.readouterr().out
