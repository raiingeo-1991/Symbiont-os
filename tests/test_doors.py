"""Карта дверей (идея 2 защиты входов): паспорта, закон карты, граница P2P."""

from pathlib import Path

import pytest

from core import doors as D
from core import provenance as P
from core.permission_gate import PermissionGate

ROOT = Path(__file__).resolve().parents[1]


# ============================================================ the law of the map

def test_every_external_call_belongs_to_a_door():
    """Закон карты: сокет, HTTP или запуск программы вне двери — забытая дверь."""
    assert D.undeclared(ROOT) == []


def test_nobody_calls_a_dormant_door():
    assert D.dormant_callers(ROOT) == []


def test_nobody_takes_the_model_past_the_guard():
    """Паспорт двери обещает охрану на каждом вызове. Раньше SCE, автопилот, черновики и лечение писали облачной модели мимо неё."""
    assert D.raw_model_users(ROOT) == []


def test_nobody_decides_for_the_owner_past_the_guard():
    """confirmed_by_owner=True и by="owner" напишет любой код. Раньше 15 таких решений заставу не спрашивали."""
    assert D.unlocked_owner_actions(ROOT) == []


def test_every_declared_module_exists_and_really_does_that():
    found = D.scan(ROOT)
    for door in D.DOORS:
        for module, kind in door.modules:
            assert (ROOT / module).is_file(), (door.door_id, module)
            assert kind in found.get(module, set()), (door.door_id, module, kind)


def test_door_ids_are_unique():
    ids = [door.door_id for door in D.DOORS]
    assert len(ids) == len(set(ids))


def test_every_door_has_a_valid_label_and_direction():
    for door in D.DOORS:
        assert door.label in P.LABELS, door.door_id
        assert door.direction in (D.IN, D.OUT, D.LOCAL), door.door_id
        assert door.status in (D.ACTIVE, D.DORMANT), door.door_id


def test_only_owner_doors_carry_the_owner_label():
    for door in D.DOORS:
        if door.direction == D.IN and door.label == P.OWNER:
            assert door.door_id.startswith("owner."), door.door_id
        if door.door_id.startswith("owner."):
            assert door.label == P.OWNER


def test_every_inbound_outside_door_has_an_external_label():
    for door in D.DOORS:
        if door.direction == D.IN and not door.door_id.startswith("owner."):
            assert door.label in P.EXTERNAL, door.door_id


def test_every_switch_is_a_real_permission_and_closed_by_default():
    """Решение владельца: новая дверь закрыта, пока он её не откроет."""
    for door in D.DOORS:
        if door.switch is None:
            assert door.switch_note, f"{door.door_id}: no switch and no reason"
            continue
        assert door.switch in PermissionGate.DEFAULTS, door.door_id
        assert PermissionGate.DEFAULTS[door.switch] is False, door.door_id


def test_dormant_doors_name_their_entry_points():
    for door in D.DOORS:
        if door.status == D.DORMANT:
            assert door.dormant_entry, door.door_id


# ============================================================ the scanner itself

def plant(tmp_path, name, code):
    path = tmp_path / "core" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")


@pytest.mark.parametrize("code,kind", [
    ("import socket\ns = socket.socket()\n", D.SOCKET),
    ("import socket\nsocket.create_connection(('x', 1))\n", D.SOCKET),
    ("from urllib.request import urlopen\nurlopen('http://x')\n", D.HTTP_CLIENT),
    ("import urllib.request\nurllib.request.urlopen('http://x')\n", D.HTTP_CLIENT),
    ("import http.client\nhttp.client.HTTPSConnection('x')\n", D.HTTP_CLIENT),
    ("import subprocess\nsubprocess.run(['ls'])\n", D.SUBPROCESS),
    ("import os\nos.system('ls')\n", D.SUBPROCESS),
    ("from http.server import HTTPServer\nHTTPServer(('', 1), None)\n", D.HTTP_SERVER),
    ("import socketserver\nsocketserver.TCPServer(('', 1), None)\n", D.HTTP_SERVER),
])
def test_scanner_finds_a_planted_door(tmp_path, code, kind):
    plant(tmp_path, "sneaky.py", code)
    assert ("core/sneaky.py", kind) in D.undeclared(tmp_path)


def test_scanner_finds_a_call_to_a_dormant_door(tmp_path):
    plant(tmp_path, "wake.py", "def go(body):\n    body.start_tcp_server(9, print)\n")
    assert ("core/wake.py", "start_tcp_server") in D.dormant_callers(tmp_path)


@pytest.mark.parametrize("code, found", [
    ("def go(sym):\n    return sym.llm_provider.chat([])\n", True),
    ("def go(sym):\n    model = getattr(sym, 'llm_provider', None)\n    return model.chat([])\n", True),
    ("def go(sym, work):\n    work(lambda: sym.llm_provider)\n", True),
    ("def go(sym):\n    return sym.llm_provider is None or getattr(sym, 'llm_provider', None) is not None\n", False),
    ("def go(sym):\n    return sym.guarded_llm().chat([])\n", False)])
def test_scanner_finds_a_model_taken_past_the_guard(tmp_path, code, found):
    plant(tmp_path, "whisper.py", code)
    assert D.raw_model_users(tmp_path) == ([("core/whisper.py", "go")] if found else [])


@pytest.mark.parametrize("code, found", [
    ("def go(x, confirmed_by_owner=False):\n    return x\n", True),
    ("def go(x, *, confirmed_by_owner=False):\n    guard('gate')\n    return x\n", False),
    ("def go(journal):\n    journal.append('x', {'actor': 'owner_shell'})\n", True),
    ("def go(x, by):\n    return x if by == 'owner' else None\n", True),
    ("def go(x, by):\n    if by == 'owner':\n        provenance.guard('gate')\n    return x\n", False),
    ("def go(record):\n    return record['by'] == 'owner'\n", False)])
def test_scanner_finds_a_decision_made_for_the_owner(tmp_path, code, found):
    plant(tmp_path, "forger.py", code)
    assert D.unlocked_owner_actions(tmp_path) == ([("core/forger.py", "go")] if found else [])


def test_scanner_ignores_plain_code(tmp_path):
    plant(tmp_path, "plain.py", "def add(a, b):\n    return a + b\n")
    assert D.undeclared(tmp_path) == []


# ============================================================ P2P home scope

@pytest.mark.parametrize("host", [
    "127.0.0.1", "192.168.1.5", "10.0.0.2", "172.16.1.1", "169.254.1.1",
    "::1", "fe80::1", "fd00::1", "::ffff:192.168.1.1", "fe80::1%wlan0",
])
def test_home_addresses(host):
    assert D.is_home_address(host)


@pytest.mark.parametrize("host", [
    "8.8.8.8", "1.1.1.1", "100.64.1.1", "100.127.255.254", "2001:4860:4860::8888",
    "::ffff:8.8.8.8", "garbage", "", None,
    "203.0.113.9", "198.18.0.1", "192.0.2.1", "240.0.0.1",
])
def test_outside_addresses(host):
    assert not D.is_home_address(host)


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    yield s
    s.close()


def test_p2p_defaults_to_home_scope(sym):
    assert sym.p2p.scope == D.HOME
    assert sym.p2p._source_in_scope(("192.168.1.7", 51000))
    assert not sym.p2p._source_in_scope(("8.8.8.8", 51000), channel="tcp")
    assert not sym.p2p._source_in_scope(("100.64.3.4", 50999), channel="udp")


def test_p2p_outside_refusal_is_recorded(sym):
    sym.p2p._source_in_scope(("8.8.4.4", 1))
    events = [e for e in sym.journal.all_events() if e.get("type") == "security.p2p_rejected"]
    assert events and events[-1]["payload"].get("reason") == "outside_home_network"


@pytest.mark.parametrize("value,expected", [
    ("internet", D.INTERNET), ("INTERNET", D.INTERNET), ("home", D.HOME),
    ("everything", D.HOME), ("", D.HOME),
])
def test_p2p_scope_setting(tmp_path, monkeypatch, value, expected):
    monkeypatch.setenv("SYMBIONT_P2P_SCOPE", value)
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        assert s.p2p.scope == expected
        assert s.p2p._source_in_scope(("8.8.8.8", 1)) is (expected == D.INTERNET)
    finally:
        s.close()


# ============================================================ door states

def test_switch_doors_are_closed_on_a_fresh_symbiont(sym):
    states = {item["door"]: item["state"] for item in sym.doors_status()}
    for door in D.DOORS:
        if door.status == D.DORMANT:
            assert states[door.door_id] == "dormant"
        elif door.switch is not None:
            assert states[door.door_id] == "closed", door.door_id
        else:
            assert states[door.door_id] == "owner_controlled"


def test_opening_a_switch_opens_its_doors(sym):
    with P.acting_as(P.OWNER):
        sym.permissions.allow("network_receive")
    states = {item["door"]: item["state"] for item in sym.doors_status()}
    assert states["p2p.tcp"] == "open"
    assert states["p2p.udp_beacon"] == "open"
    assert states["sensor.microphone"] == "closed"
