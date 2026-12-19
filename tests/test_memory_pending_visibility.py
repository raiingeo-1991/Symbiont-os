from pathlib import Path

from symbiont_core import Symbiont


def test_unconfirmed_external_memory_is_not_available_to_cognition(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMBIONT_MEMORY_V2", "1")
    local = Symbiont(root=tmp_path / "local", show_recovery_phrase=False)
    foreign = Symbiont(root=tmp_path / "foreign", show_recovery_phrase=False)
    try:
        local.create_memory_integrity_baseline()
        foreign_id = foreign.remember(
            "Foreign identity memory: private project codename", kind="principle"
        )
        foreign_record = foreign.memory.get_by_id(foreign_id)

        result = local._import_external_memory(foreign_record)

        assert result["status"] == "inserted"
        assert [item["memory_id"] for item in local.memory_integrity_pending()] == [foreign_id]

        # Canonical storage retains the record for owner review and export.
        assert local.memory.get_by_id(foreign_id) is not None
        assert any(item.memory_id == foreign_id for item in local.memory.all_memories(limit=None))

        # Unconfirmed data must not enter ordinary retrieval or Memory V2.
        assert local.memory.search("private project codename") == []
        assert all(item.memory_id != foreign_id for item in local.memory.important(100))
        assert all(item.memory_id != foreign_id for item in local.memory.by_kind("principle", 100))
        assert all(item.memory_id != foreign_id for item in local.memory.visible_memories(limit=None))
        assert all(item.item_id != foreign_id for item in local.memory_v2.search("private project codename", 20))
        assert local.memory_v2.search_records("private project codename", 20) == []

        # Owner confirmation makes it eligible without rewriting the memory.
        assert local.confirm_memory(foreign_id)["status"] == "VALID"
        assert local.memory.search("private project codename")[0].memory_id == foreign_id
        assert any(item.memory_id == foreign_id for item in local.memory_v2.search_records("private project codename", 20))
    finally:
        local.close()
        foreign.close()


def test_external_memory_is_quarantined_even_before_integrity_baseline(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    local = Symbiont(root=tmp_path / "local-no-baseline", show_recovery_phrase=False)
    foreign = Symbiont(root=tmp_path / "foreign-no-baseline", show_recovery_phrase=False)
    try:
        foreign_id = foreign.remember(
            "Unconfirmed cross-device memory: private identity detail", kind="principle"
        )
        record = foreign.memory.get_by_id(foreign_id)

        result = local._import_external_memory(record)

        assert result["status"] == "inserted"
        assert local.memory_integrity_pending()[0]["memory_id"] == foreign_id
        assert local.memory.search("private identity detail") == []
        assert all(item.memory_id != foreign_id for item in local.memory.principles(20))

        # Approval remains possible before a MemoryIntegrity baseline exists.
        status = local.confirm_memory(foreign_id)
        assert status["status"] == "BASELINE_MISSING"
        assert local.memory_integrity_pending() == []
        assert local.memory.search("private identity detail")[0].memory_id == foreign_id
    finally:
        local.close()
        foreign.close()


def test_untrusted_local_sensor_memory_is_quarantined_without_baseline(tmp_path):
    local = Symbiont(root=tmp_path / "local-sensor", show_recovery_phrase=False)
    try:
        memory_id = local.memory.remember(
            "Sensor observation: unknown person entered", source="sensor"
        )
        assert [item["memory_id"] for item in local.memory_integrity_pending()] == [memory_id]
        assert local.memory.search("unknown person entered") == []
    finally:
        local.close()


def test_pending_external_memory_remains_hidden_after_restart(tmp_path):
    root = tmp_path / "restart-local"
    local = Symbiont(root=root, show_recovery_phrase=False)
    foreign = Symbiont(root=tmp_path / "restart-foreign", show_recovery_phrase=False)
    try:
        foreign_id = foreign.remember(
            "Restart quarantine memory: private identity continuation", kind="principle"
        )
        record = foreign.memory.get_by_id(foreign_id)
        local._import_external_memory(record)
    finally:
        local.close()
        foreign.close()

    restarted = Symbiont(root=root, show_recovery_phrase=False)
    try:
        assert [item["memory_id"] for item in restarted.memory_integrity_pending()] == [foreign_id]
        assert restarted.memory.search("private identity continuation") == []
        assert restarted.confirm_memory(foreign_id)["status"] == "BASELINE_MISSING"
        assert restarted.memory.search("private identity continuation")[0].memory_id == foreign_id
    finally:
        restarted.close()
