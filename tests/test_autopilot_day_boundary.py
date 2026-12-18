"""Autopilot daily limits must hold in every time zone, at every hour.

Found by the attack polygon (ATK-10): today_counts() compared the phone's local
date with UTC created_at, so east of UTC, after local midnight, every work of the
day looked like yesterday's and the daily limits read 0. Kiritimati (UTC+14) and
Pago Pago (UTC-11) together cover every hour of the UTC day: at any moment at
least one of them is on a different calendar date than UTC.
"""
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from core.autopilot import Autopilot


class Board:
    def __init__(self, works):
        self.works = works

    def list(self, include_finished=False):
        return list(self.works)


def work(created_at, client="c1"):
    return {"mode": "within_rules", "created_at": created_at, "meta": {"client": client}}


@pytest.fixture
def local_zone():
    saved = os.environ.get("TZ")

    def use(name):
        os.environ["TZ"] = name
        time.tzset()

    yield use
    if saved is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = saved
    time.tzset()


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "Europe/Warsaw", "UTC"])
def test_works_created_now_count_as_today_in_any_zone(local_zone, zone):
    local_zone(zone)
    now = datetime.now(timezone.utc).isoformat()
    pilot = Autopilot(rules=None, work_board=Board([work(now), work(now), work(now, "c2")]),
                      provider_getter=lambda: None)
    assert pilot.today_counts("c1") == (3, 2)


def test_yesterdays_works_do_not_count(local_zone):
    local_zone("Europe/Warsaw")
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    pilot = Autopilot(rules=None, work_board=Board([work(yesterday)]), provider_getter=lambda: None)
    assert pilot.today_counts("c1") == (0, 0)


def test_unreadable_timestamp_counts_against_the_limit():
    pilot = Autopilot(rules=None, work_board=Board([work("not-a-time"), work(None)]),
                      provider_getter=lambda: None)
    assert pilot.today_counts("c1") == (2, 2)
