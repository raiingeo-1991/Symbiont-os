from symbiont_core import Symbiont


def test_enabled_memory_v2_bootstraps_shadow_index_and_graph(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    root = tmp_path / "sym"

    first = Symbiont(root=root, show_recovery_phrase=False)
    first.remember(
        "Проект использует модульную архитектуру",
        kind="project",
        importance=9,
    )
    assert first.close() is True

    restarted = Symbiont(root=root, show_recovery_phrase=False)
    try:
        status = restarted.memory_v2.status()
        assert status["enabled"] is True
        assert status["last_refresh"]["indexed"] >= 1
        assert restarted.memory_v2.graph.status()["nodes"] >= 1
        assert status["writes_memory"] is False
        assert restarted.memory_v2_error is None
    finally:
        assert restarted.close() is True
