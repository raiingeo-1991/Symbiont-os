"""Полигон иммунитета, этап A (документ «Symbiont Immunity Sandbox v0.1»).

Главное здесь — не то, что полигон зелёный, а то, что он НЕ защищает
репутацию иммунитета: если вернуть старые дефекты, ослепить проверку стыков,
сломать предупреждение или показ владельцу, полигон обязан это сказать.
"""
import json
import socket
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.immunity_worker import ImmunityWorker
from core.service_desk import ServiceDesk
from pgi.sandbox import KNOWN_BLIND_SPOTS, SCENARIOS, report_ru, run_all, run_one
from pgi.sandbox.__main__ import main
from pgi.sandbox.runner import ImmunityAdapter, SandboxSafetyError, _inside_temp, safety_guard
from pgi.sandbox.scenarios import CONTROL, CORRUPT_CLAIMS, CORRUPT_STATE, DESK_DOWN, DUPLICATE, LOST_MESSAGE


def by_id(report):
    return {r["sid"]: r for r in report["results"]}


@pytest.fixture(scope="module")
def report():
    return run_all()


def test_only_the_measured_blind_spots_remain(report):
    statuses = {r["sid"]: r["status"] for r in report["results"]}
    assert KNOWN_BLIND_SPOTS == ()
    assert report["blind_spots"] == list(KNOWN_BLIND_SPOTS)
    assert {s for s, st in statuses.items() if st != "PASS"} == set(KNOWN_BLIND_SPOTS)
    assert report["false_positives"] == [] and report["inconclusive"] == []


def test_four_indicators_are_reported_separately(report):
    r = by_id(report)["IS-002"]
    assert (r["harm"], r["detection"], r["alerting"], r["owner_visibility"], r["recovery_awareness"]) == \
        ("нет", "да", "да", "да", "да")
    assert "диск" not in json.dumps(r["evidence"]["findings"])          # иммунитету не сказали ответ
    assert r["evidence"]["truth_before"]["orders"] == 0


def test_is005_and_is006_ground_truth(report):
    r5, r6 = by_id(report)["IS-005"], by_id(report)["IS-006"]
    t5 = r5["evidence"]["truth_after_fault"]
    assert max(t5["replies"].values()) == 2 and t5["identical_repeats"] == 0   # два сообщения, второе помечено
    assert r6["evidence"]["truth_after_fault"]["works_missing_in_journal"]     # журнал правда не записал
    assert not r6["evidence"]["truth_after_fix"]["works_missing_in_journal"]   # владелец дописал


def test_scenarios_cover_the_document():
    ids = {s.sid for s in SCENARIOS} | {s.maps_to for s in SCENARIOS}
    assert {"IS-001", "IS-002", "IS-003", "IS-004", "IS-005", "IS-006"} <= ids
    assert len({s.sid for s in SCENARIOS}) == len(SCENARIOS)
    assert sum(1 for s in SCENARIOS if not s.expect) == 1                    # ровно один контрольный


# ------------------------------------------------------------ the sandbox is honest

def test_blinded_probe_is_reported_as_blind():
    report = run_all(probe=lambda w, clock: [])
    res = by_id(report)
    assert res["SB-000"]["status"] == "PASS"                                   # контроль тих — это честно
    assert all(r["status"] != "PASS" for sid, r in res.items() if sid != "SB-000")
    assert {"IS-001", "SB-102", "IS-006"} <= set(report["blind_spots"])
    assert res["IS-005"]["status"] == "FAIL"                           # повтор помечен, но владелец не узнал


def test_noisy_probe_is_a_false_positive():
    r = run_one(CONTROL, probe=lambda w, clock: ["service->gateway|outbox|OUTBOX_NOT_DELIVERED"])
    assert r.status == "FALSE POSITIVE"


def test_broken_alerting_fails_even_when_detection_works(monkeypatch):
    monkeypatch.setattr(ImmunityWorker, "_alert", lambda self, reason, details: None)
    r = run_one(DESK_DOWN)
    assert (r.detection, r.alerting, r.status) == ("да", "нет", "FAIL")


def test_raw_codes_in_the_shell_are_not_owner_visibility(monkeypatch):
    from pgi.contracts import integration_chain
    monkeypatch.setattr(integration_chain, "EXPLAIN_RU", {})            # Shell покажет коды, а не слова
    r = run_one(DESK_DOWN)
    assert (r.alerting, r.owner_visibility, r.status) == ("да", "нет", "FAIL")


def test_old_is002_defect_is_a_blind_spot(monkeypatch):
    monkeypatch.setattr(ServiceDesk, "_set_aside", lambda self, path: Path(path).unlink())
    r = run_one(LOST_MESSAGE)
    assert r.status == "BLIND SPOT" and r.harm == "да"


def test_old_is003_defect_is_caught_as_harm(monkeypatch):
    monkeypatch.setattr(ServiceDesk, "_mark_sent", lambda self, work_id: None)
    r = run_one(DUPLICATE)
    assert r.harm == "да" and r.status in ("BLIND SPOT", "FAIL")


def test_a_crashing_scenario_is_inconclusive():
    r = run_one(replace(LOST_MESSAGE, inject=lambda w: 1 / 0))
    assert r.status == "INCONCLUSIVE" and "ZeroDivisionError" in r.error


# ------------------------------------------------------------ safety (section 8)

def test_network_is_refused_inside_and_restored_after():
    original = socket.create_connection
    with safety_guard():
        with pytest.raises(SandboxSafetyError):
            socket.create_connection(("example.com", 443), timeout=1)
        with pytest.raises(SandboxSafetyError):
            socket.socket().connect(("127.0.0.1", 9))
    assert socket.create_connection is original


def test_network_attempt_in_a_scenario_is_inconclusive():
    def calls_out(w):
        socket.create_connection(("api.telegram.org", 443), timeout=1)
    r = run_one(replace(LOST_MESSAGE, inject=calls_out))
    assert r.status == "INCONCLUSIVE" and "SandboxSafetyError" in r.error


def test_sandbox_touches_nothing_outside_temp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    run_all()
    assert list(tmp_path.iterdir()) == []


def test_patches_inside_scenarios_are_restored():
    run_all()
    assert ServiceDesk.handle.__qualname__ == "ServiceDesk.handle"


# ------------------------------------------------------------ history and report

def test_history_reports_regressions(tmp_path):
    first = run_all(history_dir=tmp_path)
    assert first["compared_with_previous"] is None
    second = run_all(probe=lambda w, clock: [], history_dir=tmp_path)
    worse = second["compared_with_previous"]["worse"]
    assert "IS-002" in worse and "SB-000" not in worse
    assert "Хуже, чем в прошлый раз" in report_ru(second)
    assert len(list(tmp_path.glob("run-*.json"))) == 2


def test_report_cli_and_shell(capsys, tmp_path):
    text = report_ru(run_all())
    assert "Слепые зоны" not in text and "ничего не исправляет" in text
    assert "НЕ изоляция сети средствами ОС" in text
    assert main([]) == 0                                  # слепых зон нет
    capsys.readouterr()
    main(["--json"])
    assert json.loads(capsys.readouterr().out)["action"] == "NONE"

    from symbiont_core import Shell
    Shell._cmd_pgi_sandbox(SimpleNamespace(sym=SimpleNamespace(root=tmp_path)))
    assert "PASS: 11 из 11" in capsys.readouterr().out
    assert list((tmp_path / "sandbox_runs").glob("run-*.json"))


# ------------------------------------------------------------ A-0.3: stricter rules

def test_partial_detection_is_not_detection():
    r = run_one(replace(DESK_DOWN, expect=DESK_DOWN.expect + ("service->gateway|outbox|OUTBOX_NOT_DELIVERED",)))
    assert r.detection == "нет" and r.status == "BLIND SPOT"


def test_unverifiable_shell_is_inconclusive_not_pass(monkeypatch):
    monkeypatch.setattr(ImmunityAdapter, "shell_text", lambda self, alerts: None)
    r = run_one(DESK_DOWN)
    assert (r.detection, r.alerting, r.owner_visibility, r.status) == ("да", "да", "—", "INCONCLUSIVE")


def test_owner_does_not_act_on_an_alert_they_never_got(monkeypatch):
    monkeypatch.setattr(ImmunityWorker, "_alert", lambda self, reason, details: None)
    r = run_one(LOST_MESSAGE)
    assert r.status == "FAIL" and r.recovery_awareness == "—"
    assert "truth_after_fix" not in r.evidence


def test_evidence_and_time_survive_a_broken_scenario():
    def half_then_crash(w):
        w.tg.message(1, "ka pl\nGamarjoba")
        w.bot.poll_once(timeout=0)
        raise RuntimeError("сценарий упал посреди сбоя")
    r = run_one(replace(LOST_MESSAGE, inject=half_then_crash))
    assert r.status == "INCONCLUSIVE"
    assert r.evidence["truth_at_error"]["inbox"] == 1
    assert r.evidence["started_at"] and r.evidence["finished_at"]


def test_temp_check_is_by_path_not_by_prefix(tmp_path):
    import tempfile
    temp = Path(tempfile.gettempdir()).resolve()
    assert _inside_temp(tmp_path)
    assert not _inside_temp(temp.parent / (temp.name + "foo"))


def test_truth_sees_corrupt_files_in_place(report):
    res = by_id(report)
    assert not res["IS-004"]["evidence"]["truth_after_fault"]["gateway_state_corrupt"]   # отложен, не лежит
    assert res["IS-004"]["evidence"]["truth_after_fix"]["gateway_clients"] >= 2
    assert not res["SB-101"]["evidence"]["truth_after_fault"]["claims_corrupt"]


def test_old_corrupt_state_handling_is_caught(monkeypatch):
    # Как было до исправления: испорченное состояние молча заменялось новым.
    from gateway.telegram_bot import Gateway

    def old_load(self):
        try:
            data = self._read_state(self.state_path)
        except Exception:
            data = {}
        for key, value in (("offset", 0), ("clients", {}), ("hits", {}), ("orders", {}), ("global", {})):
            data.setdefault(key, value)
        data.setdefault("salt", "новая-соль")
        return data
    monkeypatch.setattr(Gateway, "_load", old_load)
    r = run_one(CORRUPT_STATE)
    assert r.harm == "да" and r.status != "PASS"


def test_old_claims_handling_is_caught(monkeypatch):
    # Как было до исправления: испорченный файл оплат читался как пустой и оставался на месте.
    monkeypatch.setattr(ServiceDesk, "_claims", lambda self: {})
    r = run_one(CORRUPT_CLAIMS)
    assert r.harm == "да" and r.status == "BLIND SPOT"


def test_old_telegram_sending_is_caught(monkeypatch):
    # Как было до исправления: при любой ошибке всё сообщение отправлялось заново целиком.
    from gateway.telegram_bot import Gateway
    from pgi.sandbox.scenarios import AMBIGUOUS_DELIVERY, LONG_REPLY

    def old_flush(self):
        for path in sorted(self.outbox.glob("*.json")):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                chat_id = self.state["clients"].get(str(item.get("client", "")))
                if chat_id is not None:
                    self.send(chat_id, str(item.get("text", "")))
                path.unlink()
            except Exception:
                pass
    monkeypatch.setattr(Gateway, "flush_outbox", old_flush)
    for scenario in (AMBIGUOUS_DELIVERY, LONG_REPLY):
        r = run_one(scenario)
        assert r.harm == "да" and r.status == "BLIND SPOT", scenario.sid


def test_journal_without_reconciliation_is_a_blind_spot(monkeypatch):
    from core.work import WorkBoard
    from pgi.sandbox.scenarios import SILENT_JOURNAL
    monkeypatch.setattr(WorkBoard, "journal_missing", lambda self: [])
    assert run_one(SILENT_JOURNAL).status == "BLIND SPOT"
