"""Core local-first guarantees when every outbound HTTP request is unavailable."""

import urllib.error


def test_core_starts_and_converses_without_network_or_llm(tmp_path, monkeypatch):
    from symbiont_core import Symbiont

    def no_network(*args, **kwargs):
        raise OSError("network is disabled in this test")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
    sym = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert sym.llm_provider is None
        saved_id = sym.identity.id()
        sym.remember("Важный локальный факт: проект называется Север.", kind="general")
        result = sym.converse("Привет")
        assert result["response"]
        assert result["source"] in {"local", "local_reasoning", "owner_profile"}
    finally:
        sym.close()

    # Restart with the same local data while HTTP remains unavailable.
    restored = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        assert restored.identity.id() == saved_id
        assert restored.llm_provider is None
        assert restored.memory.count() >= 1
        result = restored.converse("Что ты помнишь о проекте?")
        assert result["response"]
    finally:
        restored.close()
