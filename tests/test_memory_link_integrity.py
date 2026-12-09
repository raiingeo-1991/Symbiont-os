import pytest

from symbiont_core import EventJournal, MemoryVault


@pytest.fixture
def vault(tmp_path):
    vault = MemoryVault(tmp_path / "memory.sqlite3", EventJournal(tmp_path / "events.log"))
    yield vault
    vault.close()


def test_link_between_existing_records_is_stored(vault):
    first = vault.remember("Первое воспоминание")
    second = vault.remember("Второе воспоминание")

    vault.link(first, second, "common", 0.5)

    assert len(vault.links_of(first)) == 1


@pytest.mark.parametrize("side", ["from", "to", "both"])
def test_link_to_unknown_record_is_rejected(vault, side):
    real = vault.remember("Настоящее воспоминание")
    from_id = "missing-from" if side in ("from", "both") else real
    to_id = "missing-to" if side in ("to", "both") else real

    with pytest.raises(ValueError, match="unknown memory_id"):
        vault.link(from_id, to_id, "common", 0.5)

    assert vault.links_of(real) == []
    assert vault.links_of("missing-from") == []
    assert vault.links_of("missing-to") == []


def test_rejected_link_does_not_notify_listeners(vault):
    seen = []
    vault.add_link_listener(seen.append)
    real = vault.remember("Настоящее воспоминание")

    with pytest.raises(ValueError):
        vault.link(real, "missing", "common", 0.5)

    assert seen == []
