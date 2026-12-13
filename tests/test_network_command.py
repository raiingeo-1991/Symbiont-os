"""Команда «сеть»: P2P можно запустить после разрешений, через ту же проверку."""
from types import SimpleNamespace

from core.permission_gate import PermissionGate
from symbiont_core import Shell


class FakeP2P:
    def __init__(self, guard):
        self.guard = guard
        self.running = False
        self.last_start_denial = None
        self.stopped = 0

    def start(self):
        ok, reason = self.guard()
        if not ok:
            self.last_start_denial = reason
            return False
        self.running = True
        return True

    def stop(self):
        self.running = False
        self.stopped += 1


def make(guard):
    gate = PermissionGate()
    journal = SimpleNamespace(append=lambda *a, **k: None)
    sym = SimpleNamespace(permissions=gate, journal=journal, p2p=FakeP2P(guard),
                          peers=SimpleNamespace(list_all=lambda: []),
                          profile=SimpleNamespace(name=lambda: "Сим"))
    return Shell(sym), sym


def needs_permissions(sym):
    def guard():
        if not (sym.permissions.check("network_send") and sym.permissions.check("network_receive")):
            return False, "network_send and network_receive must both be explicitly granted"
        return True, "authorized"
    return guard


def test_network_starts_only_after_both_permissions(capsys):
    holder = {}
    shell, sym = make(lambda: holder["g"]())
    holder["g"] = needs_permissions(sym)

    shell.execute("сеть старт")
    assert not sym.p2p.running
    assert "нет разрешений" in capsys.readouterr().out

    shell.execute("permission allow network_send")
    shell.execute("permission allow network_receive")
    assert "сеть старт" in capsys.readouterr().out          # подсказка владельцу

    shell.execute("сеть старт")
    assert sym.p2p.running and "сеть запущена" in capsys.readouterr().out

    shell.execute("сеть стоп")
    assert not sym.p2p.running and sym.p2p.stopped == 1


def test_disabled_scp1_is_explained_plainly(capsys):
    shell, sym = make(lambda: (False, "SCP-1 P2P is not enabled; refusing legacy network startup"))
    shell.execute("сеть старт")          # так же, как при запуске Сима
    shell.execute("сеть")
    out = capsys.readouterr().out
    assert "одном устройстве" in out and "SYMBIONT_SCP1_P2P=1" in out


def test_real_security_block_still_says_security():
    text = Shell.p2p_denial_text("Security bootstrap blocked: missing_identity")
    assert text.startswith("[security]") and "missing_identity" in text


def test_network_denial_reason_is_kept(tmp_path):
    from p2p_context_helpers import build_network
    import symbiont_core as core

    node = SimpleNamespace(identity=SimpleNamespace(id=lambda: "core", public_key=lambda: "pk"),
                           peers=core.PeerDirectory(),
                           journal=SimpleNamespace(append=lambda *a, **k: None))
    network = build_network(node)
    network.security_startup_guard = lambda net: (False, "SCP-1 P2P is not enabled; x")
    assert network.start() is False
    assert network.last_start_denial.startswith("SCP-1 P2P is not enabled")


def test_service_warns_when_threshold_currency_differs():
    income = SimpleNamespace(threshold={"cents": 400, "currency": "USD", "days": 14})
    shell = Shell(SimpleNamespace(income=income, profile=SimpleNamespace(name=lambda: "Сим")))
    warning = shell._threshold_currency_warning("PLN")
    assert "USD" in warning and "порог <сумма> PLN" in warning
    income.threshold["currency"] = "PLN"
    assert shell._threshold_currency_warning("PLN") is None
