"""Autonomous active immunity (owner's design: it works on its own)."""

import time

import pytest

from core.immunity_worker import CHECKS, ImmunityWorker
from symbiont_core import Shell, Symbiont


class Journal:
    def __init__(self):
        self.events = []

    def append(self, event_type, payload):
        self.events.append((event_type, payload))


def make_worker(results, **kwargs):
    queue = list(results)

    def scan():
        item = queue.pop(0) if queue else {"errors": [], "integrity_fail": 0, "candidate_count": 0}
        if isinstance(item, Exception):
            raise item
        return item

    journal = Journal()
    return ImmunityWorker(scan, journal, **kwargs), journal


def test_quiet_first_run_raises_no_alert():
    worker, journal = make_worker([{"errors": [], "integrity_fail": 0, "candidate_count": 2}])
    worker.run_once()
    assert worker.pop_alerts() == []
    assert journal.events[-1][0] == "immunity.cycle.completed"


def test_new_candidates_since_last_run_raise_alert():
    worker, journal = make_worker([
        {"errors": [], "integrity_fail": 0, "candidate_count": 2},
        {"errors": [], "integrity_fail": 0, "candidate_count": 3},
    ])
    worker.run_once()
    worker.run_once()
    alerts = worker.pop_alerts()
    assert len(alerts) == 1 and "new_candidates" in alerts[0]["reason"]
    assert journal.events[-1][0] == "security.immunity.alert"


def test_integrity_failure_and_errors_raise_alert_immediately():
    worker, _ = make_worker([{"errors": ["SIS anchor failed"], "integrity_fail": 1, "candidate_count": 0}])
    worker.run_once()
    reason = worker.pop_alerts()[0]["reason"]
    assert "errors" in reason and "integrity_fail" in reason


def test_scan_exception_is_an_alert_not_a_crash():
    worker, _ = make_worker([RuntimeError("boom")])
    assert worker.run_once() is None
    assert worker.pop_alerts()[0]["reason"] == "scan_failed"
    assert "RuntimeError" in worker.status()["last_error"]


def test_background_loop_runs_and_stops():
    worker, _ = make_worker([], interval_seconds=0.05, first_delay_seconds=0.0)
    assert worker.start() is True
    deadline = time.time() + 2
    while worker.status()["runs"] < 2 and time.time() < deadline:
        time.sleep(0.01)
    assert worker.status()["runs"] >= 2
    assert worker.stop() is True
    assert worker.status()["running"] is False


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_IMMUNITY_AUTONOMOUS", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


def test_core_creates_but_does_not_start_worker(sym):
    assert sym.immunity_worker.status()["running"] is False


def test_owner_can_turn_autonomy_off_with_environment(sym, monkeypatch):
    monkeypatch.setenv("SYMBIONT_IMMUNITY_AUTONOMOUS", "0")
    assert sym.start_autonomous_immunity() is False
    assert sym.immunity_worker.status()["running"] is False


def test_started_worker_is_stopped_by_close(sym):
    assert sym.start_autonomous_immunity() is True
    assert sym.immunity_worker.status()["running"] is True
    assert sym.close() is True
    assert sym.immunity_worker.status()["running"] is False


def test_autonomous_cycle_is_read_only_and_summarised(sym):
    summary = sym._autonomous_immunity_scan()
    assert summary["errors"] == []
    assert summary["integrity_fail"] == 0
    assert summary["result"] == "reproduction_confirmed"


def test_shell_shows_alert_once(sym, capsys):
    sym.immunity_worker._alert("integrity_fail", {"candidate_count": 0, "integrity_fail": 1})
    shell = Shell(sym)
    shell._show_immunity_alerts()
    assert "ВНИМАНИЕ" in capsys.readouterr().out
    shell._show_immunity_alerts()
    assert capsys.readouterr().out == ""


# ============================================================ сломанная проверка и находка PGI не молчат

QUIET = {"errors": [], "integrity_fail": 0, "candidate_count": 0}


def told(sym, capsys, *summaries):
    worker, _ = make_worker([{**QUIET, **summary} for summary in summaries])
    sym.immunity_worker, said = worker, []
    for _ in summaries:
        worker.run_once()
        capsys.readouterr()
        Shell(sym)._show_immunity_alerts()
        said.append(capsys.readouterr().out)
    return said


@pytest.mark.parametrize("key, words", [(key, what) for key, what in CHECKS.items() if key != "sar_error"])
def test_a_check_that_could_not_run_is_news_once(sym, capsys, key, words):
    broken = {key: "RuntimeError"}
    first, second, third, fourth = told(sym, capsys, broken, broken, {}, broken)
    assert "не выполнилась" in first and f"{words}: RuntimeError" in first
    assert second == third == "" and first == fourth


def test_a_broken_sar_is_news(sym, capsys):
    assert "SAR: KeyError" in told(sym, capsys, {"sar": {"error": "KeyError"}})[0]


def test_a_contract_broken_since_the_last_cycle_is_news_once(sym, capsys):
    old = [f"memory_vault->event_journal|m-{n}|EVENT_WITHOUT_RECORD" for n in range(3)]
    new = "immune_memory->sis_anchor_ledger|e-2|EVIDENCE_NOT_ANCHORED"
    first, second, third = told(sym, capsys, {"pgi_findings": old}, {"pgi_findings": old}, {"pgi_findings": [new, *old]})
    assert "журнал помнит запись, которой в памяти нет, хотя её никто не забывал (3)" in first and "pgi все" in first
    assert second == "" and "без печати SIS" in third and "журнал помнит" not in third


def test_every_failure_the_scan_can_name_reaches_the_owner():
    """Новая проверка в цикле пишет ошибку в summary["…_error"]: тогда ей нужно и имя в CHECKS."""
    import inspect
    import re
    named = set(re.findall(r'summary\["(\w+_error)"\]', inspect.getsource(Symbiont._autonomous_immunity_scan)))
    assert named == set(CHECKS) - {"sar_error"}


def test_a_rolled_back_journal_is_news(tmp_path, monkeypatch, capsys):
    """Журнал вернули к старой копии вместе с его отметкой. PGI это находил и раньше, но молча."""
    monkeypatch.chdir(tmp_path)
    root, names = tmp_path / "s", ("events.log", "events.log.highwater")
    Symbiont(root=root, show_recovery_phrase=False).close()
    old = {name: (root / name).read_bytes() for name in names}
    s = Symbiont(root=root, show_recovery_phrase=False)
    s.converse("Аптечка на верхней полке")
    s.canaries.check(s.canaries.values()["api_key"], "exit.remote_llm")
    s.close()
    for name in names:
        (root / name).write_bytes(old[name])
    s = Symbiont(root=root, show_recovery_phrase=False)
    try:
        s.immunity_worker.pop_alerts()
        summary = s._autonomous_immunity_scan()
        assert not summary.get("pgi_error") and summary["pgi_suspicions"] >= 2
        said = told(s, capsys, summary)[0]
        assert "похоже на откат журнала" in said and "|" not in said
    finally:
        s.close()


def test_every_problem_pgi_can_name_has_plain_words():
    import re
    from pathlib import Path
    from pgi.contracts.integration_chain import EXPLAIN_RU
    folder = Path(__file__).resolve().parents[1] / "pgi" / "contracts"
    for name in ("memory_journal", "immune_chain", "permission_chain", "continuity_chain"):
        text = (folder / f"{name}.py").read_text(encoding="utf-8")
        for found in re.finditer(r"TransitionStatus\.(DEVIATION|VIOLATION|SUSPECTED)[^\n]*(\n[^\n]*){0,2}", text):
            for reason in re.findall(r'"([A-Z][A-Z_]{5,})"', found.group(0))[:1]:
                assert reason in EXPLAIN_RU or reason == "DELIVERED_LATE", (name, reason)
