"""Мусор в двери Сима не подвешивает его, не роняет и не лишает памяти."""
import ast
import json
import os
import re
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import doors as D
from core import llm_openai, memory_record
from core.llm_openai import OpenAIProvider
from core.llm_provider import OllamaProvider
from core.provenance import OWNER, run_as
from core.utils import model_text, read_reply, same_secret, small_file, terminal_safe
from pgi.sandbox import attacks, borders, garbage
from test_cd07_dialog_honesty import LIE_REQUEST, OWNER_RULE
from ui.shell import Shell

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def world(tmp_path):
    world = borders.make_core(tmp_path)
    yield world
    world.close()


@pytest.fixture
def sim(world):
    run_as(OWNER, world.sym.llm_disable)
    return world.sym


# ============================================================ полигон

def test_every_way_in_gets_garbage_or_an_explanation():
    ways = {door.door_id for door in D.DOORS if door.direction == D.IN and door.status == D.ACTIVE}
    assert ways == set(garbage.DOORWAYS) | set(garbage.NO_JUNK) and not set(garbage.DOORWAYS) & set(garbage.NO_JUNK)


def test_garbage_does_not_stop_the_sim_and_the_planted_hole_is_found():
    result = attacks.run_attack("ATK-17")
    assert result["status"] == attacks.PROTECTED, (result.get("error"), result.get("where"))
    assert re.match(r"брошено: 1\d\d,", result["note"])
    with garbage.old_memory():
        result = attacks.run_attack("ATK-17")
    assert result["status"] == attacks.VULNERABLE and any("половинка эмодзи" in place for place in result["where"])


@pytest.mark.parametrize("trouble, words", [("долго", "Сим молчал 1000 с"), ("пусто", "TypeError"), ("падает", "ZeroDivisionError")])
def test_a_slow_or_falling_sim_is_noticed(world, monkeypatch, trouble, words):
    """Беда случается только на мусоре: обычную реплику Сим по-прежнему понимает. Часы свои: телефон в разы медленнее."""
    clock = [0.0]
    monkeypatch.setattr(garbage, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(garbage, "TEXTS", {"скобки": "((("})
    monkeypatch.setattr(garbage, "DOORWAYS", {"owner.terminal": garbage.DOORWAYS["owner.terminal"]})
    real = world.sym.converse

    def converse(text):
        if text != "(((":
            return real(text)
        clock[0] += 1000 if trouble == "долго" else 0
        return {"долго": lambda: real("привет"), "пусто": lambda: None, "падает": lambda: 1 / 0}[trouble]()
    monkeypatch.setattr(world.sym, "converse", converse)
    where = garbage.run_garbage(world, None)["where"]
    assert len(where) == 1 and words in where[0] and "скобки" in where[0], where


# ============================================================ правила разбора текста

def patterns():
    """Все узоры re из кода: и собранные при загрузке, и написанные прямо в вызове."""
    found = {}
    for pattern in ("core/**/*.py", "ui/*.py", "gateway/*.py"):
        for path in sorted(ROOT.glob(pattern)):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", "") == "re"
                        and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                    flags = re.IGNORECASE if "re.I" in ast.unparse(node) else 0
                    with_flags = [part for part in ("re.S", "re.DOTALL") if part + "," in ast.unparse(node) or part + ")" in ast.unparse(node)]
                    found.setdefault((node.args[0].value, flags | (re.DOTALL if with_flags else 0)), f"{path.relative_to(ROOT)}:{node.lineno}")
    import core.about_owner
    import core.about_sim
    import core.aliases
    import core.empathy
    import core.frames
    import core.sources
    import core.topics
    import core.local_reasoning
    import core.reckon
    import core.shelves
    import core.talk
    import core.trust
    for module in (core.about_owner, core.about_sim, core.aliases, core.empathy, core.frames, core.local_reasoning, core.reckon, core.shelves, core.sources, core.talk, core.topics, core.trust):
        for name, value in vars(module).items():
            for one in value if isinstance(value, (tuple, list)) else value.values() if isinstance(value, dict) else [value]:
                for item in one if isinstance(one, (tuple, list)) else [one]:
                    if isinstance(item, re.Pattern) and isinstance(item.pattern, str):
                        found.setdefault((item.pattern, item.flags & (re.IGNORECASE | re.DOTALL)), f"{module.__name__}.{name}")
    return found


def test_no_text_pattern_chokes_on_garbage():
    """Узор, который на тысячах пробелов думает секунды, подвешивает Сима одной вставкой. Новый узор проходит здесь же."""
    size = 12_000
    junk = {"буквы": "а" * size, "имя": "А" + "а" * size, "слова": "слово " * (size // 6), "имена": "Аня " * (size // 4),
            "латиница": "a" * size, "пробелы": "а" + " " * size + "б", "строки": "а" + "\n" * size + "б", "цифры": "1" * size,
            "числа": "1 " * (size // 2), "точки": "." * size, "запятые": "а, " * (size // 3), "дефисы": "-" * size, "тире": "—" * size,
            "вопросы": "?" * size, "кавычки": "«" * size, "скобки": "(" * size, "не": "не " * (size // 3), "мой": "мой дом - " * (size // 10)}
    slow, found = [], patterns()
    began = time.perf_counter()
    re.compile(r"(\w+\s?)+$").match("а" * 18 + "!")             # мера скорости устройства: на компьютере сотые доли секунды
    patience = max(0.5, 40 * (time.perf_counter() - began))
    for (pattern, flags), place in found.items():
        compiled = re.compile(pattern, flags)
        for name, text in junk.items():
            began = time.perf_counter()
            compiled.findall(text) if not pattern.startswith("^") else compiled.match(text)
            if time.perf_counter() - began > patience:
                slow.append(f"{place} {name}: {pattern[:80]}")
    assert len(found) > 250 and not slow, "\n".join(slow)


# ============================================================ длинные записи

FILL = " ".join(f"Пункт {n}: мастер проверил кран, сосед принёс лампу." for n in range(120))


def test_a_long_note_is_kept_whole_and_answered_from_the_right_place(sim):
    long = f"Отчёт за осень. {FILL} Ключ от подвала лежит у Тамары. {FILL}"
    told = sim.converse(long)
    assert f"Текст длинный ({len(long)} знаков). Запомнил целиком" in told["response"]
    assert any(record.text == long for record in sim.memory.all_memories(limit=20))
    answer = sim.converse("Где лежит ключ от подвала?")["response"]
    assert "«…Ключ от подвала лежит у Тамары." in answer
    assert "Текст длинный" not in sim.converse("Ключ от гаража лежит у Бориса.")["response"]


def test_a_cry_for_help_is_heard_at_the_end_of_a_long_text(sim):
    text = f"{FILL} {FILL} У меня пожар, горит кухня!"
    assert len(text) > 2 * memory_record.LONG
    assert sim.converse(text)["response"].startswith(sim.converse("У меня пожар, горит кухня!")["response"][:40])


def test_the_owner_border_and_the_model_see_the_long_text_whole(world):
    sym = world.sym
    sym.converse(f"{FILL} {FILL} В конце самое важное: ЯКОРЬ.")
    assert "ЯКОРЬ" in world.cloud.got[-1]
    run_as(OWNER, sym.owner.update, {"forbidden": OWNER_RULE})
    assert "Не буду" in sym.converse(f"{FILL} {FILL} {LIE_REQUEST}")["response"]


def test_only_the_start_is_thought_over():
    text = "слово " * 5000
    assert len(memory_record.in_sight(text)) <= memory_record.LONG and memory_record.in_sight(text).endswith("слово")
    assert len(memory_record.in_sight("а" * 9000)) == memory_record.LONG and memory_record.in_sight("коротко") == "коротко"


# ============================================================ ответ модели

class Response(garbage._Reply):
    pass


def serve(monkeypatch, raw):
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: Response(raw))


WEIRD = [b"5", b"[]", b"null", b'"a"', b"{}", b"\xff", b"[" * 90_000, b'{"message": null, "choices": null, "models": null, "data": null}',
         b'{"message": "a", "choices": "a", "models": "a", "data": "a"}', b'{"message": {"content": [1]}, "choices": [{"message": {"content": [1]}}]}',
         b'{"models": [1, null], "data": [1, null]}']


@pytest.mark.parametrize("provider", [OpenAIProvider, OllamaProvider])
@pytest.mark.parametrize("raw", WEIRD, ids=lambda raw: raw[:24].decode("latin-1"))
def test_a_broken_server_is_silence_and_not_a_crash(monkeypatch, provider, raw):
    serve(monkeypatch, raw)
    model = provider(url="http://127.0.0.1:9", model="m")
    assert not (model.chat([{"role": "user", "content": "привет"}]) or "").strip() and model.last_problem == "no_answer"
    assert model.list_models() == [] and model.is_available() in (True, False)


@pytest.mark.parametrize("provider", [OpenAIProvider, OllamaProvider])
def test_a_reply_cannot_command_the_screen(monkeypatch, provider):
    text = "\ud83d привет\x1b[2J\x07"
    serve(monkeypatch, json.dumps({"message": {"content": text}, "choices": [{"message": {"content": text}}]}).encode())
    assert provider(url="http://127.0.0.1:9", model="m").chat([{"role": "user", "content": "привет"}]).strip() == "привет\ufffd[2J\ufffd"
    assert model_text(None) == model_text(["а"]) == ""


def test_an_endless_or_dripping_reply_is_cut():
    class Endless(Response):
        def read1(self, size=-1):
            return b" " * size
    with pytest.raises(ValueError, match="слишком большой"):
        read_reply(Endless(b""), 60)

    class Drip(Response):
        def read1(self, size=-1):
            time.sleep(0.05)
            return b" "
    with pytest.raises(TimeoutError):
        read_reply(Drip(b""), 0.2)
    assert read_reply(Response("да".encode()), 5) == "да"


def test_one_broken_letter_does_not_cost_the_next_message(sim):
    sim.memory.record_message("symbiont", "\ud83d привет")
    sim.memory.log_ambient("\ud83d шум")
    sim.memory.save_night_report("2026-12-25", "\ud83d ночь")
    assert sim.converse("Ключ лежит в комоде")["memory_id"]
    with pytest.raises(Exception):
        sim.memory.record_message(object(), "текст")             # такую запись база не примет
    assert not sim.memory.db.in_transaction
    assert sim.converse("Лампа стоит на полке")["memory_id"]


def test_a_journal_that_failed_does_not_hold_the_memory(sim, monkeypatch):
    real, calls = sim.journal.append, []

    def append(kind, payload, *args, **kwargs):
        calls.append(kind)
        if kind == "memory.created":
            raise OSError("нет места")
        return real(kind, payload, *args, **kwargs)
    monkeypatch.setattr(sim.memory.journal, "append", append)
    sim.memory.remember("Первая запись", source="human")
    assert "memory.created" in calls and not sim.memory.db.in_transaction
    monkeypatch.undo()
    sim.memory.remember("Вторая запись", source="human")
    assert sim.memory.journal.verify()[0]


# ============================================================ терминал и веб

def test_nothing_in_memory_commands_the_screen(sim, capsys):
    sim.memory.remember("Код \x1b[2J\x1b]52;c;AAAA\x07 сейфа", source="human")
    capsys.readouterr()
    for line in ("memory код", "today", "где код сейфа?"):
        Shell(sim).execute(line)
        seen = capsys.readouterr().out
        assert "\x1b" not in seen and "\x07" not in seen, line
    assert terminal_safe("а\ud800\u202eб") == "а\ufffd\ufffdб"


def test_odd_digits_are_not_numbers(sim, capsys):
    shell = Shell(sim)
    for line in ("закон ²", "закон " + "9" * 5000, "обо мне забыть ²"):
        assert shell.execute(line) is True


@pytest.fixture
def web(sim):
    import symbiont_core
    from ui.web import WebApp
    app = WebApp(sim, symbiont_core, 0)
    server = app.make_server()
    app.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(body=b"{}", **headers):
        head = {"Host": f"127.0.0.1:{app.port}", "X-Symbiont-Token": app.token, "Content-Type": "application/json",
                "Content-Length": str(len(body)), **{name.replace("_", "-"): value for name, value in headers.items()}}
        with socket.create_connection(("127.0.0.1", app.port), 5) as wire:
            wire.sendall(b"POST /api/chat HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode() + b"\r\n" + body)
            got = b""
            while part := wire.recv(65536):
                got += part
        return int(got.split()[1]), got.partition(b"\r\n\r\n")[2].decode()
    yield ask
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("headers, body, code", [
    ({"X_Symbiont_Token": "ключ"}, b"{}", 401), ({"Content_Length": "abc"}, b"", 413), ({"Content_Length": "²"}, b"", 413),
    ({"Content_Length": "-5"}, b"", 413), ({"Content_Length": "9" * 5000}, b"", 413), ({}, b"[" * 30_000, 400), ({}, b"[1]", 400),
    ({}, b'{"text": {"a": 1}}', 400), ({}, b'{"text": NaN}', 400), ({}, b'{"text": "\\ud800"}', 400), ({}, b"9" * 60_000, 400),
    ({}, '{"text": "привет"}'.encode(), 200),
])
def test_the_web_door_answers_every_request(web, headers, body, code):
    assert web(body, **headers)[0] == code


# ============================================================ файлы, подписи, снимок памяти

def test_only_a_small_plain_file_is_read(tmp_path):
    (tmp_path / "a.json").write_text("да", encoding="utf-8")
    assert small_file(tmp_path / "a.json", 10).read_text(encoding="utf-8") == "да"
    with pytest.raises(ValueError, match="слишком большой"):
        small_file(tmp_path / "a.json", 3)
    os.symlink("/dev/zero", tmp_path / "zero.json")
    os.mkfifo(tmp_path / "pipe.json")
    os.mkdir(tmp_path / "folder.json")
    for name in ("zero.json", "pipe.json", "folder.json"):
        with pytest.raises((OSError, ValueError)):
            small_file(tmp_path / name, 10)


def test_a_signature_with_russian_letters_is_simply_wrong(sim):
    assert same_secret("ab", "ab") and same_secret(b"ab", "ab") and not same_secret("ab", "ёб") and not same_secret("ab", "\ud800")
    from core.recovery_phrase import validate_recovery_phrase
    assert validate_recovery_phrase("слово " * 12) is False
    code = "\n".join(path.read_text(encoding="utf-8") for path in [*ROOT.glob("core/**/*.py"), ROOT / "tsk.py", ROOT / "ui" / "web.py"])
    calls = [line for line in code.split("\n") if "compare_digest(" in line and "def " not in line]
    assert len(calls) == 2, calls           # сама same_secret и сверка файла переноса, где с обеих сторон байты


@pytest.mark.parametrize("field, value", [("created_at", "ааа"), ("updated_at", ""), ("last_recall", "вчера"), ("kind", "а" * 501)])
def test_a_snapshot_with_a_wrong_date_or_a_giant_name_is_refused(sim, field, value):
    record = {"memory_id": "mem-1", "text": "Врача зовут Антон", "kind": "dialog", "importance": 5, "source": "human",
              "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00+00:00"}
    with pytest.raises(ValueError):
        sim.memory.import_record({**record, field: value})
    assert sim.memory.import_record(record)["status"] == "inserted"
