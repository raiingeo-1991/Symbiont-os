from types import SimpleNamespace

import pytest

from core.income_ledger import IncomeLedger
from core.work import WorkBoard
from symbiont_core import Shell


class Devices:
    def __init__(self, primary):
        self.primary = primary

    def is_primary(self):
        return self.primary

    def this_device(self):
        return "dev-b"

    def primary_device(self):
        return "dev-a" if not self.primary else "dev-b"


def make(tmp_path, primary):
    sym = SimpleNamespace(
        devices=Devices(primary),
        income=IncomeLedger(tmp_path / "income.json"),
        work_board=WorkBoard(tmp_path / "work.json", None, tmp_path / "wp"),
        profile=SimpleNamespace(name=lambda: "Сим"),
    )
    shell = Shell(sym)
    shell._ask_owner = lambda q: "да"
    return shell, sym


@pytest.mark.parametrize("command", ["доход 4 USD p-1", "порог 16 PLN", "работа новая translation | x"])
def test_secondary_device_cannot_touch_money_or_work(tmp_path, capsys, command):
    shell, sym = make(tmp_path, primary=False)
    assert shell.execute(command) is True
    assert "SECONDARY" in capsys.readouterr().out
    assert sym.income.list_entries() == []
    assert sym.income.threshold["cents"] == 400
    assert sym.work_board.list() == []


def test_primary_device_works_as_before(tmp_path):
    shell, sym = make(tmp_path, primary=True)
    shell.execute("доход 4 USD p-1")
    assert sym.income.total("USD") == 400


def test_secondary_can_still_read_help(tmp_path, capsys):
    shell, _ = make(tmp_path, primary=False)
    shell.execute("help")
    assert "SECONDARY" not in capsys.readouterr().out


def test_every_guarded_command_exists():
    assert Shell.PRIMARY_ONLY <= set(Shell.COMMANDS)


def test_income_and_work_events_become_immune_evidence(tmp_path):
    from symbiont_core import Symbiont
    sym = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        if sym.immune_memory is None:
            pytest.skip("immune memory disabled in this build")
        recorded = []
        original = sym.immune_memory.record_evidence

        def spy(**kwargs):
            recorded.append(kwargs["source_event_type"])
            return original(**kwargs)

        sym.immune_memory.record_evidence = spy
        sym.income.record_income(400, "USD", "p-1", confirmed_by_owner=True)
        w = sym.work_board.create("translation", "текст")
        assert "income.recorded" in recorded
        assert "work.created" in recorded
    finally:
        sym.close()
