"""Закон, статья 18: автономия по мандату — книга мандатов и проверка журнала."""
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from core import law
from core.event_journal import EventJournal
from core.mandates import (EVENT_ACTION, KINDS, MandateBook, MandateError, check_journal,
                           fingerprint)


class Clock:
    def __init__(self, day=date(2026, 12, 13)):
        self.day = day

    def __call__(self):
        return self.day


def book(tmp_path, clock=None):
    journal = EventJournal(tmp_path / "events.log")
    return MandateBook(tmp_path / "mandates.json", journal, today=clock or Clock()), journal


def approved(tmp_path, kind="client_replies", limit=2, days=30, clock=None):
    b, j = book(tmp_path, clock)
    b.configure(kind, limit, days)
    b.approve(kind, confirmed_by_owner=True)
    return b, j


def test_nothing_is_autonomous_without_a_mandate(tmp_path):
    b, j = book(tmp_path)
    for kind in KINDS:
        assert b.authorize(kind)[0] is False
        assert b.use(kind)[0] is False
    assert not [e for e in j.all_events() if e["type"] == EVENT_ACTION]


def test_configured_but_not_approved_does_nothing(tmp_path):
    b, _ = book(tmp_path)
    b.configure("client_replies", 5, 10)
    assert b.authorize("client_replies") == (False, "мандат не утверждён")


def test_only_owner_approves_and_restarts(tmp_path):
    b, _ = book(tmp_path)
    b.configure("night_review")
    with pytest.raises(MandateError):
        b.approve("night_review")
    b.approve("night_review", confirmed_by_owner=True)
    b.stop("проверка")
    with pytest.raises(MandateError):
        b.start()


def test_daily_limit_and_next_day(tmp_path):
    clock = Clock()
    b, j = approved(tmp_path, limit=2, clock=clock)
    assert b.use("client_replies", {"intents": ["price"]}) == (True, "")
    assert b.use("client_replies")[0] is True
    assert b.use("client_replies") == (False, "суточный лимит исчерпан")
    clock.day += timedelta(days=1)
    assert b.use("client_replies")[0] is True
    actions = [e for e in j.all_events() if e["type"] == EVENT_ACTION]
    assert len(actions) == 3
    assert all(a["payload"]["fingerprint"] == fingerprint(b.data["mandates"]["client_replies"])
               for a in actions)


def test_expired_mandate_stops_working(tmp_path):
    clock = Clock()
    b, _ = approved(tmp_path, days=3, clock=clock)
    clock.day += timedelta(days=4)
    assert b.authorize("client_replies") == (False, "срок мандата истёк")


def test_any_change_drops_approval(tmp_path):
    b, _ = approved(tmp_path, limit=2)
    b.configure("client_replies", 3, 30)
    assert b.authorize("client_replies") == (False, "мандат не утверждён")


def test_stop_switch_stops_everything(tmp_path):
    b, _ = approved(tmp_path)
    b.stop("уезжаю")
    assert b.authorize("client_replies")[0] is False
    b.start(confirmed_by_owner=True)
    assert b.authorize("client_replies")[0] is True


@pytest.mark.parametrize("kind, limit, days", [
    ("send_money", 1, 10), ("change_law", 1, 10), ("delete_memory", 1, 10),
    ("client_replies", 0, 10), ("client_replies", 501, 10), ("night_review", 2, 10),
    ("client_replies", 5, 0), ("client_replies", 5, 91), ("client_replies", True, 10),
])
def test_bounds_and_hard_core_are_not_configurable(tmp_path, kind, limit, days):
    b, _ = book(tmp_path)
    with pytest.raises(MandateError):
        b.configure(kind, limit, days)


def test_journal_failure_means_no_action(tmp_path):
    b, j = approved(tmp_path, limit=1)

    def broken(*a, **k):
        raise OSError("disk full")
    j.append = broken
    ok, why = b.use("client_replies")
    assert ok is False and "журнал" in why
    assert (b.data["usage"].get("client_replies") or {}).get("count", 0) == 0


def test_corrupt_file_means_no_mandates(tmp_path):
    b, _ = approved(tmp_path)
    (tmp_path / "mandates.json").write_text("{broken", encoding="utf-8")
    again, _ = book(tmp_path)
    assert again.quarantined and again.authorize("client_replies")[0] is False


def test_hand_edited_unknown_kind_is_rejected(tmp_path):
    (tmp_path / "mandates.json").write_text(json.dumps(
        {"mandates": {"send_money": {"kind": "send_money"}}}), encoding="utf-8")
    b, _ = book(tmp_path)
    assert b.quarantined and b.data["mandates"] == {}


# ------------------------------------------------------------ journal check (LAW-AUT-1)

def ev(kind_of, payload, day="2026-12-13"):
    return {"type": kind_of, "payload": payload, "time": f"{day}T10:00:00+00:00", "event_id": "e" * 32}


def test_clean_journal_passes(tmp_path):
    b, j = approved(tmp_path, limit=5)
    b.use("client_replies")
    problems, actions = check_journal(j.all_events())
    assert problems == [] and actions == 1


@pytest.mark.parametrize("events, expected", [
    ([ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "x"})], "без утверждённого мандата"),
    ([ev("autonomy.mandate.approved", {"kind": "client_replies", "fingerprint": "f", "daily_limit": 1,
                                       "expires_on": "2026-12-31"}),
      ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "f"}),
      ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "f"})], "превышен суточный лимит"),
    ([ev("autonomy.mandate.approved", {"kind": "client_replies", "fingerprint": "f", "daily_limit": 5,
                                       "expires_on": "2026-12-31"}),
      ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "other"})], "отпечаток"),
    ([ev("autonomy.mandate.approved", {"kind": "client_replies", "fingerprint": "f", "daily_limit": 5,
                                       "expires_on": "2026-12-14"}),
      ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "f"}, day="2026-12-20")], "истёк"),
    ([ev("autonomy.mandate.approved", {"kind": "client_replies", "fingerprint": "f", "daily_limit": 5,
                                       "expires_on": "2026-12-31"}),
      ev("autonomy.stopped", {}),
      ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "f"})], "стоп-кране"),
    ([ev(EVENT_ACTION, {"kind": "send_money", "fingerprint": "f"})], "вида нет в Законе"),
    ([ev("autonomy.mandate.approved", {"kind": "client_replies", "fingerprint": "f", "daily_limit": 5,
                                       "expires_on": "2026-12-31"}),
      ev("autonomy.mandate.revoked", {"kind": "client_replies"}),
      ev(EVENT_ACTION, {"kind": "client_replies", "fingerprint": "f"})], "без утверждённого мандата"),
])
def test_journal_check_finds_violations(events, expected):
    problems, _ = check_journal(events)
    assert problems and expected in problems[0]


def test_law_check_reports_autonomy(tmp_path):
    b, j = approved(tmp_path, limit=5)
    b.use("client_replies")
    sym = SimpleNamespace(journal=j, mandates=b)
    result = law._check_autonomy(sym, None)
    assert result["status"] == law.PASS and "client_replies" in result["evidence"]
    j.append(EVENT_ACTION, {"kind": "night_review", "fingerprint": "forged"})
    assert law._check_autonomy(sym, None)["status"] == law.DEVIATION


def test_law_text_has_article_18_and_hard_core():
    from pathlib import Path
    book_ = law.LawBook(Path(__file__).resolve().parents[1])
    text = book_.article_text(18)
    assert "Автономия по мандату" in text
    for word in ("translation_memory", "client_replies", "night_review", "Жёсткое ядро"):
        assert word in text
    rules = {r["rule_id"]: r for r in book_.rules()}
    assert rules["LAW-AUT-1"]["severity"] == "critical"
