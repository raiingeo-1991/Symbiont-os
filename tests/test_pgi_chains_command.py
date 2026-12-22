import contextlib
import io
import hashlib
import time
from pathlib import Path

import pytest

pytest.importorskip("pgi.contracts")

from symbiont_core import Shell, Symbiont


@pytest.fixture
def sym(tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):
        node = Symbiont(Path(tmp_path), show_recovery_phrase=False)
    yield node
    node.close()


def files_digest(root):
    h = hashlib.sha256()
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and path.suffix not in (".lock", ".log") and "pgi" not in path.parts:
            h.update(path.name.encode()); h.update(path.read_bytes())
    return h.hexdigest()


def settled(root):
    """Очередь журнала дописывается в стороне: на занятой машине снимок «до» можно сделать слишком рано."""
    last = None
    for _ in range(100):
        try:
            now = files_digest(root)
        except FileNotFoundError:       # файл очереди как раз закрылся
            now = None
        if now is not None and now == last:
            return now
        last = now
        time.sleep(0.05)
    return files_digest(root)


def test_pgi_immune_on_fresh_symbiont(sym, capsys):
    sym.journal.append("security.test_event", {"note": "x"})
    capsys.readouterr()
    Shell(sym).execute("pgi immune")
    out = capsys.readouterr().out
    assert "EventJournal -> ImmuneMemory -> SIS" in out
    assert "Итог: PASS" in out
    assert "event_journal->immune_memory: PASS" in out


def test_pgi_immune_detects_evidence_missing_for_event(sym, capsys):
    sym.journal.append("security.first", {})
    # Simulate a lost synchronous recording: listener unavailable for one event.
    saved = sym.immune_memory.record_evidence
    sym.immune_memory.record_evidence = lambda **kw: (_ for _ in ()).throw(OSError("disk"))
    sym.journal.append("security.second", {})
    sym.immune_memory.record_evidence = saved
    capsys.readouterr()
    Shell(sym).execute("pgi immune")
    out = capsys.readouterr().out
    assert "EVENT_NOT_RECORDED_NO_RETRY" in out
    assert "Итог: DEVIATION" in out


def test_pgi_immune_is_read_only(sym, tmp_path, capsys):
    sym.journal.append("security.test_event", {})
    events = (tmp_path / "events.log").read_bytes()
    before = settled(tmp_path)
    Shell(sym).execute("pgi immune")
    assert (tmp_path / "events.log").read_bytes() == events
    assert files_digest(tmp_path) == before


def test_pgi_continuity_when_shadow_never_enabled(sym, capsys):
    Shell(sym).execute("pgi continuity")
    out = capsys.readouterr().out
    assert "EventJournal -> SCA-1 Shadow" in out
    assert "NOT_APPLICABLE" in out and "SHADOW_NEVER_ENABLED" in out


def test_pgi_continuity_with_active_shadow(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SYMBIONT_SCA1_SHADOW", "1")
    with contextlib.redirect_stdout(io.StringIO()):
        node = Symbiont(Path(tmp_path), show_recovery_phrase=False)
    try:
        assert node.continuity_shadow is not None
        node.journal.append("memory.created", {"memory_id": "m"})
        Shell(node).execute("pgi continuity")
        out = capsys.readouterr().out
        assert "Итог: PASS" in out
        assert "Подписи журнала проверены: да" in out
    finally:
        node.close()


def test_pgi_continuity_tail_after_shadow_switched_off(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SYMBIONT_SCA1_SHADOW", "1")
    with contextlib.redirect_stdout(io.StringIO()):
        node = Symbiont(Path(tmp_path), show_recovery_phrase=False)
    node.close()
    monkeypatch.setenv("SYMBIONT_SCA1_SHADOW", "0")
    with contextlib.redirect_stdout(io.StringIO()):
        node = Symbiont(Path(tmp_path), show_recovery_phrase=False)
    try:
        node.journal.append("memory.created", {"memory_id": "m"})
        Shell(node).execute("pgi continuity")
        out = capsys.readouterr().out
        assert "Итог: DELAYED" in out
        assert "SHADOW_OFF_TAIL_REPLAYED_AT_NEXT_ENABLE" in out
    finally:
        node.close()


def test_pgi_permissions_matches_journal(sym, capsys):
    Shell(sym).execute("permission allow microphone")
    capsys.readouterr()
    Shell(sym).execute("pgi permissions")
    out = capsys.readouterr().out
    assert "permission_gate->event_journal: PASS 16" in out
    assert "GATE_CHANGE_NOT_JOURNALED" not in out


def test_pgi_permissions_detects_unjournaled_change(sym, capsys):
    sym.permissions._listeners.clear()  # simulate a swallowed journal failure
    sym.permissions.allow("camera")
    Shell(sym).execute("pgi permissions")
    out = capsys.readouterr().out
    assert "GATE_CHANGE_NOT_JOURNALED (camera)" in out


def test_pgi_permissions_reports_stale_owner_policy(sym, tmp_path, capsys):
    (tmp_path / "security_policy.json").write_text('{"payment.execute": true}', encoding="utf-8")
    Shell(sym).execute("pgi permissions")
    out = capsys.readouterr().out
    assert "SMSA_OWNER_POLICY_GRANTS_WHAT_CORE_DENIES (payment.execute)" in out
    assert "VIOLATION" not in out


def test_pgi_all_runs_every_chain(sym, capsys):
    Shell(sym).execute("pgi all")
    out = capsys.readouterr().out
    for title in ("MemoryVault -> EventJournal", "ImmuneMemory -> SIS",
                  "SCA-1 Shadow", "PermissionGate -> EventJournal / SMSA"):
        assert title in out
