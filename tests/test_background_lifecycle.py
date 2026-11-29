from core.lifecycle import BackgroundLifecycle


class Stopper:
    def __init__(self, results=None):
        self.results = list(results or [True])
        self.calls = 0

    def stop(self):
        self.calls += 1
        if len(self.results) > 1:
            return self.results.pop(0)
        return self.results[0]


def test_stops_in_registration_order_and_is_idempotent():
    lifecycle = BackgroundLifecycle()
    calls = []
    lifecycle.register("first", lambda: calls.append("first") or True)
    lifecycle.register("second", lambda: calls.append("second") or True)

    assert lifecycle.stop_all() is True
    assert lifecycle.stop_all() is True
    assert calls == ["first", "second"]
    assert lifecycle.status() == {
        "registered": ["first", "second"],
        "stopped": ["first", "second"],
        "pending": [],
    }


def test_retries_only_components_that_did_not_stop():
    lifecycle = BackgroundLifecycle()
    completed = Stopper()
    retry = Stopper([False, True])
    lifecycle.register("completed", completed.stop)
    lifecycle.register("retry", retry.stop)

    assert lifecycle.stop_all() is False
    assert lifecycle.status()["pending"] == ["retry"]
    assert lifecycle.stop_all() is True
    assert completed.calls == 1
    assert retry.calls == 2


def test_rejects_duplicate_names_and_non_callable_callbacks():
    lifecycle = BackgroundLifecycle()
    lifecycle.register("worker", lambda: True)

    try:
        lifecycle.register("worker", lambda: True)
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate registration must fail")

    try:
        lifecycle.register("invalid", None)
    except TypeError:
        pass
    else:
        raise AssertionError("non-callable callback must fail")
