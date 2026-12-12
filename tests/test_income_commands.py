from datetime import date
from types import SimpleNamespace

import pytest

from core.income_ledger import IncomeLedger
from symbiont_core import Shell


def make_shell(tmp_path, answers=()):
    sym = SimpleNamespace(
        income=IncomeLedger(tmp_path / "income.json"),
        profile=SimpleNamespace(name=lambda: "Sym"),
    )
    shell = Shell(sym)
    queue = list(answers)
    asked = []

    def ask(question):
        asked.append(question)
        return queue.pop(0) if queue else "нет"

    shell._ask_owner = ask
    return shell, sym, asked


def test_income_summary_on_empty_ledger(tmp_path, capsys):
    shell, _, _ = make_shell(tmp_path)
    assert shell.execute("доход") is True
    out = capsys.readouterr().out
    assert "Сегодня: 0.00 USD" in out
    assert "мало истории" in out


def test_income_is_recorded_only_after_owner_says_yes(tmp_path, capsys):
    shell, sym, asked = make_shell(tmp_path, answers=["да"])
    shell.execute("доход 4,50 usd fiverr-1 резюме ka→pl")
    [entry] = sym.income.list_entries()
    assert entry["amount_cents"] == 450
    assert entry["currency"] == "USD"
    assert entry["payment_ref"] == "fiverr-1"
    assert entry["note"] == "резюме ka→pl"
    assert entry["received_on"] == date.today().isoformat()
    assert "4.50 USD" in asked[0]
    assert "Записано: 4.50 USD" in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["нет", "", "позже", "стоп"])
def test_income_is_not_recorded_without_yes(tmp_path, answer):
    shell, sym, _ = make_shell(tmp_path, answers=[answer])
    shell.execute("доход 4 USD p-1")
    assert sym.income.list_entries() == []


def test_bad_amount_is_rejected_before_asking(tmp_path, capsys):
    shell, sym, asked = make_shell(tmp_path)
    shell.execute("доход -4 USD p-1")
    assert asked == []
    assert sym.income.list_entries() == []
    assert "[доход]" in capsys.readouterr().out


def test_missing_arguments_show_usage(tmp_path, capsys):
    shell, _, asked = make_shell(tmp_path)
    shell.execute("доход 4 USD")
    assert asked == []
    assert "Usage" in capsys.readouterr().out


def test_duplicate_payment_with_other_amount_is_refused(tmp_path, capsys):
    shell, sym, _ = make_shell(tmp_path, answers=["да", "да"])
    shell.execute("доход 4 USD p-1")
    shell.execute("доход 9 USD p-1")
    assert sym.income.total("USD") == 400
    assert "уже записан" in capsys.readouterr().out


def test_income_list(tmp_path, capsys):
    shell, _, _ = make_shell(tmp_path, answers=["да"])
    shell.execute("доход 4 USD p-1 письмо")
    capsys.readouterr()
    shell.execute("доход список")
    out = capsys.readouterr().out
    assert "4.00 USD" in out and "[p-1]" in out and "письмо" in out


def test_threshold_can_be_changed_and_survives_restart(tmp_path, capsys):
    shell, sym, _ = make_shell(tmp_path)
    shell.execute("порог 16 pln 7")
    assert "16.00 PLN" in capsys.readouterr().out
    reopened = IncomeLedger(tmp_path / "income.json")
    assert reopened.threshold == {"cents": 1600, "currency": "PLN", "days": 7}
    status = reopened.threshold_status()
    assert status["currency"] == "PLN" and status["days"] == 7


@pytest.mark.parametrize("arg", ["порог 4", "порог 4 USD abc", "порог 4 USD 0", "порог x USD"])
def test_bad_threshold_is_rejected(tmp_path, arg):
    shell, sym, _ = make_shell(tmp_path)
    shell.execute(arg)
    assert sym.income.threshold == {"cents": 400, "currency": "USD", "days": 14}


def test_threshold_summary(tmp_path, capsys):
    shell, _, _ = make_shell(tmp_path, answers=["да"])
    shell.execute("доход 4 USD p-1")
    capsys.readouterr()
    shell.execute("порог")
    out = capsys.readouterr().out
    assert "Сегодня: 4.00 USD" in out
    assert "Дней с доходом не ниже цели: 1 из 14" in out


def test_english_aliases(tmp_path, capsys):
    shell, _, _ = make_shell(tmp_path)
    shell.execute("income")
    shell.execute("threshold")
    assert "Сегодня" in capsys.readouterr().out


def test_summary_hints_when_income_is_in_other_currency(tmp_path, capsys):
    shell, sym, _ = make_shell(tmp_path, answers=["да"])
    shell.execute("доход 20 PLN p-1")
    capsys.readouterr()
    shell.execute("доход")
    out = capsys.readouterr().out
    assert "Есть доход в PLN: 20.00 PLN" in out and "порог <сумма> PLN" in out
