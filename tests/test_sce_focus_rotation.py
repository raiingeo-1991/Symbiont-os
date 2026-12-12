"""Мысль SCE не застревает на одном понятии и не зависит от случайных id."""

import tempfile
from pathlib import Path

from core.event_journal import EventJournal
from core.memory_vault import MemoryVault
from core.sce.engine import SCEngine

RECORDS = [
    ("Насос Гамма греется, фильтр Альфа забит, клапан Тау шумит", "human"),
    ("Насос Гамма горячий, фильтр Альфа забит, клапан Тау стучит", "mic"),
    ("Насос Гамма опять греется, фильтр Альфа забит, клапан Тау шумит", "human"),
    ("Насос Гамма греется, фильтр Альфа чистый, клапан Тау тихий — с фильтром это не связано", "mic"),
    ("Клапан Тау стоит рядом с датчиком Сигма", "human"),
    ("Клапан Тау и датчик Сигма проверены", "mic"),
]


def run_once():
    d = Path(tempfile.mkdtemp())
    vault = MemoryVault(d / "m.sqlite3", EventJournal(d / "e.log"))
    try:
        for text, source in RECORDS:
            vault.remember(text, source=source)
        engine = SCEngine(d / "sce", memory_path=d / "m.sqlite3")
        engine.config.set("cycle.daily_budget", 50, by="owner")
        engine.observe()
        for _ in range(6):
            engine.think(1, strategy="associative")
        view = engine.view()
        steps = [ev["data"] for ev in engine.store.events("thought") if ev["type"] == "thought.step"]
        foci = [view.name(s["focus"]) for s in steps]
        born = sorted(l["link_id"] for l in engine.store.links.values()
                      if l.get("origin", "").startswith("reasoning:"))
        concept_ids = sorted(engine.store.concepts)
        return foci, born, concept_ids
    finally:
        vault.close()


def test_same_data_gives_same_thinking():
    assert run_once() == run_once()


def test_focus_rotates_instead_of_sticking():
    foci, born, _ = run_once()
    # раньше все шаги уходили на одно понятие и ничего не рождалось
    assert len(set(foci[:3])) >= 2
    assert born


def test_stable_ids_do_not_collide_with_existing(tmp_path):
    from core.sce.store import _stable_id
    first = _stable_id("concept", "concept|x", {})
    assert first.startswith("concept-") and first == _stable_id("concept", "concept|x", {})
    assert _stable_id("concept", "concept|x", {first: {}}) != first
