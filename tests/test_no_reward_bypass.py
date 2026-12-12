"""Закон, ст. 14: нет пути начислить награду за квест мимо эскроу."""

from types import SimpleNamespace

from core import law
from core.economy import Economy
from core.event_journal import EventJournal


def test_economy_has_no_escrow_bypass(tmp_path):
    economy = Economy(tmp_path / "state.json", EventJournal(tmp_path / "journal.jsonl"))
    assert not hasattr(economy, "settle_quest_reward")


def test_law_economy_check_no_longer_reports_bypass(tmp_path):
    economy = Economy(tmp_path / "state.json", EventJournal(tmp_path / "journal.jsonl"))
    result = law._check_economy(SimpleNamespace(economy=economy), None)
    assert "settle_quest_reward" not in result["evidence"]
    # проверка результата квеста ещё не сделана (этап 2) — честно остаётся DEVIATION
    assert result["status"] == law.DEVIATION
