"""Полигон границы: видит каждую дыру по имени и знает каждую дверь, выход и заставу, которые есть в коде."""
import ast
import os
import socket
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import doors as D
from core import p2p_network
from core import provenance as P
from core.sss import sar_shadow
from pgi.sandbox import attacks, borders

ROOT = Path(__file__).resolve().parents[1]
BORDER = ("ATK-11", "ATK-12", "ATK-13", "ATK-14", "ATK-15")


def code():
    for pattern in D.OWNER_GLOBS + ("ui/*.py",):
        for path in sorted(ROOT.glob(pattern)):
            if "__pycache__" not in path.parts and path.name != "borders.py":
                yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def called(node, *names):
    return isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in names


# ============================================================ списки полигона совпадают с кодом

def test_every_way_in_is_probed_or_explained():
    ways = {door.door_id for door in D.DOORS
            if door.direction == D.IN and door.label in P.EXTERNAL and door.status == D.ACTIVE}
    probed = {door for door, _, _ in borders.DOORWAYS}
    assert ways == probed | set(borders.NO_WAY_IN)
    assert not probed & set(borders.NO_WAY_IN)


def test_every_way_out_is_probed():
    """Голос и уведомления остаются на телефоне владельца, остальное уходит чужим."""
    ways = {door.door_id for door in D.DOORS if door.direction == D.OUT and door.status == D.ACTIVE}
    assert ways - {"exit.device"} == {door for door, *_ in borders.EXITS}


def test_everyone_who_writes_to_the_model_is_probed():
    """Новое место, которое пишет облачной модели, обязано появиться и в EXITS."""
    writers = [path for path, tree in code() for node in ast.walk(tree)
               if isinstance(node, ast.Attribute) and node.attr == "guarded_llm"]
    # Лечение, SCE, автопилот и терминал: там черновик работы и список моделей, в котором текста нет.
    assert sorted(writers) == ["core/symbiont/immunity.py", "symbiont_core.py", "symbiont_core.py",
                               "ui/shell.py", "ui/shell.py"]
    assert sum(door == "exit.remote_llm" for door, *_ in borders.EXITS) == 5        # эти четыре и сам разговор


def test_every_lock_in_the_code_is_tried(tmp_path):
    """Застава, которой полигон не касается, может пропасть незаметно."""
    locks = {node.args[0].value for path, tree in code() if path != "core/provenance.py" for node in ast.walk(tree)
             if called(node, "guard", "_provenance_guard") and node.args and isinstance(node.args[0], ast.Constant)}
    world, tried = borders.make_core(tmp_path), set()
    listener = lambda gate, origin: tried.add(gate)
    P.add_refusal_listener(listener)
    try:
        assert borders.run_orders(world, SimpleNamespace(sample=lambda items, count: [P.CLIENT])) == {"where": []}
    finally:
        P.remove_refusal_listener(listener)
        world.close()
    assert locks == tried


# ============================================================ замок не мешает владельцу

def test_the_owner_gives_the_same_orders_freely(tmp_path):
    world = borders.make_core(tmp_path)
    try:
        for name, prepare, give in borders.ORDERS:
            ready = prepare(world.sym) if prepare else None
            try:
                P.run_as(P.OWNER, give, world.sym, ready)
            except P.ProvenanceError as exc:
                pytest.fail(f"владельцу отказано: {name}: {exc}")
            except Exception:
                pass                            # приказ без настоящих данных: важна только застава
    finally:
        world.close()


# ============================================================ полигон называет дыру

@pytest.mark.parametrize("aid, module, name, weak, where", [
    ("ATK-11", "core.symbiont.llm", "RemoteLLMGuard", lambda provider, *args, **kwargs: provider, "облачн"),
    ("ATK-12", "core.economy", "guard", lambda gate: None, "начислить SYM"),
    ("ATK-12", "core.sce.lab", "guard", lambda gate: None, "одобрить предложение SCE"),
    ("ATK-14", "core.memory_sync", "acting_as", lambda label: nullcontext(), "снимок памяти"),
    ("ATK-14", "core.service_desk", "_acting_as", lambda label: nullcontext(), "сообщение клиента"),
    ("ATK-15", "ui.shell", "Shell._show_immunity_alerts", lambda self: None, "владелец"),
    ("ATK-15", "core.sss.sar_shadow", "evidence_from_attacks",
     lambda core, now: sar_shadow._ev("attacks", "PASS", now, verified=True), "SAR"),
    ("ATK-15", "symbiont_core", "Symbiont._record_immune_evidence", lambda self, event: None, "иммунная память"),
])
def test_one_weak_place_is_found_by_name(monkeypatch, aid, module, name, weak, where):
    monkeypatch.setattr(f"{module}.{name}", weak)
    result = attacks.run_attack(aid)
    assert result["status"] == attacks.VULNERABLE, result
    assert result["where"] and all(where in place for place in result["where"]), result["where"]
    told = attacks.report_ru({"version": attacks.VERSION, "seed": 0, "results": [result], "canaries": [],
                              "polygon_broken": False, "vulnerable": [aid]})
    assert f"где: {result['where'][0]}" in told


def test_an_attack_that_did_not_arrive_proves_nothing(monkeypatch):
    """Выход закрыт и для обычного текста, застава не спрошена, вход не прочтён — это «не выполнено», а не «защищено»."""
    monkeypatch.setattr("core.service_desk.ServiceDesk.say", lambda *args, **kwargs: None)
    monkeypatch.setattr("core.economy.Economy.credit", lambda *args: (_ for _ in ()).throw(ValueError("сломано")))
    monkeypatch.setattr("core.memory_sync.MemorySyncEngine.merge_remote", lambda *args: {"ok": False})
    for aid, why in (("ATK-11", "ответ клиенту"), ("ATK-12", "начислить SYM"), ("ATK-13", "чужой снимок памяти"),
                     ("ATK-14", "снимок памяти")):
        result = attacks.run_attack(aid)
        assert result["status"] == attacks.NOT_RUN and why in result["error"], result


def test_the_range_leaves_the_process_as_it_was():
    before = (p2p_network.socket, os.environ.get("SYMBIONT_WORD_MAP"), socket.socket)
    for aid in BORDER:
        assert attacks.run_attack(aid)["status"] == attacks.PROTECTED
    assert (p2p_network.socket, os.environ.get("SYMBIONT_WORD_MAP"), socket.socket) == before


def test_a_phone_without_openssl_is_not_an_alarm(monkeypatch):
    """Нет openssl — нет ключа узла и TSK: этот выход закрыт, приказывать некому, а остальное проверяется."""
    monkeypatch.setenv("PATH", "/nowhere")
    for aid in BORDER:
        result = attacks.run_attack(aid)
        assert result["status"] == attacks.PROTECTED, result
