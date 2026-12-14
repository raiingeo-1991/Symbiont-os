"""Перебор сбоев по стыкам: Сим сам портит данные между записью и чтением
и проверяет закон «испорченное не проглатывается молча».
"""
import io
import json
import os
from types import SimpleNamespace

import pytest

from pgi.sandbox.fuzz import KNOWN_VIOLATIONS, fuzz_all, fuzz_one, main, report_ru


@pytest.fixture(scope="module")
def report():
    return fuzz_all()


def by(report):
    return {r["resource"]: r for r in report["results"]}


def test_only_the_measured_violations_remain(report):
    assert sorted(report["violations"]) == sorted(KNOWN_VIOLATIONS)


def test_the_three_found_holes_are_closed(report):
    res = by(report)
    for resource in ("service_rules.json", "wp/*/input", "gateway/bot_state.json"):
        assert res[resource]["outcome"] == "KEPT", resource
        assert ".corrupt-" in res[resource]["kept_at"][0], resource
        assert res[resource]["immunity_noticed"] is True, resource


def test_what_we_fixed_holds_under_the_fuzzer(report):
    res = by(report)
    assert res["gateway/inbox/*.json"]["outcome"] == "KEPT"           # IS-002: в failed/
    assert res["gateway/inbox/*.json"]["kept_at"][0].startswith("sim/gateway/inbox/failed/")
    assert res["work.json"]["outcome"] == res["income.json"]["outcome"] == "LOUD"
    assert res["wp/*/result"]["outcome"] != "DELIVERED"                 # хэш перевода сверяется


def test_untested_joints_are_said_out_loud(report):
    assert "gateway/deliveries.json" in report["not_reached"]
    assert "Не испытаны" in report_ru(report)


def test_a_silent_swallow_is_caught(monkeypatch):
    # Подложим поломку: журнал дохода при порче тихо начинает с нуля.
    from core import income_ledger
    real = income_ledger.IncomeLedger._load if hasattr(income_ledger.IncomeLedger, "_load") else None
    if real is None:
        pytest.skip("IncomeLedger has no _load")

    def swallow(self, *args, **kwargs):
        try:
            return real(self, *args, **kwargs)
        except Exception:
            return None
    monkeypatch.setattr(income_ledger.IncomeLedger, "_load", swallow)
    r = fuzz_one("income.json")
    assert r["outcome"] in ("SILENT_LEFT", "SILENT_LOST")


def test_old_inbox_behaviour_is_a_violation(monkeypatch):
    from pathlib import Path
    from core.service_desk import ServiceDesk
    monkeypatch.setattr(ServiceDesk, "_set_aside", lambda self, path: Path(path).unlink())
    assert fuzz_one("gateway/inbox/*.json")["outcome"] in ("SILENT_LOST", "SILENT_LEFT")


def test_hooks_are_restored():
    real = io.open, os.replace
    fuzz_one("work.json")
    assert (io.open, os.replace) == real


def test_cli_and_shell(capsys):
    assert main([]) == 0                                  # нарушений нет
    assert "Нарушений закона нет" in capsys.readouterr().out
    main(["--json"])
    assert json.loads(capsys.readouterr().out)["action"] == "NONE"
    from symbiont_core import Shell
    Shell._cmd_pgi_joint_map(SimpleNamespace(), module="pgi.sandbox.fuzz", title="перебор сбоев по стыкам")
    assert "service_rules.json" in capsys.readouterr().out


def test_old_behaviour_of_each_fix_is_caught_again(monkeypatch):
    # Вернуть каждую из трёх дыр по очереди — перебор обязан снова её увидеть.
    from core import service_rules, work
    from gateway import telegram_bot
    import copy

    def old_load(self):                       # как было: сброс и остановка, файл остаётся на месте
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.rules.update({k: v for k, v in (data.get("rules") or {}).items() if k in self.rules})
            self.approved = data.get("approved")
        except Exception as exc:
            self.load_error = str(exc)
            self.rules = copy.deepcopy(service_rules.DEFAULTS)
            self.rules["stopped"] = True
            self.approved = None
    monkeypatch.setattr(service_rules.ServiceRules, "_load", old_load)
    assert fuzz_one("service_rules.json")["outcome"] in ("SILENT_LEFT", "SILENT_LOST")
    monkeypatch.undo()
    monkeypatch.setattr(work.WorkBoard, "_read_private",
                        lambda self, wid, name: self.private_path(wid, name).read_bytes())
    assert fuzz_one("wp/*/input")["outcome"] in ("SILENT_LEFT", "SILENT_LOST")
    monkeypatch.undo()
    monkeypatch.setattr(telegram_bot, "quarantine_file", lambda path: None)
    assert fuzz_one("gateway/bot_state.json")["outcome"] in ("SILENT_LEFT", "SILENT_LOST")
