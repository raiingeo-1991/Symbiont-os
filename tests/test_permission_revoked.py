"""Отозванное разрешение останавливает и то, что уже работает."""
import contextlib
import io

import pytest

import symbiont_core
from core.body import PermittedBody


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_SCP1_P2P", "1")
    monkeypatch.setenv("SYMBIONT_P2P_BIND", "127.0.0.1")
    sym = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    yield sym
    sym.close()


def run(sym, line):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        symbiont_core.Shell(sym).execute(line)
    return out.getvalue()


def test_listening_stops_at_once(sym):
    run(sym, "listen on")
    assert sym.listener.is_active() and sym.listener.feed("надо купить воду")
    assert "Остановлено: слушание" in run(sym, "permission deny ambient_listen")
    assert not sym.listener.is_active() and not sym.listener.feed("надо купить воду") and sym.listener.heard() == []


def test_listening_does_not_start_without_permission(sym):
    assert sym.listener.start() is False and not sym.listener.is_active()


@pytest.mark.parametrize("lost", ["network_send", "network_receive"])
def test_the_network_stops_when_either_permission_is_lost(sym, monkeypatch, lost):
    for name in ("network_send", "network_receive"):
        sym.permissions.allow(name)
    sym.p2p.udp_port = sym.p2p.tcp_port = 0
    if not sym.p2p.start():
        pytest.skip(f"сеть не запустилась: {sym.p2p.last_start_denial}")
    assert "Остановлено: сеть" in run(sym, f"permission deny {lost}")
    assert not sym.p2p.running and not any(thread.is_alive() for thread in sym.p2p._threads)


def test_other_permissions_stop_nothing(sym):
    run(sym, "listen on")
    assert "Остановлено" not in run(sym, "permission deny camera") and sym.listener.is_active()
    sym.listener.stop()


@pytest.mark.parametrize("act, needs", sorted(PermittedBody.NEEDS.items()))
def test_the_body_asks_by_itself(act, needs):
    done, allowed = [], set()
    hands = type("Hands", (), {act: lambda self, *args: done.append(act) or "сделано"})()
    body = PermittedBody(lambda: hands, allowed.__contains__)
    with pytest.raises(PermissionError):
        getattr(body, act)("x")
    assert done == []
    allowed.add(needs)
    assert getattr(body, act)("x") == "сделано"
