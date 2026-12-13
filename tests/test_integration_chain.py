"""Иммунитет следит за стыками компонентов: каждый прошлый класс ошибок воспроизводится
здесь, и проверка обязана его поймать. Живые файлы при этом не меняются."""
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from core.autopilot import Autopilot
from core.economy import Economy
from core.event_journal import EventJournal
from core.immunity_worker import ImmunityWorker
from core.income_ledger import IncomeLedger
from core.mandates import MandateBook
from core.permission_gate import PermissionGate
from core.service_desk import ServiceDesk
from core.service_rules import ServiceRules, _digest
from core.work import WorkBoard
from pgi.contracts import IntegrationChainProbe
from pgi.contracts.integration_chain import explain, finding_keys


def healthy(tmp_path):
    root = tmp_path / "sim"
    journal = EventJournal(tmp_path / "events.log")
    rules = ServiceRules(root / "service_rules.json", journal)
    rules.set("payment_instructions", "BLIK")
    rules.approve(confirmed_by_owner=True)
    board = WorkBoard(root / "work.json", journal, root / "wp")
    income = IncomeLedger(root / "income.json", journal)
    income.threshold = {"cents": 1600, "currency": "PLN", "days": 14}
    desk = ServiceDesk(root, rules, board, Autopilot(rules, board, lambda: None, journal), income, journal)
    mandates = MandateBook(root / "mandates.json", journal)
    economy = Economy(root / "economy.json", journal)
    sym = SimpleNamespace(root=root, journal=journal, service_rules=rules, service_desk=desk,
                          income=income, permissions=PermissionGate(), mandates=mandates,
                          p2p=SimpleNamespace(running=False, last_start_denial=None),
                          llm_provider=object(), night_review=None, economy=economy,
                          translation_memory=None)
    return sym


def problems(sym, now=None):
    return finding_keys(IntegrationChainProbe.from_symbiont(sym).check(now=now))


def test_healthy_system_has_no_findings(tmp_path):
    sym = healthy(tmp_path)
    report = IntegrationChainProbe.from_symbiont(sym).check()
    assert report["status"] in ("PASS", "NOT_APPLICABLE") and finding_keys(report) == []


def test_catches_approval_lost_on_restart_and_leaves_live_files_alone(tmp_path):
    """12 декабря: правила пересортировывались при загрузке — утверждение слетало."""
    sym = healthy(tmp_path)
    rules = sym.service_rules
    rules.rules["languages"] = ["ru", "ka", "az", "tr", "en", "pl"]       # порядок «до загрузки»
    rules.approved = {"sha256": _digest(rules.rules), "at": "x"}
    rules._save()
    before = rules.path.read_bytes()
    assert "persisted_state->reload|service_rules|FINGERPRINT_CHANGES_ON_RELOAD" in problems(sym)
    assert rules.path.read_bytes() == before


def test_catches_mandate_approval_lost_on_restart(tmp_path):
    sym = healthy(tmp_path)
    sym.mandates.configure("client_replies")
    sym.mandates.approve("client_replies", confirmed_by_owner=True)
    data = json.loads(sym.mandates.path.read_text(encoding="utf-8"))
    data["mandates"]["client_replies"]["daily_limit"] = 99            # файл изменён в обход владельца
    sym.mandates.path.write_text(json.dumps(data), encoding="utf-8")
    assert "persisted_state->reload|mandates|APPROVAL_LOST_ON_RELOAD" in problems(sym)


def test_catches_currency_mismatch(tmp_path):
    """13 декабря: цель в USD, сервис в PLN — доход никогда не засчитывался."""
    sym = healthy(tmp_path)
    sym.income.threshold = {"cents": 400, "currency": "USD", "days": 14}
    assert "service->income_threshold|None|THRESHOLD_CURRENCY_DIFFERS" in problems(sym)


def test_catches_permitted_network_that_never_started(tmp_path):
    """13 декабря: P2P не мог запуститься после разрешений владельца."""
    sym = healthy(tmp_path)
    sym.permissions.allow("network_send")
    sym.permissions.allow("network_receive")
    assert "permissions->p2p|None|P2P_PERMITTED_NOT_RUNNING" in problems(sym)
    sym.p2p.running = True
    assert problems(sym) == []


def test_catches_stuck_gateway_queues_and_waiting_payments(tmp_path):
    sym = healthy(tmp_path)
    desk = sym.service_desk
    old = time.time() - 3600
    for folder in (desk.inbox, desk.outbox):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "old.json"
        path.write_text("{}", encoding="utf-8")
        os.utime(path, (old, old))
    found = problems(sym)
    assert "service->gateway|inbox|INBOX_NOT_PROCESSED" in found
    assert "service->gateway|outbox|OUTBOX_NOT_DELIVERED" in found

    w = desk.handle({"type": "order", "client": "c" * 16, "src": "ru", "dst": "pl", "text": "x" * 500})
    claims = {w["work_id"]: {"ref": "BLIK1", "at": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()}}
    desk._save_claims(claims)
    assert "service->gateway|payment_claims|PAYMENT_CLAIM_WAITING" in problems(sym)


def test_catches_autopilot_without_model(tmp_path):
    sym = healthy(tmp_path)
    sym.llm_provider = None
    assert "service->llm|None|AUTOPILOT_WITHOUT_LLM" in problems(sym)


def test_catches_broken_wallet(tmp_path):
    """13 декабря: бесконечность в кошельке — Сим не запускался."""
    sym = healthy(tmp_path)
    sym.economy.wallet.balance = float("inf")
    assert "economy->disk|wallet|WALLET_NOT_FINITE" in problems(sym)


def test_catches_mandate_problems(tmp_path):
    sym = healthy(tmp_path)
    clock = lambda: date.today()
    sym.mandates.today = clock
    sym.mandates.configure("night_review", 1, 2)
    sym.mandates.approve("night_review", confirmed_by_owner=True)
    found = problems(sym)
    assert "mandate->worker|night_review|NIGHT_REVIEW_WORKER_STOPPED" in found
    assert "mandate->worker|night_review|MANDATE_EXPIRES_SOON" in found
    sym.night_review = SimpleNamespace(running=lambda: True)
    assert "mandate->worker|night_review|NIGHT_REVIEW_WORKER_STOPPED" not in problems(sym)


def test_catches_quarantined_state(tmp_path):
    sym = healthy(tmp_path)
    sym.mandates.quarantined = "mandates.json.corrupt"
    assert "state_file->quarantine|mandates|STATE_FILE_QUARANTINED" in problems(sym)


def test_one_broken_check_does_not_blind_the_others(tmp_path):
    sym = healthy(tmp_path)
    sym.income.threshold = {"cents": 400, "currency": "USD", "days": 14}
    sym.permissions = SimpleNamespace(check=lambda cap: 1 / 0)
    found = problems(sym)
    assert "service->income_threshold|None|THRESHOLD_CURRENCY_DIFFERS" in found


def test_owner_gets_plain_russian(tmp_path):
    text = explain("service->income_threshold|None|THRESHOLD_CURRENCY_DIFFERS")
    assert "валюте" in text and "None" not in text


def test_immune_worker_alerts_only_on_new_broken_joints(tmp_path):
    summaries = iter([
        {"integration_findings": []},
        {"integration_findings": ["service->llm|None|AUTOPILOT_WITHOUT_LLM"]},
        {"integration_findings": ["service->llm|None|AUTOPILOT_WITHOUT_LLM"]},
    ])
    worker = ImmunityWorker(lambda: next(summaries), EventJournal(tmp_path / "events.log"))
    worker.run_once()
    assert worker.pop_alerts() == []
    worker.run_once()
    alerts = worker.pop_alerts()
    assert alerts and alerts[0]["reason"] == "integration"
    assert alerts[0]["integration"] == ["service->llm|None|AUTOPILOT_WITHOUT_LLM"]
    worker.run_once()
    assert worker.pop_alerts() == []
