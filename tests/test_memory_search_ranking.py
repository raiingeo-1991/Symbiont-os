"""Точное совпадение не должно теряться среди случайных: в контекст модели попадает мало записей."""

from core.constants import MAX_MEMORY_RESULTS
from core.memory_vault import MemoryVault


class QuietJournal:
    def append(self, *args, **kwargs):
        return {"event_id": "test"}

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def test_strong_match_beats_many_weak_matches(tmp_path):
    vault = MemoryVault(tmp_path / "memory.sqlite3", QuietJournal())
    vault.remember("Кота зовут Барсик, вчера возил его к ветеринару", importance=5)
    for number in range(120):
        vault.remember(f"надо купить хлеб номер {number}", importance=6)
    for number in range(40):
        vault.remember(f"вчера видел диван номер {number}", importance=6)

    found = vault.search(
        "как зовут кота которого вчера возил к ветеринару",
        limit=MAX_MEMORY_RESULTS, mark=False,
    )
    assert "Барсик" in found[0].text
