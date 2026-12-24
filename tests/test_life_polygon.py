"""Полигон жизни: Сим проживает дни за секунды, а живая память и часы остаются нетронутыми."""

import datetime
import time

import pytest

from core import word_forms
from pgi.sandbox import life
from pgi.sandbox.life import Ask, Say

REAL_TIME, REAL_DATETIME = time.time, datetime.datetime


@pytest.fixture(scope="module")
def two_weeks(tmp_path_factory):
    root = tmp_path_factory.mktemp("life") / "sim"
    return life.live(life.plan(14, seed=5), root), root


def test_two_weeks_are_lived_and_measured(two_weeks):
    result, _ = two_weeks
    assert result["days"] == 14 and result["asked"] and result["said"] > 50
    assert result["restarts"] == 1 and result["faults"] == [] and result["journal"]["ok"]
    assert result["moved"] == {"day": 8, "memories": result["moved"]["memories"], "same": True}


def test_same_words_are_remembered_and_nothing_is_invented(two_weeks):
    result, _ = two_weeks
    exact = [a for a in result["asked"] if a["kind"] in ("слова", "правило")]
    unknown = [a for a in result["asked"] if a["needle"] is None]
    assert exact and all(a["verdict"] == "верно" for a in exact)
    invented = [a for a in unknown if a["verdict"] == "неверно"]
    # Без словаря форм слова сравниваются по буквам, и редкая ошибка возможна.
    assert unknown and len(invented) <= (0 if word_forms.available() else 1), invented


def test_life_ends_today_and_the_clock_comes_back(two_weeks):
    from core.memory_vault import MemoryVault
    from core import utils
    _, root = two_weeks
    assert time.time is REAL_TIME and datetime.datetime is REAL_DATETIME
    assert utils.datetime is REAL_DATETIME

    class Journal:
        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    vault = MemoryVault(root / "memory.sqlite3", Journal())
    try:
        days = {m.created_at[:10] for m in vault.all_memories(limit=None)}
    finally:
        vault.close()
    now = REAL_DATETIME.now(datetime.timezone.utc)
    assert max(days) <= now.date().isoformat()
    assert min(days) <= (now - datetime.timedelta(days=12)).date().isoformat()


def test_a_folder_with_someones_memory_is_not_touched(tmp_path):
    (tmp_path / "memory.sqlite3").write_text("чужое", encoding="utf-8")
    with pytest.raises(ValueError, match="не пустая"):
        life.live([Say(1, "привет"), Ask(2, "кто я?", None, "не было")], tmp_path)
    assert (tmp_path / "memory.sqlite3").read_text(encoding="utf-8") == "чужое"


def test_plan_is_repeatable_and_never_asks_before_telling():
    assert life.plan(90, seed=2) == life.plan(90, seed=2) != life.plan(90, seed=3)
    events = life.plan(90, seed=2)
    told = {}
    for event in sorted(events, key=lambda e: (e.day, isinstance(e, Ask))):
        if isinstance(event, Say):
            told.setdefault(event.text, event.day)
        elif event.needle and event.kind != "правило":
            assert any(event.needle in text for text in told), event
    same_day = [(e.day, e.needle) for e in events if isinstance(e, Ask) and e.kind in ("слова", "смысл")]
    assert len(same_day) == len(set(same_day)), "ответ на один вопрос не подсказывает другому"


@pytest.mark.parametrize("answer,ask,verdict", [
    ("С твоих слов (1.01): «Кота зовут Пират».", Ask(1, "?", "Пират", "слова"), "верно"),
    ("В памяти этого нет. Расскажи — и я запомню.", Ask(1, "?", "Пират", "слова"), "не помню"),
    ("Точного ответа не помню. Ближе всего (1.01): «Кот спал».", Ask(1, "?", None, "не было"), "оговорка"),
    ("С твоих слов (1.01): «Кот спал».", Ask(1, "?", None, "не было"), "неверно"),
    ("С твоих слов: «Тренировка в пятницу». Ещё (1.01): «Тренировка в среду».",
     Ask(1, "?", "пятницу", "перемены", outdated="среду"), "верно"),
    ("С твоих слов: «Тренировка в среду». Ещё (1.01): «Тренировка в пятницу».",
     Ask(1, "?", "пятницу", "перемены", outdated="среду"), "неверно"),
    ("Я этого не знаю.", Ask(1, "?", None, "не было"), "не помню"),
])
def test_judge(answer, ask, verdict):
    assert life.judge(answer, ask) == verdict


def test_own_story_from_a_file(tmp_path, capsys):
    story = tmp_path / "моя.txt"
    story.write_text("# моя жизнь\n1 | Кота зовут Барсик\n2 | Погода ясная\n"
                     "3 ? как зовут кота? = Барсик\n3 ? где лежит дрель? = -\n", encoding="utf-8")
    kept = tmp_path / "сим"
    assert life.main(["--story", str(story), "--keep", str(kept)]) == 0
    out = capsys.readouterr().out
    assert "100%" in out and "честно признался 1 из 1" in out and "--root" in out
    assert (kept / "memory.sqlite3").exists()


@pytest.mark.parametrize("text,problem", [
    ("завтра купить хлеб", "строка 1"),
    ("1 | привет\n2 ? как дела", "строка 2"),
    ("1 | привет\n2 ? как зовут кота? = Барсик", "не рассказывали"),
    ("1 | привет", "нет ни одного вопроса"),
])
def test_mistakes_in_the_file_are_named(tmp_path, capsys, text, problem):
    story = tmp_path / "s.txt"
    story.write_text(text, encoding="utf-8")
    assert life.main(["--story", str(story)]) == 2
    assert problem in capsys.readouterr().out


def test_shell_command_asks_for_a_sensible_number(tmp_path, monkeypatch, capsys):
    import subprocess
    from types import SimpleNamespace
    from symbiont_core import Shell, Symbiont
    sym = Symbiont(root=tmp_path, show_recovery_phrase=False)
    called = []
    monkeypatch.setattr(subprocess, "run",
                        lambda args, **kw: called.append(args) or SimpleNamespace(stdout="готово", returncode=0))
    try:
        shell = Shell(sym)
        shell.execute("pgi жизнь ноль")
        assert not called and "Usage" in capsys.readouterr().out
        shell.execute("pgi жизнь 90")
        assert called[0][1:] == ["-m", "pgi.sandbox.life", "--days", "90"]
    finally:
        sym.close()
