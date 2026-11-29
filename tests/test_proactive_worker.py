import threading
import time

from symbiont_core import ProactiveWorker


class FakeJournal:
    def __init__(self):
        self.events = []
        self.lock = threading.Lock()

    def append(self, event, payload):
        with self.lock:
            self.events.append((event, payload))


class FakeMind:
    def __init__(self, fail_first=False):
        self.proactive = True
        self.calls = 0
        self.fail_first = fail_first
        self.called = threading.Event()

    def think_proactive(self):
        self.calls += 1
        self.called.set()
        if self.fail_first and self.calls == 1:
            raise RuntimeError("test failure")
        return "reflection"


def test_worker_waits_for_interval_and_stops_cleanly():
    journal = FakeJournal()
    mind = FakeMind()
    worker = ProactiveWorker(mind, journal, interval_seconds=0.05)

    assert worker.start() is True
    assert mind.calls == 0  # no immediate unsolicited reflection
    assert mind.called.wait(1.0)
    assert worker.stop() is True
    assert worker.status()["running"] is False
    assert mind.calls >= 1


def test_worker_skips_cycles_when_proactive_is_disabled():
    journal = FakeJournal()
    mind = FakeMind()
    mind.proactive = False
    worker = ProactiveWorker(mind, journal, interval_seconds=0.02)

    worker.start()
    time.sleep(0.07)
    assert worker.stop() is True
    assert mind.calls == 0


def test_worker_isolates_cycle_errors_and_continues():
    journal = FakeJournal()
    mind = FakeMind(fail_first=True)
    worker = ProactiveWorker(mind, journal, interval_seconds=0.02)

    worker.start()
    deadline = time.monotonic() + 1.0
    while mind.calls < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    worker.stop()

    assert mind.calls >= 2
    assert any(event == "cognition.proactive_cycle.failed" for event, _ in journal.events)
    assert any(event == "cognition.proactive_cycle.completed" for event, _ in journal.events)


def test_symbiont_proactive_toggle_controls_worker_and_close_stops_it(tmp_path):
    from symbiont_core import Symbiont

    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.proactive_worker.interval_seconds = 0.02
        assert sym.mind.set_proactive(True) is True
        assert sym.proactive_worker.status()["running"] is True
        assert sym.mind.set_proactive(False) is False
        assert sym.proactive_worker.status()["running"] is False
        assert sym.mind.set_proactive(True) is True
        assert sym.proactive_worker.status()["running"] is True
    finally:
        assert sym.close() is True
    assert sym.proactive_worker.status()["running"] is False
