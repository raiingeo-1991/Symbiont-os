"""Кошелёк SYM: NaN, бесконечность и переполнение не попадают на диск."""
import math

import pytest

from core.economy import MAX_AMOUNT, Economy
from core.event_journal import EventJournal


def economy(tmp_path):
    return Economy(tmp_path / "state.json", EventJournal(tmp_path / "events.log"))


@pytest.mark.parametrize("bad", ["nan", "inf", float("nan"), float("inf"), MAX_AMOUNT * 10, True, -1, 0])
def test_bad_amounts_are_rejected(tmp_path, bad):
    e = economy(tmp_path)
    with pytest.raises(ValueError):
        e.credit(bad, "x")
    assert e.reserve_quest("q1", bad) is False


def test_balance_cannot_overflow_and_restart_still_works(tmp_path):
    e = economy(tmp_path)
    e.credit(MAX_AMOUNT, "x")
    with pytest.raises(ValueError):
        e.credit(MAX_AMOUNT, "x")
    again = economy(tmp_path)                       # Сим по-прежнему стартует
    assert math.isfinite(again.wallet.balance) and again.wallet.balance == MAX_AMOUNT


def test_normal_amounts_still_work(tmp_path):
    e = economy(tmp_path)
    e.credit(25, "x")
    assert e.debit(10, "y") is True
    assert e.reserve_quest("q1", 5) is True
    assert economy(tmp_path).wallet.balance == 10
