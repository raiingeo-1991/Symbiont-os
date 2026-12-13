"""SCE не учится на собственных ответах Сима в разговоре."""
from core.event_journal import EventJournal
from core.memory_vault import MemoryVault
from core.sce.observer import observe
from core.sce.store import KnowledgeStore

REPLY = ("Вывод: насос Гамма гудит.\nСтатус: следует из твоего правила и факта.\n"
         "Почему:\n• правило: «насос Гамма гудит, когда фильтр Альфа забит»")


def build(tmp_path, records):
    vault = MemoryVault(tmp_path / "memory.sqlite3", EventJournal(tmp_path / "events.log"))
    for text, kind, source in records:
        vault.remember(text, kind=kind, source=source)
    vault.close()
    store = KnowledgeStore(tmp_path / "sce" / "knowledge.jsonl")
    observe(tmp_path / "memory.sqlite3", store)
    return store


def names(store):
    return {c["name"].lower() for c in store.concepts.values()}


def test_reply_templates_do_not_become_concepts(tmp_path):
    store = build(tmp_path, [
        ("насос Гамма гудит, когда фильтр Альфа забит", "dialog", "human"),
        (REPLY, "dialog", "symbiont"),
        (REPLY, "dialog", "symbiont"),
    ])
    assert "статус" not in names(store) and "почему" not in names(store)
    assert any("гамма" in n for n in names(store))


def test_own_reply_adds_no_link_evidence(tmp_path):
    owner_only = build(tmp_path / "a", [("насос Гамма гудит, фильтр Альфа забит", "dialog", "human")])
    with_reply = build(tmp_path / "b", [
        ("насос Гамма гудит, фильтр Альфа забит", "dialog", "human"),
        ("Понял: насос Гамма гудит, фильтр Альфа забит", "dialog", "symbiont"),
    ])
    assert len(with_reply.links) == len(owner_only.links)


def test_reflection_notes_are_still_observed(tmp_path):
    store = build(tmp_path, [("Похоже, насос Гамма и фильтр Альфа связаны", "reflection", "reflection")])
    assert any("гамма" in n for n in names(store))
