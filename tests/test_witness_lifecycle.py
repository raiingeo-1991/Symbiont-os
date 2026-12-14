"""Свидетель SCA-1: включение никогда не выключает Shadow; вперёд — принять можно, откат — нельзя."""
import contextlib
import io
import os
from types import SimpleNamespace

import pytest

import symbiont_core as sc
from core.sss.sis_witness import Anchor, PersistentWitness, WitnessError


def run(env, root):
    saved = dict(os.environ)
    for key in ("SYMBIONT_SCA1_SHADOW", "SYMBIONT_SCA1_WITNESS"):
        os.environ.pop(key, None)
    os.environ.update({"SYMBIONT_IMMUNITY_AUTONOMOUS": "0", **env})
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return sc.Symbiont(root=root, show_recovery_phrase=False)
    finally:
        os.environ.clear()
        os.environ.update(saved)


SHADOW = {"SYMBIONT_SCA1_SHADOW": "1"}
WITNESS = {"SYMBIONT_SCA1_WITNESS": "1"}


def witness_cmd(sym, arg, capsys, answer="да"):
    sc.Shell._cmd_witness(SimpleNamespace(sym=sym, _ask_owner=lambda q: answer), arg)
    return capsys.readouterr().out


def state(sym):
    return sym.continuity_shadow.status()["witness_state"]


def test_full_lifecycle(tmp_path, capsys):
    root = tmp_path / "rt"
    sym = run(SHADOW, root)
    for i in range(3):
        sym.remember(f"до свидетеля {i}", kind="general", importance=3)
    assert "работает с этой минуты" in witness_cmd(sym, "создать", capsys)
    assert state(sym) == "MATCH"                                     # сразу, на живом журнале
    sym.remember("со свидетелем", kind="general", importance=3)
    sym.close()

    sym = run(WITNESS, root)                                         # перезапуск со свидетелем
    assert state(sym) == "MATCH" and sym.continuity_witness_error is None
    sym.close()

    sym = run(SHADOW, root)                                          # период без свидетеля
    sym.remember("пока свидетель выключен", kind="general", importance=3)
    sym.close()

    sym = run(WITNESS, root)                                         # снова включили
    try:
        assert sym.continuity_shadow is not None                     # раньше: Shadow выключался
        assert "LOCAL_AHEAD_UNCONFIRMED" in sym.continuity_witness_error
        assert any("свидетель принять" in f for f in sym.startup_faults())
        assert "свидетель принять" in witness_cmd(sym, "", capsys)
        assert "работает с этой минуты" in witness_cmd(sym, "принять", capsys)
        assert state(sym) == "MATCH" and sym.continuity_witness_error is None
    finally:
        sym.close()
    sym = run(WITNESS, root)
    assert state(sym) == "MATCH"
    sym.close()


def test_owner_can_say_no(tmp_path, capsys):
    sym = run(SHADOW, tmp_path / "rt")
    try:
        assert "Не сделано" in witness_cmd(sym, "создать", capsys, answer="нет")
        assert not (tmp_path / "rt" / "sca1_witness.sqlite3").exists()
    finally:
        sym.close()


def test_rollback_is_never_accepted(tmp_path):
    path = tmp_path / "w.sqlite3"
    witness = PersistentWitness.initialize(path)
    witness.accept_ahead(Anchor(5, "a" * 64))
    with pytest.raises(WitnessError):
        witness.accept_ahead(Anchor(3, "b" * 64))                     # позади: откат
    with pytest.raises(WitnessError):
        witness.accept_ahead(Anchor(5, "c" * 64))                     # то же место, другой хэш
    assert witness.current == Anchor(5, "a" * 64)
    witness.close()


def test_rollback_at_start_is_an_alarm_not_acceptable(tmp_path, capsys):
    root = tmp_path / "rt"
    sym = run(SHADOW, root)
    witness_cmd(sym, "создать", capsys)
    sym.close()
    # Свидетель ушёл дальше журнала: так выглядит откат журнала непрерывности.
    witness = PersistentWitness(root / "sca1_witness.sqlite3")
    head = witness.current
    witness.accept_ahead(Anchor(head.sequence + 5, "d" * 64))
    witness.close()
    sym = run(WITNESS, root)
    try:
        assert sym.continuity_shadow is not None
        assert any("ТРЕВОГА" in f for f in sym.startup_faults())
        assert "Принять нельзя" in witness_cmd(sym, "принять", capsys)
        events = [e["type"] for e in sym.journal.all_events()] if hasattr(sym.journal, "all_events") else []
        assert "security.sca1.witness_mismatch" in events
    finally:
        sym.close()


def test_deleted_witness_is_an_alarm_not_an_invitation(tmp_path, capsys):
    root = tmp_path / "rt"
    sym = run(SHADOW, root)
    witness_cmd(sym, "создать", capsys)
    sym.close()
    (root / "sca1_witness.sqlite3").unlink()                     # кто-то удалил свидетеля
    sym = run(WITNESS, root)
    try:
        assert sym.continuity_shadow is not None
        assert any("ТРЕВОГА" in f and "удаление" in f for f in sym.startup_faults())
    finally:
        sym.close()
