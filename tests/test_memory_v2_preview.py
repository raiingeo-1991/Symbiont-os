"""Memory V2: шкала важности и предпросмотр, который ничего не пишет."""
import io
import sqlite3
from contextlib import redirect_stdout
from pathlib import Path

from core.memory_v2_runtime import MemoryV2Runtime, vault_importance
from symbiont_core import Shell, Symbiont


def test_vault_scale_is_translated_for_forgetting():
    assert vault_importance(10) == 1.0 and vault_importance(5) == 0.5 and vault_importance(0.3) == 0.3
    rt = MemoryV2Runtime(memory_vault=None, enabled=True)
    rule = rt.decay_score(importance=vault_importance(10), activation=1.0, age_seconds=86400 * 30)
    chat = rt.decay_score(importance=vault_importance(5), activation=1.0, age_seconds=86400 * 30)
    assert rule.priority > chat.priority                  # раньше были равны: оба обрезались до 1.0


def rows(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return db.execute("select * from memories order by memory_id").fetchall()
    finally:
        db.close()


def test_preview_is_read_only(tmp_path):
    with redirect_stdout(io.StringIO()):
        sym = Symbiont(Path(tmp_path / "data"), show_recovery_phrase=False)
    sym.remember("насос Гамма гудит, когда фильтр забит", importance=10)
    sym.remember("фильтр забит, насос Гамма гудит")
    before = rows(tmp_path / "data" / "memory.sqlite3")
    out = io.StringIO()
    with redirect_stdout(out):
        Shell(sym).execute("память2 что с насосом Гамма?")
    assert rows(tmp_path / "data" / "memory.sqlite3") == before
    text = out.getvalue()
    assert "только чтение" in text and "Обычный поиск нашёл" in text


def test_normal_search_still_marks_recall(tmp_path):
    with redirect_stdout(io.StringIO()):
        sym = Symbiont(Path(tmp_path / "data"), show_recovery_phrase=False)
    sym.remember("насос Гамма гудит")
    before = rows(tmp_path / "data" / "memory.sqlite3")
    sym.memory.search("насос Гамма")
    assert rows(tmp_path / "data" / "memory.sqlite3") != before


def test_preview_reads_memory_from_old_to_new(tmp_path):
    with redirect_stdout(io.StringIO()):
        sym = Symbiont(Path(tmp_path / "data"), show_recovery_phrase=False)
    for text in ("Мне нравится работать ночью", "Мне нравится работать ночью", "Паспорт в синей папке",
                 "Теперь мне нравится работать утром", "Мне нравится работать утром"):
        sym.remember(text)
    assert sym.memory_v2_preview()["generalizations"] == ["Мне нравится работать утром"]
