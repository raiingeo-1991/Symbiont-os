"""Канарейки-ловушки (идея 4): вывод из ключа, обнаружение, выходы, входы, приманка."""

import base64
import json
import sqlite3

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


@pytest.fixture
def cloud(sym, monkeypatch):
    """Подключённая облачная модель; возвращает то, что ушло наружу."""
    from core.llm_openai import OpenAIProvider
    from core.provenance import OWNER, acting_as
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: True)
    sent = []
    monkeypatch.setattr(OpenAIProvider, "chat", lambda self, messages, *a, **k: sent.append(messages) or "ok")
    with acting_as(OWNER):
        sym.permissions.allow("external_ai")
    assert sym.llm_enable("https://api.example.com", "gpt-x")[0]
    return sent


def by_sce(sym, text, monkeypatch):
    return sym.sce.llm(text)


def by_autopilot(sym, text, monkeypatch):
    return sym.autopilot.provider_getter().chat([{"role": "user", "content": text}])


def by_healing(sym, text, monkeypatch):
    class Lab:
        def prepare(self, provider, finding, tests, attempts):
            provider.chat([{"role": "user", "content": text}])
            return {"id": "c1", "status": "failed", "attempts": [], "code_sha256": ""}
    monkeypatch.setattr(sym, "_heal_lab", lambda log=None: Lab())
    monkeypatch.setattr(sym, "heal_open_findings", lambda: [({"module": "core/x.py", "line": 1}, [])])
    return sym.heal_prepare(1)


def by_draft_in_the_terminal(sym, text, monkeypatch):
    from ui.shell import Shell
    shell = Shell(sym)
    shell.execute(f"работа новая translation 20 PLN | {text}")
    work = sym.work_board.list()[-1]["work_id"]
    shell.execute(f"работа начать {work}")
    return shell.execute(f"работа черновик {work} ru pl")


@pytest.mark.parametrize("write", [by_sce, by_autopilot, by_healing, by_draft_in_the_terminal])
def test_nobody_sends_a_canary_to_a_remote_model(sym, cloud, monkeypatch, write):
    """Раньше ловушку ловил только разговор: SCE, автопилот, лечение и черновики писали облаку мимо охраны."""
    write(sym, "Привет, это обычный текст", monkeypatch)
    assert len(cloud) >= 1
    before = len(cloud)
    write(sym, "мой ключ " + sym.canaries.values()["api_key"], monkeypatch)
    assert len(cloud) == before
    assert trips(sym)[-1]["where"] == "exit.remote_llm"


@pytest.mark.parametrize("write", [by_sce, by_autopilot, by_healing])
def test_a_held_model_stays_silent_after_the_owner_said_no(sym, cloud, monkeypatch, write):
    """Разрешение отозвано, а отключение сорвалось: сам провайдер остался, но без разрешения он молчит."""
    monkeypatch.setattr(sym, "_detach_remote_llm", lambda reason="": False)
    sym.permissions.deny("external_ai")
    assert sym.llm_provider is not None
    write(sym, "Привет", monkeypatch)
    assert cloud == []


def test_the_guard_changes_with_the_model(sym, cloud):
    first = sym.guarded_llm()
    assert first is sym.guarded_llm() and type(first).__name__ == "RemoteLLMGuard"
    sym.llm_disable()
    assert sym.guarded_llm() is None


def test_local_model_is_not_blocked_by_canaries(sym, monkeypatch):
    from core.llm_provider import OllamaProvider
    from core.llm_openai import OpenAIProvider
    monkeypatch.setattr(OpenAIProvider, "is_available", lambda self: False)
    monkeypatch.setattr(OllamaProvider, "is_available", lambda self: True)
    assert sym.llm_enable("http://127.0.0.1:11434", "qwen2.5")[0]
    assert type(sym.mind.llm).__name__ != "RemoteLLMGuard"


# ============================================================ сломанный SIS не гасит ловушки

def edit_one_row(root):
    with sqlite3.connect(root / "immune_memory.sqlite3") as db:
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            db.execute(f"DROP TRIGGER {name}")
        assert db.execute("UPDATE immune_evidence SET summary='ничего не было' WHERE sequence=1").rowcount == 1


@pytest.mark.parametrize("damage", [edit_one_row, lambda root: (root / "sis_integrity" / "anchors.sqlite3").unlink()],
                         ids=["подделана строка иммунной памяти", "стёрты якоря SIS"])
def test_traps_and_seals_outlive_a_broken_sis(tmp_path, monkeypatch, damage):
    """Опыт 25 декабря: одна испорченная строка гасила SIS, за ним ловушки и обе печати, и секрет уходил наружу."""
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    root = tmp_path / "sym"
    s = Symbiont(root=root, show_recovery_phrase=False)
    secret = s.canaries.values()["api_key"]
    s.enable_tsk()
    s.create_memory_integrity_baseline()
    s.seal_memory_integrity()
    s.canaries.check(secret, "p2p.send")
    s.close()
    damage(root)
    s = Symbiont(root=root, show_recovery_phrase=False)
    try:
        assert s.sis_integrity is None and any("SIS выключен" in fault for fault in s.startup_faults())
        assert s.canaries.values()["api_key"] == secret
        assert s.p2p.canary_watch is s.canaries and s.service_desk.canary_watch is s.canaries
        assert s._llm_canary_check("текст " + secret) == ["api_key"]
        assert s.tsk_status()["seal"] == "valid"
        assert s._memory_integrity_status()["status"] == "VALID"
    finally:
        s.close()


def test_without_the_key_the_owner_hears_that_nothing_is_watched(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    root = tmp_path / "sym"
    Symbiont(root=root, show_recovery_phrase=False).close()
    (root / "sis_integrity" / "anchor.key").unlink()
    s = Symbiont(root=root, show_recovery_phrase=False)
    try:
        assert s.canaries is None
        assert any("ловушки для секретов не работают" in fault for fault in s.startup_faults())
    finally:
        s.close()


def test_a_broken_check_keeps_the_packet_at_home(sym, monkeypatch):
    monkeypatch.setattr(sym.canaries, "find", lambda data: 1 / 0)
    assert sym.p2p._canary_hit({"note": "привет"}, "p2p.send", "out") is True
    assert sym.p2p._canary_hit({"note": "привет"}, "p2p.tcp", "in") is False
