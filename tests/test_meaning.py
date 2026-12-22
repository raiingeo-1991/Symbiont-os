"""Поиск по смыслу и «кто есть кто»: карта слов снаружи, память не уходит, найденное — догадка."""

import gzip
import io
import json
import struct
import tarfile
from array import array

import pytest

from core import word_forms
from core.aliases import Aliases
from core.meaning import WordMap, WordMapError

needs_words = pytest.mark.skipif(not word_forms.available(), reason="нужен pymorphy3")


def write_map(path, words):
    """Крошечная карта в формате Navec: у каждого слова два числа, по одному на часть."""
    levels = sorted({value for pair in words.values() for value in pair})
    counts = struct.pack(f"<{len(words)}I", *([1] * len(words)))
    vocabulary = struct.pack("<I", len(words)) + counts + "\n".join(words).encode()
    codes = bytes(levels.index(value) for pair in words.values() for value in pair)
    numbers = (struct.pack("<4I", len(words), 2, 2, len(levels)) + codes
               + array("f", levels * 2).tobytes())
    meta = json.dumps({"id": "крошка", "protocol": 1}).encode()
    with tarfile.open(path, "w") as tar:
        for name, data in (("meta.json", meta), ("vocab.bin", gzip.compress(vocabulary)), ("pq.bin", numbers)):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


@pytest.fixture
def words(tmp_path):
    return write_map(tmp_path / "words.tar", {
        "стоматолог": (1.0, 0.0), "зубной": (1.0, 0.1), "врач": (0.9, 0.1),
        "лодка": (0.0, 1.0), "гараж": (0.1, 1.0)})


@pytest.fixture
def sym(tmp_path):
    import symbiont_core
    made = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    yield made
    made.close()


def test_map_is_read_and_bad_files_are_named(tmp_path, words):
    word_map = WordMap(words)
    assert len(word_map) == 5 and word_map.size == 2
    assert list(word_map.vector(word_map.find("стоматолог"))) == [1.0, 0.0]
    assert word_map.find("дрель") is None
    word_map.close()
    bad = tmp_path / "bad.tar"
    bad.write_bytes(b"no")
    for path in (bad, tmp_path / "нет.tar"):
        with pytest.raises(WordMapError):
            WordMap(path)


def test_found_by_meaning_is_only_a_guess(sym, words):
    sym.converse("Лодка в гараже")
    sym.converse("Зубной врач на Лесной")
    assert "Лесной" not in sym.converse("к какому стоматологу идти?")["response"]
    sym.meaning_enable(words)
    if not word_forms.available():
        return                      # без словаря «стоматологу» не привести к начальной форме
    answer = sym.converse("к какому стоматологу идти?")["response"]
    assert answer.startswith("Точного ответа не помню") and "Лесной" in answer.split("\n")[0]


def test_choice_survives_restart_and_a_lost_file_is_said(tmp_path, words):
    import symbiont_core
    root = tmp_path / "sim"
    first = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
    assert first.meaning_enable(words)["enabled"]
    first.close()
    second = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
    assert second.meaning_status()["map"] == "крошка"
    second.close()
    words.unlink()
    third = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
    try:
        status = third.meaning_status()
        assert not status["enabled"] and "не загрузилась" in status["error"]
        assert third.converse("Кота зовут Пират")["response"]
        third.meaning_disable()
        assert third.meaning_status()["error"] is None
    finally:
        third.close()


def test_map_in_the_usual_place_is_always_on(tmp_path, words, monkeypatch, capsys):
    """Владелец 22.12.2026: «пусть включённым будет всегда». Выключить может только он сам."""
    import symbiont_core
    from ui.shell import Shell
    usual = tmp_path / "home" / "карта.tar"
    monkeypatch.setattr(symbiont_core.Symbiont, "MEANING_FILES", (str(usual),))
    monkeypatch.delenv("SYMBIONT_WORD_MAP")
    root = tmp_path / "sim"

    def started():
        sym = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
        Shell(sym).banner()
        sym.close()
        return capsys.readouterr().out

    assert "Поиск по смыслу: выключен" in started()        # карты ещё нет
    usual.parent.mkdir()
    usual.write_bytes(words.read_bytes())
    assert "Поиск по смыслу: включён" in started()         # нашлась сама
    # Переезд: прежнего пути на новом устройстве нет, а обычное место есть.
    (root / "meaning.json").write_text('{"file": "/data/data/com.termux/нет.tar"}', encoding="utf-8")
    assert "Поиск по смыслу: включён" in started()
    sym = symbiont_core.Symbiont(root=root, show_recovery_phrase=False)
    sym.meaning_disable()
    sym.close()
    assert "Поиск по смыслу: выключен" in started()        # отказ владельца сильнее
    (root / "meaning.json").write_text("не json", encoding="utf-8")
    assert "Поиск по смыслу: включён" in started()


def test_only_the_owner_can_switch_it(sym, words):
    from core.provenance import PEER, acting_as
    with acting_as(PEER), pytest.raises(Exception):
        sym.meaning_enable(words)
    assert not sym.meaning_status()["enabled"]


def test_shell_command(sym, words, capsys):
    from ui.shell import Shell
    shell = Shell(sym)
    shell.execute("смысл")
    assert "выключен" in capsys.readouterr().out
    shell.execute(f"смысл {words}.нет")
    assert "Не вышло" in capsys.readouterr().out
    shell.execute("смысл жизни в детях")
    assert sym.memory.search("детях") and "Не вышло" not in capsys.readouterr().out
    shell.execute(f"смысл {words}")
    assert "крошка" in capsys.readouterr().out
    shell.execute("смысл выкл")
    assert not sym.meaning_status()["enabled"]


@needs_words
@pytest.mark.parametrize("text,links", [
    ("Мою жену зовут Ольга", {("жена", "ольга")}),
    ("Костя — мой брат", {("брат", "костя")}),
    ("Сына моей сестры зовут Артём", set()),
    ("Мама Соне шапку связала", set())])
def test_who_is_who(text, links):
    assert Aliases.links_in(text) == links


@needs_words
def test_strangers_do_not_teach_names(sym):
    sym.remember("Мою жену зовут Ольга")
    sym.memory.remember("Мою жену зовут Жанна", source="mic")
    assert "ольга" in sym.mind.aliases.of("жена") and "жанна" not in sym.mind.aliases.of("жена")
    sym.converse("У Ольги аллергия на орехи")
    assert "орехи" in sym.converse("на что аллергия у жены?")["response"]
