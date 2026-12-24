"""Старое тускнеет, но не исчезает; модель видит воспоминания владельца с датами."""

from datetime import datetime, timedelta, timezone

import pytest

from core.constants import PROMPT_MEMORIES
from core.model_talk import when


class FakeModel:
    name = "fake"
    model = "fake"

    def __init__(self):
        self.messages = None

    def is_available(self):
        return True

    def chat(self, messages, **kwargs):
        self.messages = messages
        return "Понял, запомнил про собаку Рекса и реку."


@pytest.fixture
def sym(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from symbiont_core import Symbiont
    s = Symbiont(root=tmp_path / "sym", show_recovery_phrase=False)
    s.mind.llm = FakeModel()
    yield s
    s.close()


def remember(sym, text, days, kind="dialog", importance=5):
    memory_id = sym.memory.remember(text, kind=kind, importance=importance, source="human")
    memory_id = getattr(memory_id, "memory_id", memory_id)
    stamp = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    sym.memory.db.execute("UPDATE memories SET created_at=?, updated_at=? WHERE memory_id=?",
                          (stamp, stamp, memory_id))
    sym.memory.db.commit()
    return stamp


@pytest.mark.parametrize("days", [1, 24, 365, 3650])
def test_matching_memory_is_found_at_any_age(sym, days):
    remember(sym, "Кота зовут Барсик", days)
    found = sym.memory.search("как зовут кота", mark=False)
    assert "Кота зовут Барсик" in [m.text for m in found]


def test_newer_memory_comes_before_an_equal_older_one(sym):
    remember(sym, "Кота зовут Барсик", 300)
    remember(sym, "Кота зовут Мурзик", 1)
    found = [m.text for m in sym.memory.search("как зовут кота", mark=False)]
    assert found.index("Кота зовут Мурзик") < found.index("Кота зовут Барсик")


def test_old_memory_without_a_match_is_still_left_out(sym):
    remember(sym, "Кота зовут Барсик", 365)
    found = [m.text for m in sym.memory.search("прогноз погоды", mark=False)]
    assert "Кота зовут Барсик" not in found


@pytest.mark.parametrize("kind,loader", [("principle", "principles"), ("preference", "preferences")])
def test_principles_and_preferences_do_not_fade(sym, kind, loader):
    remember(sym, "Не врать мне никогда", 1000, kind=kind, importance=9)
    assert "Не врать мне никогда" in [m.text for m in getattr(sym.memory, loader)(5)]


def test_model_sees_dated_owner_memories_and_the_question_once(sym):
    stamps = [remember(sym, f"Собака Рекс гуляла у реки, случай {n}", n + 30) for n in range(12)]
    question = "что ты помнишь: собака Рекс гуляла у реки?"
    sym.mind.think(question)
    request, *talk = sym.mind.llm.messages
    shown = [line for line in request["content"].splitlines() if line.startswith("- ") and "случай" in line]
    assert len(shown) == PROMPT_MEMORIES
    assert when(stamps[0]) in request["content"] and when(stamps[0]).endswith("30 дн. назад")
    assert question not in request["content"] and [turn["content"] for turn in talk] == [question]


def test_own_replies_do_not_take_places_in_the_search(sym):
    for n in range(12):
        sym.converse(f"Моя собака Рекс вчера гуляла у реки, случай номер {n}")
    result = sym.converse("расскажи о прогулках собаки Рекс у реки")
    assert result["memories_used"]
    assert "symbiont" not in {m["source"] for m in result["memories_used"]}
