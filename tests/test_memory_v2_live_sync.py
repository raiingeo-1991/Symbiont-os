from symbiont_core import Symbiont


def test_new_vault_memory_is_incrementally_indexed_in_memory_v2(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        memory_id = sym.remember(
            "Проверка синхронизации MemoryVault и Memory V2",
            kind="experience",
            importance=8,
        )

        canonical = sym.memory.get_by_id(memory_id)
        indexed = sym.memory_v2.associative.get(memory_id)
        graph_node = sym.memory_v2.graph.get_node(memory_id)

        assert canonical is not None
        assert indexed is not None
        assert indexed.content == canonical.text
        assert graph_node is not None
        assert graph_node.content == canonical.text
    finally:
        assert sym.close() is True


def test_memory_v2_listener_failure_does_not_rollback_vault_write(tmp_path):
    from symbiont_core import EventJournal, MemoryVault

    vault = MemoryVault(tmp_path / "memory.sqlite3", EventJournal(tmp_path / "events.log"))
    try:
        def broken_listener(_record):
            raise RuntimeError("shadow index unavailable")

        vault.add_record_listener(broken_listener)
        memory_id = vault.remember("Каноническая запись сохраняется независимо от V2")

        assert vault.get_by_id(memory_id) is not None
        assert vault.last_record_listener_errors
        assert "shadow index unavailable" in vault.last_record_listener_errors[0]
    finally:
        vault.close()


def test_new_vault_link_is_incrementally_indexed_in_both_shadow_graphs(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        first = sym.remember("Опыт кормления птиц и контроль воды", kind="experience")
        second = sym.remember("Контроль воды на ферме", kind="experience")

        sym.memory.link(first, second, "common", 0.35)

        assoc = sym.memory_v2.associative.related(first, relation="common")
        graph = sym.memory_v2.graph.related(first, relation="common")

        assert len(assoc) == 1
        assert assoc[0][0].strength == 0.35
        assert len(graph) == 1
        assert graph[0][0].weight == 0.35
    finally:
        assert sym.close() is True


def test_live_link_update_mirrors_strength_decrease_exactly(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        first = sym.remember("Первая связанная память о системе", kind="experience")
        second = sym.remember("Вторая связанная память о системе", kind="experience")

        sym.memory.link(first, second, "common", 0.9)
        sym.memory.link(first, second, "common", 0.2)

        assoc = sym.memory_v2.associative.related(first, relation="common")
        graph = sym.memory_v2.graph.related(first, relation="common")

        assert len(assoc) == 1
        assert assoc[0][0].strength == 0.2
        assert len(graph) == 1
        assert graph[0][0].weight == 0.2
    finally:
        assert sym.close() is True


def test_vault_link_listener_failure_does_not_rollback_canonical_link(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        first = sym.remember("Каноническая память номер один", kind="experience")
        second = sym.remember("Каноническая память номер два", kind="experience")

        def fail_index(_link):
            raise RuntimeError("shadow graph unavailable")

        sym.memory_v2.index_link = fail_index
        sym.memory.link(first, second, "common", 0.6)

        canonical_links = sym.memory.links_of(first)
        assert len(canonical_links) == 1
        assert canonical_links[0]["strength"] == 0.6
        assert sym.memory.last_link_listener_errors
        assert "shadow graph unavailable" in sym.memory.last_link_listener_errors[0]
    finally:
        assert sym.close() is True


def test_vault_links_are_rebuilt_into_experience_graph_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    root = tmp_path / "symbiont"
    first_sym = Symbiont(root=root, show_recovery_phrase=False)
    first = first_sym.remember("Память о кормлении и воде", kind="experience")
    second = first_sym.remember("Контроль воды и кормления", kind="experience")
    first_sym.memory.link(first, second, "common", 0.45)
    assert first_sym.close() is True

    restored = Symbiont(root=root, show_recovery_phrase=False)
    try:
        assoc = restored.memory_v2.associative.related(first, relation="common")
        graph = restored.memory_v2.graph.related(first, relation="common")
        assert len(assoc) == 1
        assert assoc[0][0].strength == 0.45
        assert len(graph) == 1
        assert graph[0][0].weight == 0.45
    finally:
        assert restored.close() is True


def test_refresh_reconciles_stale_shadow_link_weights_from_vault(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        first = sym.remember("Каноническая первая память", kind="experience")
        second = sym.remember("Каноническая вторая память", kind="experience")
        sym.memory.link(first, second, "common", 0.2)

        # Simulate a stale shadow projection left by an interrupted/failed
        # previous synchronization. The canonical Vault value is still 0.2.
        assert sym.memory_v2.associative.set_relation(
            first, second, "common", 0.9
        )
        assert sym.memory_v2.graph.set_edge(
            first, second, "common", 0.9
        )

        result = sym.memory_v2.refresh()

        assoc = sym.memory_v2.associative.related(first, relation="common")
        graph = sym.memory_v2.graph.related(first, relation="common")
        assert result["graph_nodes"] >= 2
        assert len(assoc) == 1
        assert assoc[0][0].strength == 0.2
        assert len(graph) == 1
        assert graph[0][0].weight == 0.2
    finally:
        assert sym.close() is True


def test_refresh_rebuilds_experience_graph_nodes_and_links(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        first = sym.remember("Восстановление первой памяти", kind="experience")
        second = sym.remember("Восстановление второй памяти", kind="experience")
        sym.memory.link(first, second, "common", 0.4)

        # Drop only the disposable projection; MemoryVault remains intact.
        sym.memory_v2.graph._nodes.clear()
        sym.memory_v2.graph._edges.clear()

        result = sym.memory_v2.refresh()
        graph = sym.memory_v2.graph.related(first, relation="common")

        assert result["graph_nodes"] >= 2
        assert len(graph) == 1
        assert graph[0][0].weight == 0.4
    finally:
        assert sym.close() is True
