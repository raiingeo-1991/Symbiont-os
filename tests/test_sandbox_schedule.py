"""Иммунитет сам гоняет полигон: по расписанию, в отдельном процессе, тревога только об ухудшении."""
import json
import os
import shutil
from types import SimpleNamespace

from core.immunity_worker import ImmunityWorker
from pgi.sandbox.schedule import PROJECT, SandboxSchedule, code_fingerprint


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def report(statuses, change=None):
    return {"passed": sum(s == "PASS" for s in statuses.values()), "total": len(statuses),
            "results": [{"sid": k, "status": v} for k, v in statuses.items()],
            "compared_with_previous": change}


class Journal:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append((kind, payload))


def small_project(tmp_path):
    project = tmp_path / "project"
    for folder in ("core", "gateway", "pgi"):
        (project / folder).mkdir(parents=True)
    (project / "core" / "a.py").write_text("x = 1\n")
    (project / "symbiont_core.py").write_text("# core\n")
    return project


def test_runs_first_then_on_code_change_then_daily(tmp_path):
    project, clock = small_project(tmp_path), Clock()
    sched = SandboxSchedule(tmp_path / "data", project=project, clock=clock,
                            runner=lambda: report({"A": "PASS"}))
    assert sched.due() == (True, "first")
    assert sched.run()["why"] == "first"
    assert sched.due() == (False, "") and sched.run() is None
    (project / "core" / "a.py").write_text("x = 2\n")             # код изменился
    assert sched.due() == (True, "code_changed")
    sched.run()
    clock.t += 24 * 3600
    assert sched.due() == (True, "daily")


def test_data_and_tests_do_not_count_as_code(tmp_path):
    project = small_project(tmp_path)
    before = code_fingerprint(project)
    (project / "tests").mkdir()
    (project / "tests" / "t.py").write_text("pass\n")
    (project / "core" / "notes.json").write_text("{}")
    assert code_fingerprint(project) == before


def test_only_what_got_worse_is_news(tmp_path):
    project = small_project(tmp_path)
    runs = iter([report({"A": "PASS", "B": "BLIND SPOT"}),                       # первый прогон
                 report({"A": "PASS", "B": "BLIND SPOT"}, {"worse": [], "better": [], "new": []}),
                 report({"A": "FAIL", "B": "BLIND SPOT"}, {"worse": ["A"], "better": [], "new": []})])
    sched = SandboxSchedule(tmp_path / "data", project=project, runner=lambda: next(runs))
    assert sched.run(force=True)["worse"] == [{"sid": "B", "status": "BLIND SPOT"}]
    assert sched.run(force=True)["worse"] == []                                 # то же самое — не новость
    assert sched.run(force=True)["worse"] == [{"sid": "A", "status": "FAIL"}]


def test_a_broken_drill_is_reported_and_not_retried_every_cycle(tmp_path):
    project = small_project(tmp_path)

    def broken():
        raise TimeoutError()
    sched = SandboxSchedule(tmp_path / "data", project=project, runner=broken)
    assert sched.run() == {"ran": False, "why": "first", "error": "TimeoutError"}
    assert sched.run() is None


def test_real_drill_runs_in_a_child_process(tmp_path):
    seen = {}
    sched = SandboxSchedule(tmp_path / "data")

    def spy():
        result = sched._subprocess()
        seen.update(result)
        return result
    sched.runner = spy
    summary = sched.run()
    assert summary["ran"] and summary["passed"] == summary["total"] and summary["worse"] == []
    assert seen["pid"] != os.getpid()                                           # не наш процесс
    assert list((tmp_path / "data" / "sandbox_runs").glob("run-*.json"))


def test_worker_alerts_on_worse_and_on_a_broken_drill():
    for drill, alert in (({"ran": True, "worse": [{"sid": "IS-002", "status": "BLIND SPOT"}]}, True),
                         ({"ran": True, "worse": []}, False),
                         ({"ran": False, "error": "TimeoutError"}, True)):
        worker = ImmunityWorker(lambda: {"sandbox": drill}, Journal())
        worker.run_once()
        alerts = worker.pop_alerts()
        assert bool(alerts) == alert
        if alert:
            assert alerts[0]["reason"] == "sandbox" and alerts[0]["sandbox"]


def test_shell_shows_the_drill_alert(capsys):
    from symbiont_core import Shell
    alerts = [{"reason": "sandbox", "sandbox": {"worse": [{"sid": "IS-002", "status": "BLIND SPOT"}]}}]
    fake = SimpleNamespace(sym=SimpleNamespace(immunity_worker=SimpleNamespace(pop_alerts=lambda: alerts)))
    Shell._show_immunity_alerts(fake)
    out = capsys.readouterr().out
    assert "защита стала хуже" in out and "IS-002: BLIND SPOT" in out and "pgi полигон" in out
    assert "ВНИМАНИЕ" not in out
