"""Вопросы не меняют порядок в памяти: частые записи не вытесняют нужную.

Замер 21.12.2026: каждый вопрос прибавлял вес всем двенадцати найденным записям,
подошли они или нет, и без потолка. Через 30 вопросов нужная запись попадала в
подсказку модели в 3 случаях из 11, хотя в самом начале — в 11 из 11.
"""

from datetime import datetime, timedelta, timezone

import pytest

from core.constants import RECALL_LIMIT
from core.memory_vault import MemoryVault

FACTS = [
    "Кота зовут Барсик", "Паспорт в верхнем ящике стола", "Отпуск с десятого июля",
    "Корм привезли в понедельник", "Масло в машине менял в марте", "Сестра живёт в Казани",
    "Врач просил сдать кровь", "На балконе вырос базилик", "Соседа зовут Пётр",
    "Ноутбук чинили в октябре", "Тренировка по вторникам", "Ключ от гаража у брата",
    "Купил зимние ботинки", "Дочка боится темноты", "Мёд стоит в кладовке",
]


class QuietJournal:
    def append(self, *args, **kwargs):
        return {"event_id": "test"}

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


@pytest.fixture
def vault(tmp_path):
    v = MemoryVault(tmp_path / "memory.sqlite3", QuietJournal())
    start = datetime.now(timezone.utc) - timedelta(days=40)
    for number, text in enumerate(FACTS):
        memory = v.remember(text, importance=5)
        stamp = (start + timedelta(days=number)).isoformat()
        v.db.execute("UPDATE memories SET created_at=?, updated_at=? WHERE memory_id=?",
                     (stamp, stamp, getattr(memory, "memory_id", memory)))
        v.db.commit()
    yield v
    v.close()


def recalls(vault, text):
    return vault.db.execute("SELECT recall_count FROM memories WHERE text=?", (text,)).fetchone()[0]


def test_recall_weight_has_a_ceiling(vault):
    row = dict(vault.db.execute("SELECT * FROM memories LIMIT 1").fetchone())
    row["importance"], row["recall_count"] = 10, 0
    fresh = vault._decay(row)
    row["recall_count"] = 5000
    assert vault._decay(row) == pytest.approx(fresh + RECALL_LIMIT)


def test_only_what_fits_the_question_is_recalled(vault):
    assert vault.search("где лежит паспорт", limit=12)[0].text == "Паспорт в верхнем ящике стола"
    assert recalls(vault, "Паспорт в верхнем ящике стола") == 1
    assert sum(recalls(vault, text) for text in FACTS) == 1, "посторонние записи не вспоминались"


def test_needed_memory_is_first_after_many_questions(vault):
    for _ in range(15):
        for question in ("как зовут кота", "где паспорт", "когда отпуск", "какая погода завтра"):
            vault.search(question, limit=12)
    assert vault.search("кто чинил ноутбук", limit=12)[0].text == "Ноутбук чинили в октябре"
    assert vault.search("ключ от гаража", limit=12)[0].text == "Ключ от гаража у брата"


def test_exact_words_beat_a_heavy_unrelated_memory(vault):
    vault.remember("Никогда не сдавать дом в аренду", importance=10)
    vault.db.execute("UPDATE memories SET recall_count=400 WHERE importance=10")
    vault.db.commit()
    assert vault.search("мёд в кладовке", limit=12)[0].text == "Мёд стоит в кладовке"
