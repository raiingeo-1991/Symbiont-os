import hashlib
from types import SimpleNamespace

import pytest

pytest.importorskip("pgi.contracts")

import symbiont_core
from core.event_journal import EventJournal
from core.memory_vault import MemoryVault
from symbiont_core import Shell


def make_node(tmp_path, records=6, tsk=None):
    journal = EventJournal(tmp_path / "events.log")
    vault = MemoryVault(tmp_path / "memory.sqlite3", journal)
    for i in range(records):
        vault.remember(f"запись {i}")
    return SimpleNamespace(memory=vault, journal=journal, root=tmp_path, tsk=tsk), tmp_path


def fingerprint(root):
    return hashlib.sha256(
        (root / "memory.sqlite3").read_bytes() + (root / "events.log").read_bytes()
    ).hexdigest()


def test_pgi_transition_reports_pass_with_baseline_threshold(tmp_path, capsys):
    node, root = make_node(tmp_path)
    assert Shell(node).execute("pgi transition") is True
    out = capsys.readouterr().out
    assert "Итог: PASS" in out
    assert "(BASELINE)" in out
    assert "measured baseline: n=6" in out


def test_pgi_transition_is_read_only(tmp_path, capsys):
    node, root = make_node(tmp_path)
    before = fingerprint(root)
    Shell(node).execute("pgi transition")
    Shell(node).execute("pgi переход")
    assert fingerprint(root) == before


def test_pgi_transition_without_enough_samples_does_not_judge_timing(tmp_path, capsys):
    node, _ = make_node(tmp_path, records=2)
    Shell(node).execute("pgi transition")
    out = capsys.readouterr().out
    assert "Порог доставки: не задан" in out
    assert "Итог: PASS" in out


def test_pgi_transition_shows_pending_delivery_after_journal_failure(tmp_path, capsys):
    node, _ = make_node(tmp_path)
    original = node.journal.append

    def failing(*args, **kwargs):
        raise OSError("disk")

    node.journal.append = failing
    node.memory.remember("во время сбоя")
    node.journal.append = original
    Shell(node).execute("pgi transition")
    out = capsys.readouterr().out
    assert "Квитанций в ожидании: 1" in out
    assert "VIOLATION" not in out


def test_pgi_transition_reports_unavailable_module(tmp_path, capsys, monkeypatch):
    node, _ = make_node(tmp_path, records=1)
    monkeypatch.setattr(symbiont_core, "PGIMemoryJournalProbe", None)
    Shell(node).execute("pgi transition")
    assert "pgi.contracts недоступен" in capsys.readouterr().out


def test_pgi_unknown_subcommand_prints_usage(tmp_path, capsys):
    node, _ = make_node(tmp_path, records=1)
    Shell(node).execute("pgi что-то")
    assert "Usage: pgi | pgi transition" in capsys.readouterr().out


def test_pgi_transition_shows_delay_dynamics(tmp_path, capsys):
    node, _ = make_node(tmp_path)
    Shell(node).execute("pgi transition")
    out = capsys.readouterr().out
    assert "Динамика задержки: скорость" in out
    assert "наибольший скачок" in out


def test_pgi_transition_shows_scenarios_for_pending_record(tmp_path, capsys):
    node, _ = make_node(tmp_path)
    original = node.journal.append

    def failing(*args, **kwargs):
        raise OSError("disk")

    node.journal.append = failing
    node.memory.remember("во время сбоя")
    node.journal.append = original
    Shell(node).execute("pgi transition")
    out = capsys.readouterr().out
    assert "сценарии: A" in out
    assert "D поддержан" in out
    assert "вероятность не оценена" in out


class FakeTSK:
    def sign(self, text):
        return hashlib.sha256(b"key" + text.encode()).hexdigest()

    def verify(self, text, signature):
        return self.sign(text) == signature

    def node_id(self):
        return "node-test"


def pending_node(tmp_path, tsk=None):
    node, root = make_node(tmp_path, tsk=tsk)
    original = node.journal.append

    def failing(*args, **kwargs):
        raise OSError("disk")

    node.journal.append = failing
    node.memory.remember("во время сбоя")
    node.journal.append = original
    return node, root


def test_pgi_forecast_records_forecasts_outside_core_data(tmp_path, capsys):
    node, root = pending_node(tmp_path)
    before = fingerprint(root)
    Shell(node).execute("pgi forecast")
    out = capsys.readouterr().out
    assert "Новых прогнозов: 4" in out
    assert "TSK не включён" in out
    assert (root / "pgi" / "forecasts.jsonl").exists()
    assert fingerprint(root) == before  # memory and journal untouched


def test_pgi_forecast_repeated_does_not_duplicate(tmp_path, capsys):
    node, _ = pending_node(tmp_path)
    Shell(node).execute("pgi forecast")
    Shell(node).execute("pgi forecast")
    out = capsys.readouterr().out
    assert out.count("Новых прогнозов: 0") == 1


def test_pgi_forecast_signs_with_tsk_when_available(tmp_path, capsys):
    node, _ = pending_node(tmp_path, tsk=FakeTSK())
    Shell(node).execute("pgi forecast")
    assert "подписано 4, без подписи 0" in capsys.readouterr().out


def test_pgi_learning_is_read_only_and_reports(tmp_path, capsys):
    node, root = pending_node(tmp_path)
    Shell(node).execute("pgi learning")
    assert "Прогнозов пока нет" in capsys.readouterr().out
    assert not (root / "pgi").exists()
    Shell(node).execute("pgi forecast")
    ledger = root / "pgi" / "forecasts.jsonl"
    content = ledger.read_bytes()
    Shell(node).execute("pgi learning")
    out = capsys.readouterr().out
    assert "Прогнозов: 4" in out and "не вероятность" in out
    assert ledger.read_bytes() == content


def test_pgi_learning_refuses_damaged_ledger(tmp_path, capsys):
    node, root = pending_node(tmp_path)
    Shell(node).execute("pgi forecast")
    ledger = root / "pgi" / "forecasts.jsonl"
    ledger.write_text(ledger.read_text(encoding="utf-8").replace("SUPPORTED", "WEAKENED", 1), encoding="utf-8")
    capsys.readouterr()
    Shell(node).execute("pgi learning")
    assert "Целостность журнала нарушена" in capsys.readouterr().out
