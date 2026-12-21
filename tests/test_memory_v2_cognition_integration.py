from pathlib import Path

from core.memory_v2_runtime import MemoryV2Runtime
from symbiont_core import CognitiveEngine, ContextBus, EventJournal, MemoryVault


def _vault(tmp_path):
    return MemoryVault(
        tmp_path / "memory.sqlite3",
        EventJournal(tmp_path / "events.log"),
    )


def test_get_by_id_is_read_only_for_recall_statistics(tmp_path):
    vault = _vault(tmp_path)
    try:
        memory_id = vault.remember("Владелец изучает орбитальную механику")
        before = vault.get_by_id(memory_id)
        assert before.recall_count == 0

        fetched = vault.get_by_id(memory_id)

        assert fetched is not None
        assert fetched.memory_id == memory_id
        assert fetched.recall_count == 0
        assert vault.get_by_id("missing-memory") is None
    finally:
        vault.close()


def test_runtime_resolves_associative_hits_to_canonical_records(tmp_path):
    vault = _vault(tmp_path)
    try:
        memory_id = vault.remember(
            "Владелец изучает орбитальную механику",
            kind="experience",
        )
        runtime = MemoryV2Runtime(vault, enabled=True, shadow=True)
        runtime.refresh()

        records = runtime.search_records("орбитальную механику", limit=3)

        assert [record.memory_id for record in records] == [memory_id]
        assert records[0].text == "Владелец изучает орбитальную механику"
        # Resolving an ID is read-only unless recall accounting is requested.
        assert vault.get_by_id(memory_id).recall_count == 0
    finally:
        vault.close()


def test_runtime_search_records_supports_exclusion_and_recall_accounting(tmp_path):
    vault = _vault(tmp_path)
    try:
        first_id = vault.remember("Владелец изучает орбитальную механику")
        second_id = vault.remember("Орбитальная механика помогает планировать полёты")
        runtime = MemoryV2Runtime(vault, enabled=True, shadow=True)
        runtime.refresh()

        records = runtime.search_records(
            "орбитальная механика",
            limit=5,
            exclude_ids={first_id},
            mark_recall=True,
        )

        assert records
        assert first_id not in {record.memory_id for record in records}
        assert second_id in {record.memory_id for record in records}
        assert vault.get_by_id(second_id).recall_count == 1
        assert vault.get_by_id(first_id).recall_count == 0
    finally:
        vault.close()


def test_cognitive_retrieval_adds_v2_context_without_duplicates(tmp_path):
    vault = _vault(tmp_path)
    try:
        base_id = vault.remember("Обычный контекст основного поиска")
        associated_id = vault.remember(
            "Владелец изучает орбитальную механику",
            kind="experience",
        )
        base_record = vault.get_by_id(base_id)
        # Isolate the integration behavior: canonical search supplies one
        # result, while the associative index supplies an additional result.
        vault.search = lambda _query, limit=12, **kwargs: [base_record]
        vault.important = lambda _limit=5: []

        runtime = MemoryV2Runtime(vault, enabled=True, shadow=True)
        runtime.refresh()
        mind = CognitiveEngine(vault, ContextBus(), EventJournal(tmp_path / "mind.log"), memory_v2=runtime)

        memories = mind._retrieve_memories("изучает")
        ids = [record.memory_id for record in memories]

        assert ids == [base_id, associated_id]
        assert len(ids) == len(set(ids))
        assert vault.get_by_id(associated_id).recall_count == 1
    finally:
        vault.close()


def test_disabled_v2_preserves_vault_only_retrieval(tmp_path):
    vault = _vault(tmp_path)
    try:
        memory_id = vault.remember("Каноническая память Symbiont")
        record = vault.get_by_id(memory_id)
        vault.search = lambda _query, limit=12, **kwargs: [record]
        vault.important = lambda _limit=5: []
        runtime = MemoryV2Runtime(vault, enabled=False, shadow=True)
        mind = CognitiveEngine(vault, ContextBus(), EventJournal(tmp_path / "mind.log"), memory_v2=runtime)

        memories = mind._retrieve_memories("Symbiont")

        assert [item.memory_id for item in memories] == [memory_id]
        assert vault.get_by_id(memory_id).recall_count == 0
    finally:
        vault.close()


def test_symbiont_wires_enabled_runtime_into_cognitive_engine(tmp_path, monkeypatch):
    from symbiont_core import Symbiont

    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    try:
        assert sym.mind.memory_v2 is sym.memory_v2
        assert sym.mind.memory_v2.enabled is True
    finally:
        assert sym.close() is True
