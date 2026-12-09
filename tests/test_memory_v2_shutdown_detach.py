from symbiont_core import Symbiont


def test_close_detaches_memory_v2_listeners_from_vault(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    vault = sym.memory

    assert sym._memory_v2_record_listener in vault._record_listeners
    assert sym._memory_v2_link_listener in vault._link_listeners

    assert sym.close() is True

    assert vault._record_listeners == []
    assert vault._link_listeners == []
    assert sym._memory_v2_record_listener is None
    assert sym._memory_v2_link_listener is None


def test_close_is_still_idempotent_after_detaching_listeners(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)

    assert sym.close() is True
    assert sym.close() is True


def test_close_without_memory_v2_does_not_touch_vault_listeners(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)

    assert sym._memory_v2_record_listener is None
    assert sym.close() is True
