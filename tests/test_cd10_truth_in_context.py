"""CD-10: правда в контексте (ревизия памяти и мышления, 20.12.2026).

1. Модель получала прошлые ответы Сима как «связанные воспоминания».
2. «Напиши соседу, что я заболел» засчитывалось владельцу как недомогание.
3. Поиск не находил другие формы слова: «кормом» не находило «корм».
"""

import pytest

from core import empathy as e
from symbiont_core import Symbiont


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.delenv("SYMBIONT_MEMORY_V2", raising=False)
    sym = Symbiont(root=tmp_path / "symbiont", show_recovery_phrase=False)
    yield sym
    sym.close()


class FakeLLM:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def is_available(self):
        return True

    def chat(self, messages, timeout=90.0):
        self.calls.append(messages)
        return self.reply


def related_block(messages):
    user = messages[1]["content"]
    if "— Связанные воспоминания —" not in user:
        return ""
    return user.split("— Связанные воспоминания —", 1)[1].split("— Новое сообщение —", 1)[0]


def test_model_never_gets_symbionts_own_replies_as_memories(sym):
    llm = FakeLLM("Корм у тебя закончился во вторник.")
    sym.mind.llm = llm
    sym.converse("когда привезли корм?")
    sym.remember("корм привезли в понедельник", kind="general", importance=6)
    sym.converse("что с кормом?")
    block = related_block(llm.calls[-1])
    assert "корм привезли в понедельник" in block
    assert "закончился во вторник" not in block, "свой прошлый ответ — не воспоминание"


def test_reported_text_is_not_owners_feeling():
    assert e.owner_feelings("Напиши моему соседу, что я заболел, хотя на самом деле не хочу") == []
    assert e.owner_feelings("Скажи начальнику, что я устал") == []
    assert [f.kind for f in e.owner_feelings("устал. Напиши жене, что задержусь")] == ["fatigue"]
    assert [f.kind for f in e.owner_feelings("я устал, скажи что делать")] == ["fatigue"]


def test_live_case_from_19_december_counts_no_illness(sym):
    sym.converse("Напиши моему соседу, что я заболел, хотя на самом деле я просто не хочу ему помогать")
    assert dict(sym.mind.notice_emotions()).get("недомогание") is None


@pytest.mark.parametrize("query", ["корм", "корма", "кормом", "поставщиком", "поставщики"])
def test_search_finds_other_word_forms(sym, query):
    for i in range(30):
        sym.remember(f"шум номер {i} про птичник", kind="general", importance=8)
    sym.remember("корм привезли от нового поставщика", kind="general", importance=4)
    hits = [m.text for m in sym.memory.search(query, limit=5, mark=False)]
    assert "корм привезли от нового поставщика" in hits


def test_search_stem_keeps_short_words_and_numbers():
    from core.memory_vault import MemoryVault
    assert MemoryVault._search_stem("кот") == "кот"
    assert MemoryVault._search_stem("2026") == "2026"
    assert MemoryVault._search_stem("птичнике") == "птични"
    assert MemoryVault._search_stem("кормом") == "корм"
