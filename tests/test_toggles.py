"""Полигон переключателей: вкл/выкл во время работы на полном Симе."""
import json
import tempfile
from pathlib import Path

import pytest

import symbiont_core as sc
from pgi.sandbox.toggles import check_switch, fake_world, main, toggles_report, _new_sim


@pytest.fixture(scope="module")
def report():
    return toggles_report()


def one(name):
    with fake_world(), tempfile.TemporaryDirectory() as tmp:
        return check_switch(Path(tmp) / "rt", name)


def laws(result):
    return {v["law"] for v in result["violations"]}


def test_every_switch_holds_the_laws(report):
    assert report["violations"] == []
    assert {r["switch"] for r in report["results"]} == {"llm", "proactive", "listen", "immunity", "network"}
    assert report["closing"]["leftover"] == []


def test_restart_behaviour_is_reported(report):
    by = {r["switch"]: r["observations"] for r in report["results"]}
    assert "оставили включён → после перезапуска включён" in by["llm"]        # модель помнится
    assert "оставили включён → после перезапуска выключен" in by["listen"]    # микрофон — нет


def test_a_model_still_held_after_off_is_caught(monkeypatch):
    real = sc.Symbiont.llm_disable

    def leaky(self):
        keep = self.llm_provider
        real(self)
        self.mind.connect_llm(keep)                                       # кто-то забыл отпустить
    monkeypatch.setattr(sc.Symbiont, "llm_disable", leaky)
    assert "T2" in laws(one("llm"))


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_listening_that_does_not_stop_is_caught(monkeypatch):
    from core.ambient_listener import AmbientListener
    monkeypatch.setattr(AmbientListener, "stop", lambda self: True)
    assert {"T1", "T2"} & laws(one("listen"))


def test_permission_left_open_is_caught(monkeypatch):
    real = sc.Shell._cmd_listen_ambient

    def forgetful(self, arg):
        if arg.strip().lower() == "off":
            self.sym.listener.stop()
            return True
        return real(self, arg)
    monkeypatch.setattr(sc.Shell, "_cmd_listen_ambient", forgetful)
    assert "T2" in laws(one("listen"))


def test_switches_leave_honest_journal_events(tmp_path):
    with fake_world():
        sym = _new_sim(tmp_path / "rt")
        try:
            sym.llm_enable(url="http://127.0.0.1:11434/v1", model="qwen")
            sym.llm_disable()
            for cap in ("network_send", "network_receive"):
                sym.permissions.allow(cap)
            sym.p2p.udp_port = sym.p2p.tcp_port = 0
            sym.p2p.start()
            sym.p2p.stop()
            events = {e["type"]: e["payload"] for e in sym.journal.all_events()}
        finally:
            sym.close()
    assert events["llm.connected"] == {"host": "127.0.0.1", "model": "qwen", "local": True, "key_from_env": False}
    assert "llm.disconnected" in events
    assert "network.p2p_started" in events and "network.p2p_stopped" in events


def test_cli(capsys):
    assert main([]) == 0
    assert "Нарушений нет" in capsys.readouterr().out
