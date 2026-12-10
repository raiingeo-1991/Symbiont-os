"""Autonomous active immunity (owner's design: it works on its own)."""

import time

import pytest

from core.immunity_worker import ImmunityWorker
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
