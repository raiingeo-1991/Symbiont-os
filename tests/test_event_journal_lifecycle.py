import symbiont_core as core


class _Identity:
    def id(self):
        return "journal-lifecycle-test"


class _Resource:
    def close(self):
        return True


class _Stopper:
    def stop(self):
        return True


def _shutdown_core(tmp_path, journal, listener):
    obj = object.__new__(core.Symbiont)
    obj._shutdown_lock = core.threading.RLock()
    obj._shutdown_complete = False
    obj._shutdown_event_written = False
    obj._shutdown_closed_components = set()
    obj._shutdown_listeners_removed = False
    obj._journal_subscriptions = [listener]
    obj.journal = journal
    obj.identity = _Identity()
    obj.listener = _Stopper()
    obj.p2p = _Stopper()
    obj.proactive_worker = None
    obj.sis_integrity = _Resource()
    obj.immune_memory = _Resource()
    obj.memory = _Resource()
    obj.continuity_shadow = None
    return obj


def test_remove_listener_is_idempotent_and_prevents_future_callbacks(tmp_path):
    journal = core.EventJournal(tmp_path / "events.log")
    seen = []

    def observer(event):
        seen.append(event["type"])

    assert journal.add_listener(observer) is observer
    journal.append("before", {})
    assert seen == ["before"]

    assert journal.remove_listener(observer) is True
    assert journal.remove_listener(observer) is False
    journal.append("after", {})
    assert seen == ["before"]


def test_shutdown_event_is_delivered_then_core_observer_is_detached(tmp_path):
    journal = core.EventJournal(tmp_path / "events.log")
    seen = []

    def observer(event):
        seen.append(event["type"])

    journal.add_listener(observer)
    obj = _shutdown_core(tmp_path, journal, observer)

    assert obj.close() is True
    assert seen == ["symbiont.shutdown"]
    assert observer not in journal._listeners

    journal.append("after.shutdown", {})
    assert seen == ["symbiont.shutdown"]


def test_shutdown_listener_detachment_is_not_repeated_on_close_retry(tmp_path):
    journal = core.EventJournal(tmp_path / "events.log")
    seen = []

    def observer(event):
        seen.append(event["type"])

    journal.add_listener(observer)
    obj = _shutdown_core(tmp_path, journal, observer)

    class FailOnce:
        def __init__(self):
            self.calls = 0

        def close(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary close failure")

    resource = FailOnce()
    obj.memory = resource

    assert obj.close() is False
    assert obj._shutdown_listeners_removed is True
    assert observer not in journal._listeners
    assert obj.close() is True
    assert resource.calls == 2
    assert seen == ["symbiont.shutdown"]
