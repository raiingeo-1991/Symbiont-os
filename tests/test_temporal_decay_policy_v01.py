"""Focused regression checks for the read-only temporal decay probe."""
from core.memory_vault import MemoryVault
from core.memory_decay import MemoryDecay
import core.memory_vault as memory_vault_module


def test_existing_no_decay_kinds_remain_unchanged_over_virtual_year(monkeypatch):
    monkeypatch.setattr(memory_vault_module, "seconds_ago", lambda _: 365 * 86400.0)
    vault = object.__new__(MemoryVault)
    for kind in ("rule", "principle", "preference"):
        row = {"importance": 8, "kind": kind, "recall_count": 0, "created_at": "virtual"}
        assert vault._decay(row) == 8.0


def test_existing_ordinary_memory_uses_one_linear_decay_slope(monkeypatch):
    vault = object.__new__(MemoryVault)
    row = {"importance": 7, "kind": "dialog", "recall_count": 0, "created_at": "virtual"}
    monkeypatch.setattr(memory_vault_module, "seconds_ago", lambda _: 30 * 86400.0)
    assert round(vault._decay(row), 6) == 2.5
    monkeypatch.setattr(memory_vault_module, "seconds_ago", lambda _: 60 * 86400.0)
    assert round(vault._decay(row), 6) == 0.0


def test_memory_decay_half_life_is_configurable_per_instance():
    one_day = MemoryDecay(half_life_seconds=86400)
    thirty_days = MemoryDecay(half_life_seconds=30 * 86400)
    a = one_day.apply("x", activation=1, importance=0.5, age_seconds=86400)
    b = thirty_days.apply("x", activation=1, importance=0.5, age_seconds=86400)
    assert round(a.activation, 6) == 0.5
    assert round(b.activation, 6) > 0.97


def test_memory_v2_decay_is_declared_non_destructive_and_shadow_only():
    # The source-level contract is explicit in the implementation. This test
    # intentionally does not instantiate a real vault or write any records.
    import inspect
    from core.memory_v2_runtime import MemoryV2Runtime
    source = inspect.getsource(MemoryV2Runtime.decay)
    assert "does not delete or physically modify memories" in source
    assert '"deleted": 0' in source
