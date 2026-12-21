"""Поиск по памяти узнаёт разные формы одного слова, а без словаря работает как раньше."""

import pytest

from core import word_forms
from core.memory_vault import MemoryVault


class QuietJournal:
    def append(self, *args, **kwargs):
        return {"event_id": "test"}

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


@pytest.fixture
def vault(tmp_path):
    v = MemoryVault(tmp_path / "memory.sqlite3", QuietJournal())
    yield v
    v.close()


def old_memory(vault, text):
    """Старая запись попадает в ответ только по словам, а не как «важная»."""
    vault.remember(text, importance=5)
    vault.db.execute("UPDATE memories SET created_at='2025-01-01T00:00:00+00:00'")
    vault.db.commit()


def found(vault, query):
    return [m.text for m in vault.search(query, mark=False)]


@pytest.mark.parametrize("query,text", [
    ("пёс", "Гулял с псом у реки"),
    ("где был ребёнок?", "Дети поехали к бабушке"),
    ("идти", "Вчера шёл домой пешком"),
    ("уши", "Болит ухо"),
    ("друзья", "Подарил другу книгу"),
])
def test_another_form_of_the_word_is_found(vault, query, text):
    pytest.importorskip("pymorphy3")
    old_memory(vault, text)
    assert text in found(vault, query)


@pytest.mark.parametrize("dictionary", [True, False])
@pytest.mark.parametrize("query,text", [
    ("Пётр", "Сосед Пётр принёс мёд"),
    ("мёд", "Сосед Пётр принёс мёд"),
    ("ёлку", "Купили елку"),
])
def test_words_with_yo_are_found(vault, monkeypatch, query, text, dictionary):
    if not dictionary:
        monkeypatch.setattr(word_forms, "forms_of", lambda word: ())
    old_memory(vault, text)
    assert text in found(vault, query)


def test_memory_with_yo_is_found_by_a_query_without_it(vault):
    pytest.importorskip("pymorphy3")
    old_memory(vault, "Сосед принёс мёд")
    assert found(vault, "мед") == ["Сосед принёс мёд"]


def test_function_words_are_not_expanded():
    pytest.importorskip("pymorphy3")
    for word in ("что", "как", "мне", "для", "или"):
        assert word_forms.forms_of(word) == ()


def test_search_works_without_the_dictionary(vault, monkeypatch):
    word_forms.forms_of.cache_clear()
    monkeypatch.setattr(word_forms, "_analyzer", lambda: None)
    try:
        assert word_forms.forms_of("ребёнок") == ()
        old_memory(vault, "Купил собаке новый ошейник")
        assert found(vault, "собака") == ["Купил собаке новый ошейник"]
        assert found(vault, "ребёнок") == []
    finally:
        word_forms.forms_of.cache_clear()


@pytest.mark.parametrize("query", ['"', "a* OR b", "NEAR(пёс)", "", "???", "NOT дети"])
def test_strange_queries_do_not_break_the_search(vault, query):
    old_memory(vault, "Дети поехали к бабушке")
    vault.search(query, mark=False)


@pytest.mark.parametrize("told,asked", [
    ("Дети поехали к бабушке", "где был ребёнок?"),
    ("Сосед Пётр принёс мёд", "что принёс Пётр?"),
    ("Гулял с псом у реки", "где гулял пёс?"),
])
def test_owner_is_answered_in_conversation_without_a_model(tmp_path, monkeypatch, told, asked):
    pytest.importorskip("pymorphy3")
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    sym = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    try:
        sym.converse(told)
        assert told in sym.converse(asked)["response"]
        assert "этого нет" in sym.converse("где лежит паспорт?")["response"]
    finally:
        sym.close()
