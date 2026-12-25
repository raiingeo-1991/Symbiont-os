"""Активность владельца: каждая введённая команда отмечает владельца активным."""
from types import SimpleNamespace

from core.device_registry import DeviceRegistry
from symbiont_core import Shell


class CountingDevices:
    def __init__(self):
        self.touches = 0

    def touch_owner(self):
        self.touches += 1


def make(devices):
    return Shell(SimpleNamespace(devices=devices, profile=SimpleNamespace(name=lambda: "Сим")))


def test_typed_command_marks_owner_active_at_most_once_a_minute(capsys):
    devices = CountingDevices()
    shell = make(devices)
    shell.execute("help")
    shell.execute("help")
    assert devices.touches == 1
    shell._owner_touched_at -= Shell.OWNER_TOUCH_INTERVAL + 1
    shell.execute("help")
    assert devices.touches == 2


def test_empty_input_is_not_activity():
    devices = CountingDevices()
    shell = make(devices)
    shell._converse = lambda raw: True        # пустой ввод уходит в разговор
    shell.execute("   ")
    assert devices.touches == 0


def test_status_no_longer_reports_active_owner_as_inactive(tmp_path, capsys):
    registry = DeviceRegistry(tmp_path / "devices.json", "sym-test")
    registry.data["last_owner_activity"] -= 3 * 24 * 3600          # три дня тишины
    assert registry.owner_inactive()
    make(registry).execute("help")
    assert not registry.owner_inactive() and registry.idle_seconds() < 5


def test_broken_device_registry_does_not_break_commands(capsys):
    class Broken:
        def touch_owner(self):
            raise OSError("disk full")
    make(Broken()).execute("help")
    assert "Что сделать?" in capsys.readouterr().out


def test_read_only_pgi_commands_do_not_write_activity():
    devices = CountingDevices()
    shell = make(devices)
    shell._cmd_pgi = lambda arg: True
    shell.execute("pgi immune")
    assert devices.touches == 0
