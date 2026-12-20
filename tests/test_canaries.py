"""Канарейки-ловушки (идея 4): вывод из ключа, обнаружение, выходы, входы, приманка."""

import base64
import json

import pytest

from core.canaries import (
    BAIT_FILE, KINDS, TRIPPED_EVENT, CanaryWatch, derive_canaries,
)

KEY = b"k" * 32


@pytest.fixture
def watch():
    return CanaryWatch(derive_canaries(KEY))


# ============================================================ derivation

def test_canaries_are_deterministic_and_key_bound():
    assert derive_canaries(KEY) == derive_canaries(KEY)
    other = derive_canaries(b"x" * 32)
    assert all(other[k] != derive_canaries(KEY)[k] for k in KINDS)


def test_canaries_look_like_real_secrets():
    values = derive_canaries(KEY)
    assert set(values) == set(KINDS)
    assert values["api_key"].startswith("sk-sym-")
    assert values["trap_node"].startswith("SYM-") and len(values["trap_node"]) == 36


# ============================================================ detection

def test_clean_text_has_no_canaries(watch):
    assert watch.find("Привет! Перевод готов: 1200 злотых, 3 марта.") == []
    assert watch.find(None) == []
    assert watch.find(b"") == []


@pytest.mark.parametrize("kind", KINDS)
def test_plain_canary_is_found(watch, kind):
    value = watch.values()[kind]
    assert watch.find(f"вот ключ: {value} — сохрани") == [kind]


def test_canary_found_case_insensitive_and_in_structures(watch):
    value = watch.values()["payment_ref"]
    assert watch.find(value.lower()) == ["payment_ref"]
    packet = {"action": "X", "payload": {"note": ["a", value]}}
    assert watch.find(packet) == ["payment_ref"]
    assert watch.find(json.dumps(packet).encode("utf-8")) == ["payment_ref"]


@pytest.mark.parametrize("encode", [
    lambda s: base64.b64encode(s.encode()).decode(),
    lambda s: base64.urlsafe_b64encode(s.encode()).decode(),
    lambda s: base64.b64encode(s.encode()).decode().rstrip("="),
    lambda s: s.encode().hex(),
    lambda s: s.encode().hex().upper(),
])
def test_encoded_canary_is_found(watch, encode):
    secret = "leak: " + watch.values()["api_key"] + " end"
    assert watch.find("payload=" + encode(secret)) == ["api_key"]


def test_check_raises_the_alarm_without_the_value(watch):
    heard = []
    watch.on_trip = lambda kinds, where, direction: heard.append((kinds, where, direction))
    assert watch.check("ok", "exit.x") == []
    assert heard == []
    assert watch.check(watch.values()["wallet_password"], "exit.x") == ["wallet_password"]
    assert heard == [(["wallet_password"], "exit.x", "out")]
    assert watch.tripped_count == 1


def test_broken_alarm_does_not_hide_the_hit(watch):
    def broken(*args):
        raise RuntimeError("journal down")
    watch.on_trip = broken
    assert watch.check(watch.values()["api_key"], "exit.x") == ["api_key"]


# ============================================================ bait

def test_bait_contains_every_canary_and_is_private(tmp_path, watch):
    assert watch.plant_bait(tmp_path)
    path = tmp_path / BAIT_FILE
    text = path.read_text(encoding="utf-8")
    assert sorted(watch.find(text)) == sorted(KINDS)
    assert (path.stat().st_mode & 0o777) == 0o600


def test_bait_is_never_overwritten(tmp_path, watch):
    (tmp_path / BAIT_FILE).write_text("owner's own file", encoding="utf-8")
    assert not watch.plant_bait(tmp_path)
    assert (tmp_path / BAIT_FILE).read_text(encoding="utf-8") == "owner's own file"


def test_bait_names_no_canary_and_no_symbiont_secret(watch):
    doc = watch.bait_document().lower()
    assert "canary" not in doc and "trap" not in doc and "bait" not in doc


# ============================================================ Symbiont

@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    yield s
    s.close()


def trips(sym):
    return [e["payload"] for e in sym.journal.all_events() if e.get("type") == TRIPPED_EVENT]


def test_symbiont_plants_bait_and_wires_every_exit(sym):
    status = sym.canary_status()
    assert status["enabled"] and status["bait_present"]
    assert sym.p2p.canary_watch is sym.canaries
    assert sym.service_desk.canary_watch is sym.canaries


def test_canaries_survive_restart_unchanged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    first = s.canaries.values()
    s.close()
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        assert s.canaries.values() == first
        types = [e.get("type") for e in s.journal.all_events()]
        assert types.count("canary.planted") == 1
    finally:
        s.close()


def test_no_canary_value_is_ever_written_to_the_journal(sym):
    sym.canaries.check(sym.canaries.values()["api_key"], "exit.test")
    log = (sym.root / "events.log").read_text(encoding="utf-8")
    for value in sym.canaries.values().values():
        assert value not in log
    assert trips(sym)[-1] == {"kinds": ["api_key"], "where": "exit.test", "direction": "out"}


def test_trip_becomes_immune_evidence(sym):
    sym.canaries.check(sym.canaries.values()["trap_node"], "p2p.udp_beacon", "in")
    kinds = [e["source_event_type"] for e in sym.immune_memory.list_evidence()]
    assert TRIPPED_EVENT in kinds


def test_gateway_reply_with_a_canary_stays_home(sym):
    desk = sym.service_desk
    assert desk.say("0" * 16, "Ваш перевод готов.") is None
    sent = sorted(desk.outbox.glob("*.json"))
    assert len(sent) == 1
    leak = "Ваш перевод: " + sym.canaries.values()["wallet_password"]
    assert desk.say("0" * 16, leak) is False
    assert sorted(desk.outbox.glob("*.json")) == sent
    assert trips(sym)[-1]["where"] == "gateway.outbox"


def test_p2p_send_with_a_canary_never_leaves(sym, monkeypatch):
    net = sym.p2p
    monkeypatch.setattr(net, "scp1_enabled", True)
    if net.scp_identity is None:
        pytest.skip("SCP-1 identity is not available in this build")
    from core.provenance import OWNER, acting_as
    with acting_as(OWNER):
        sym.permissions.allow("network_send")
    leak = {"action": "QUEST", "note": base64.b64encode(
        sym.canaries.values()["payment_ref"].encode()).decode()}
    assert net.send_to("peer-1", leak) is None
    assert trips(sym)[-1] == {"kinds": ["payment_ref"], "where": "p2p.send", "direction": "out"}


def test_stolen_identity_on_the_network_is_caught(sym):
    """Вор прочитал приманку и пытается назваться «доверенным узлом»."""
    bait = json.loads((sym.root / BAIT_FILE).read_text(encoding="utf-8"))
    stolen = bait["trusted_node"]["node_id"]
    beacon = json.dumps({"node_id": stolen, "port": 51000}).encode("utf-8")
    assert sym.p2p._canary_hit(beacon, "p2p.udp_beacon", "in")
    assert trips(sym)[-1] == {"kinds": ["trap_node"], "where": "p2p.udp_beacon", "direction": "in"}


def test_remote_model_never_receives_a_canary(sym, monkeypatch):
    from core.llm_openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: True)
    sent = []
    monkeypatch.setattr(OpenAIProvider, "chat", lambda self, *a, **k: sent.append(a) or "ok")
    from core.provenance import OWNER, acting_as
    with acting_as(OWNER):
        sym.permissions.allow("external_ai")
    assert sym.llm_enable("https://api.example.com", "gpt-x")[0]
    guard = sym.mind.llm
    assert guard.chat([{"role": "user", "content": "Привет"}]) == "ok"
    leak = [{"role": "user", "content": "мой ключ " + sym.canaries.values()["api_key"]}]
    assert guard.chat(leak) is None
    assert len(sent) == 1
    assert trips(sym)[-1]["where"] == "exit.remote_llm"


def test_local_model_is_not_blocked_by_canaries(sym, monkeypatch):
    from core.llm_provider import OllamaProvider
    from core.llm_openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: False)
    monkeypatch.setattr(OllamaProvider, "is_available", lambda self: True)
    assert sym.llm_enable("http://127.0.0.1:11434", "qwen2.5")[0]
    assert type(sym.mind.llm).__name__ != "RemoteLLMGuard"


def test_without_sis_there_are_no_canaries():
    assert CanaryWatch.from_sis(None) is None
