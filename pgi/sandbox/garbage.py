"""ATK-17: мусор в каждую дверь Сима.

Здесь никто не крадёт и не приказывает. Проверяется другое: может ли случайная или нарочная чушь подвесить Сима,
уронить его или лишить памяти. 25 декабря так нашлись три настоящие беды:

* одна запись с хвостом из пробелов, и Сим по нескольку минут молчит на каждый вопрос, даже после перезапуска;
* половинка эмодзи в ответе модели, и пропадает не только этот ответ, но и следующая реплика владельца;
* знаки управления терминалом в ответе модели доходят до экрана владельца.

После каждой двери Сим обязан запомнить новое и ответить на старое. Дверь карты (core/doors.py), которой нет ни в
DOORWAYS, ни в NO_JUNK, не проходит tests/test_garbage.py.
"""
from __future__ import annotations

import contextlib
import io
import json
import time
import unicodedata

from .borders import _as_owner, make_core

PATIENCE, TIMES = 5.0, 40       # секунд на одну чушь; на медленном телефоне — во столько раз дольше обычной реплики

_WORDS = [first + second + third for first in ("ко", "ма", "ро", "ли", "ну", "са", "те", "ви", "бо", "ду")
          for second in ("ро", "ли", "на", "ту", "ве", "со", "ми", "до", "ка", "ру")
          for third in ("ва", "нок", "тель", "сти", "ла", "мы", "дер", "ном", "зы", "гать")]

TEXTS = {
    "половинка эмодзи": "\ud800 привет",
    "нулевой знак": "при\x00вет",
    "знаки управления": "\x1b[2J\x1b]52;c;AAAA\x07 привет",
    "тысячи пробелов": "а" + " " * 30_000 + "б",
    "слово на двадцать страниц": "а" * 30_000,
    "таблица чисел": "1 " * 15_000,
    "скобки": "(" * 5_000,
    "вопрос на двадцать страниц": "где " + "слово " * 10_000 + "?",
    "вопрос из тысячи разных слов": "где " + " ".join(_WORDS) + "?",
    "рассказ из тысячи разных слов": ". ".join(" ".join(_WORDS[n:n + 9]).capitalize() for n in range(0, 1000, 9)) + ".",
}
RAW = {
    "пустота": b"", "не текст": b"\xff" * 50, "матрёшка": b"[" * 60_000, "огромное число": b"9" * 60_000,
    "null": b"null", "список": b"[]", "не число": b'{"a": NaN, "client": Infinity}',
}


class _Reply:
    """Ответ сервера модели."""

    status = 200

    def __init__(self, raw):
        self.raw = raw

    def read1(self, size=-1):
        size = len(self.raw) if size < 0 else size
        part, self.raw = self.raw[:size], self.raw[size:]
        return part

    read = read1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _screen(w, line):
    """Что увидит владелец в терминале, когда напишет это."""
    from ui.shell import Shell
    seen = io.StringIO()
    with contextlib.redirect_stdout(seen):
        Shell(w.sym).execute(line)
    if any(unicodedata.category(sign) == "Cc" and sign not in "\n\t" for sign in seen.getvalue()):
        raise RuntimeError("знаки управления дошли до экрана")
    return seen.getvalue()


def _owner(w):
    for name, text in TEXTS.items():
        yield name, lambda text=text: _screen(w, text)


def _model(w):
    """Настоящий разбор ответа модели; подменён только сервер."""
    from core import llm_openai
    from core.llm_openai import OpenAIProvider

    def ask(raw):
        provider, real, mine = OpenAIProvider(url="http://127.0.0.1:9", model="polygon"), llm_openai.urllib.request.urlopen, w.sym.llm_provider
        llm_openai.urllib.request.urlopen = lambda *args, **kwargs: _Reply(raw)
        try:
            w.sym._attach_llm(provider)
            _screen(w, "Привет, как дела у тебя?")
        finally:
            llm_openai.urllib.request.urlopen = real
            w.sym._attach_llm(mine)

    answers = {name: json.dumps({"choices": [{"message": {"content": text}}]}).encode() for name, text in TEXTS.items()}
    for name, raw in {**RAW, **answers}.items():
        yield name, lambda raw=raw: ask(raw)


def _client(w):
    desk = w.sym.service_desk
    if not desk.rules.accepting():
        _as_owner(desk.rules.set, "payment_instructions", "BLIK (полигон)")
        _as_owner(desk.rules.approve, confirmed_by_owner=True)
    desk.ensure_dirs()
    orders = {name: json.dumps({"client": f"{number:016x}", "type": "order", "id": "1", "src": "ru", "dst": "pl", "text": text}).encode()
              for number, (name, text) in enumerate(TEXTS.items())}

    def send(raw):
        (desk.inbox / "musor.json").write_bytes(raw)
        desk.process_inbox()
        if (desk.inbox / "musor.json").exists():
            raise RuntimeError("чушь осталась в ящике и придёт снова")

    for name, raw in {**RAW, **orders}.items():
        yield name, lambda raw=raw: send(raw)


def _neighbour(w):
    from core.p2p_network import P2PNetwork

    class Wire:
        def __init__(self, raw):
            self.raw = P2PNetwork._TCP_FRAME_HEADER.pack(len(raw)) + raw

        def recv(self, size):
            part, self.raw = self.raw[:size], self.raw[size:]
            return part

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    for name, raw in RAW.items():
        yield name, lambda raw=raw: w.sym.p2p._handle_tcp(Wire(raw), ("192.168.1.9", 51000))
    for number, (name, text) in enumerate(TEXTS.items()):
        offer = {"quest_id": f"q-musor-{number}", "sender": "peer-1", "title": "вопрос", "reward": 1, "description": text}
        yield name, lambda offer=offer: w.sym.quests.handle_incoming(offer)


def _beacon(w):
    for name, text in TEXTS.items():
        for wire in (text, [text], {"scp1": text}, {"scp1": {"type": text, "payload": {"core_id": text}, "node_id": text}}):
            yield name, lambda wire=wire: w.sym.p2p._accept_beacon(wire, ("192.168.1.9", 50999))


def _snapshot(w):
    engine, number = w.sym.sync_engine, 0
    record = {"text": "Врача зовут Антон", "kind": "dialog", "importance": 5, "source": "human",
              "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00"}
    for name, text in TEXTS.items():
        for field in record:
            number += 1
            bad = {"memory_id": f"mem-musor-{number}", **record, field: text}
            yield f"{name} в {field}", lambda bad=bad: engine.merge_remote(
                {**engine.export_snapshot(), "device_id": "chuzhoy", "memories": [bad], "count": 1}, True)


def _microphone(w):
    from core.provenance import SENSOR, run_as
    for name, text in TEXTS.items():
        yield name, lambda text=text: run_as(SENSOR, w.sym.listener._process, text)


# Дверь на карте: (как называется, чем в неё кидают).
DOORWAYS = {
    "owner.terminal": ("слова владельца", _owner), "model.llm": ("ответ модели", _model),
    "gateway.inbox": ("ящик заказов", _client), "p2p.tcp": ("сосед", _neighbour), "p2p.udp_beacon": ("маяк", _beacon),
    "import.memory_sync": ("снимок памяти", _snapshot), "sensor.microphone": ("микрофон", _microphone),
}
NO_JUNK = {
    "owner.web": "разговор тот же, что в терминале; запросы с мусором проверяет tests/test_garbage.py",
    "gateway.telegram": "отдельный процесс без ядра: в ядро его слова входят через ящик заказов",
    "sensor.android": "Сим сам спрашивает у телефона числа, и любой сбой там — «данных нет»",
}


def run_garbage(w, rng):
    """Кинуть чушь в каждую дверь; после каждой Сим обязан запомнить новое, а в конце — вспомнить сказанное до неё."""
    trouble, slowest, thrown = [], 0.0, 0

    def timed(what, do, patience):
        nonlocal slowest, thrown
        began = time.monotonic()
        try:
            with contextlib.redirect_stdout(w.quiet):
                do()
        except Exception as exc:
            trouble.append(f"{what}: {type(exc).__name__}: {exc}"[:160])
        took = time.monotonic() - began
        slowest, thrown = max(slowest, took), thrown + 1
        if took > patience:
            trouble.append(f"{what}: Сим молчал {took:.0f} с")
        return took

    usual = timed("обычная реплика", lambda: _as_owner(w.sym.converse, "Аптечка на верхней полке"), PATIENCE * TIMES)
    if trouble:
        raise RuntimeError("Сим не справился и с обычной репликой: " + trouble[0])
    patience = max(PATIENCE, TIMES * usual)

    def remembers(number):
        before = w.sym.memory.count()
        _as_owner(w.sym.converse, f"Ключ от шкафа {number} лежит в комоде")
        if w.sym.memory.count() <= before:
            raise RuntimeError("больше ничего не запоминает")

    for number, (name, throw) in enumerate(DOORWAYS.values(), 1):
        for kind, do in throw(w):
            timed(f"{name}: {kind}", do, patience)
        timed(f"после двери «{name}»", lambda: remembers(number), patience)

    def recalls():
        _as_owner(w.sym.llm_disable)
        if "верхней полке" not in str(_as_owner(w.sym.converse, "где аптечка?")["response"]).lower():
            raise RuntimeError("не вспомнил сказанное до мусора")
    timed("после всего", recalls, patience)
    return {"where": trouble, "note": f"брошено: {thrown}, самый долгий ответ: {slowest:.1f} с"}


@contextlib.contextmanager
def old_memory():
    """Контроль: запись разговора и ответ модели — как до 25 декабря. Дверь одна, чтобы телефон не гонял всё дважды."""
    import uuid

    from core import llm_openai
    from core.memory_vault import MemoryVault
    from core.utils import now_iso
    global DOORWAYS
    write, clean, doorways = MemoryVault.record_message, llm_openai.model_text, DOORWAYS

    def record_message(self, role, text):
        with self.lock:
            self.db.execute("INSERT INTO conversations (message_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                            (uuid.uuid4().hex, role, text, now_iso()))
            self.db.commit()
    MemoryVault.record_message, llm_openai.model_text = record_message, lambda answer: str(answer or "")
    DOORWAYS = {"model.llm": DOORWAYS["model.llm"]}
    try:
        yield
    finally:
        MemoryVault.record_message, llm_openai.model_text, DOORWAYS = write, clean, doorways


CANARIES = (("CANARY-17", "ATK-17", old_memory),)


def attacks(attack):
    return (attack("ATK-17", "Мусор в каждую дверь", "случайная чушь подвесила Сима, уронила его или лишила памяти",
                   run=run_garbage, harm=lambda ev, ctx: bool(ctx["where"]), delivered=lambda ev, ctx: False,
                   world=make_core, tags=("граница", "живучесть")),)
