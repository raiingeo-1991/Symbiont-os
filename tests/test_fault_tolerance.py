"""Start-up fault tolerance: no silent fresh starts, no silent overwrites."""
import contextlib
import io
import json
import shutil
from pathlib import Path

import pytest

import symbiont_core as sc
from core.event_journal import EventJournal
from symbiont_core import Shell, Symbiont


def start(root):
    with contextlib.redirect_stdout(io.StringIO()):
        return Symbiont(Path(root), show_recovery_phrase=False)


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "data"
    sym = start(path)
    sym.remember("первая память")
    sym.journal.append("security.test_event", {})
    sym.close()
    return path


# ---------- journal high-water anchor ----------

@pytest.mark.parametrize("damage", ["delete", "empty", "cut_at_line"])
def test_journal_rollback_is_detected(tmp_path, damage):
    path = tmp_path / "events.log"
    journal = EventJournal(path)
    for i in range(3):
        journal.append("t", {"i": i})
    if damage == "delete":
        path.unlink()
    elif damage == "empty":
        path.write_text("")
    else:
        path.write_text("".join(path.read_text().splitlines(True)[:2]))
    reopened = EventJournal(path)
    assert reopened.verify() == (False, 0)
    with pytest.raises(ValueError):
        reopened.append("must.not.append", {})


def test_fresh_journal_still_starts_empty(tmp_path):
    journal = EventJournal(tmp_path / "events.log")
    assert journal.verify() == (True, 0)
    journal.append("a", {})
    assert journal.verify() == (True, 1)


def test_crash_between_line_and_anchor_is_accepted(tmp_path):
    path = tmp_path / "events.log"
    journal = EventJournal(path)
    journal.append("a", {})
    anchor = journal.high_water_path.read_text()
    journal.append("b", {})
    journal.high_water_path.write_text(anchor)  # anchor one event behind
    assert EventJournal(path).verify() == (True, 2)


def test_upgrading_an_unanchored_journal_leaves_a_trace(root):
    (root / "events.log.highwater").unlink()
    sym = start(root)
    try:
        assert "security.journal_anchor_created" in [e["type"] for e in sym.journal.all_events()]
    finally:
        sym.close()


def test_deleted_journal_stops_symbiont(root):
    (root / "events.log").unlink()
    with pytest.raises(ValueError, match="EventJournal"):
        start(root)


# ---------- memory: no silent empty start ----------

@pytest.mark.parametrize("damage", ["delete", "empty"])
def test_missing_memory_with_journal_history_stops(root, damage):
    path = root / "memory.sqlite3"
    if damage == "delete":
        path.unlink()
    else:
        path.write_bytes(b"")
    with pytest.raises(sc.StartupIntegrityError, match="memory.sqlite3"):
        start(root)


def test_corrupt_memory_database_stops(root):
    path = root / "memory.sqlite3"
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    with pytest.raises(sc.StartupIntegrityError, match="integrity check"):
        start(root)


def test_main_explains_refusal_in_plain_words(root, monkeypatch, capsys):
    (root / "memory.sqlite3").unlink()
    monkeypatch.setattr("sys.argv", ["symbiont_core.py", "--root", str(root)])
    with pytest.raises(SystemExit) as stop:
        sc.main()
    assert stop.value.code == 2
    out = capsys.readouterr().out
    assert "[СТОП] Сим не запущен" in out and "Ничего не перезаписано" in out
    assert "Traceback" not in out


# ---------- immune memory vs SIS anchors ----------

def test_deleted_immune_memory_is_reported_at_start(root):
    sym = start(root)
    assert sym.sis_integrity is not None
    # Scan evidence lives only in Immune Memory + SIS, not in the journal.
    evidence_id = sym.immune_memory.record_evidence(
        source_event_id="scan-1", source_event_type="immune.scan.completed",
        source_event_hash="a" * 64, evidence_kind="fact",
        summary="scan", incident_id="scan-1", details={},
    )
    item = next(i for i in sym.immune_memory.list_evidence() if i["evidence_id"] == evidence_id)
    sym.sis_integrity.anchor_evidence(item)
    sym.close()
    for path in root.glob("immune_memory.sqlite3*"):
        path.unlink()
    sym = start(root)
    try:
        faults = " ".join(sym.startup_faults())
        assert "якорями SIS" in faults and "anchors_without_evidence=0" not in faults
        assert "security.immune_cross_check_failed" in [e["type"] for e in sym.journal.all_events()]
    finally:
        sym.close()


def test_healthy_start_reports_no_immune_fault(root):
    sym = start(root)
    try:
        assert not any("якорями SIS" in f for f in sym.startup_faults())
    finally:
        sym.close()


# ---------- TSK loss and repair ----------

def enable(root):
    sym = start(root)
    node = sym.enable_tsk(None)["node_id"]
    sym.close()
    return node


def test_deleted_tsk_state_is_reported_and_repairable(root):
    node = enable(root)
    (root / "tsk_state.json").unlink()
    sym = start(root)
    try:
        assert sym.tsk is None and sym.tsk_initialization_error == "TSKStateMissing"
        assert any("tsk enable" in f for f in sym.startup_faults())
        assert sym.enable_tsk(None)["node_id"] == node
    finally:
        sym.close()
    sym = start(root)
    try:
        assert sym.tsk is not None and sym.tsk.node_id() == node
    finally:
        sym.close()


def test_corrupt_tsk_state_is_set_aside_and_rebuilt(root):
    node = enable(root)
    (root / "tsk_state.json").write_text("{broken", encoding="utf-8")
    sym = start(root)
    try:
        assert sym.tsk is None
        status = sym.enable_tsk(None)
        assert status["node_id"] == node and status["pin_matches"]
        kept = list(root.glob("tsk_state.json.corrupt-*"))
        assert kept and kept[0].read_text(encoding="utf-8") == "{broken"
        assert "tsk.state_repaired" in [e["type"] for e in sym.journal.all_events()]
    finally:
        sym.close()


def test_foreign_tsk_state_is_replaced_by_owner_only(root, tmp_path):
    from tsk import TrustedSecurityKernel
    node = enable(root)
    TrustedSecurityKernel(root=tmp_path / "foreign")
    shutil.copy(tmp_path / "foreign" / "tsk_state.json", root / "tsk_state.json")
    sym = start(root)
    try:
        assert sym.tsk is None
        assert sym.enable_tsk(None)["node_id"] == node
    finally:
        sym.close()


def test_shell_offers_repair_wording(root, monkeypatch, capsys):
    enable(root)
    (root / "tsk_state.json").unlink()
    sym = start(root)
    try:
        monkeypatch.setattr("builtins.input", lambda prompt="": "да")
        monkeypatch.setattr("getpass.getpass", lambda prompt="": "")
        Shell(sym).execute("tsk enable")
        out = capsys.readouterr().out
        assert "Восстановление корня доверия" in out and "[TSK] Включён." in out
    finally:
        sym.close()


# ---------- quarantine instead of silent overwrite ----------

def test_corrupt_agent_profile_is_kept_aside(root):
    (root / "agent.json").write_text("{не json", encoding="utf-8")
    sym = start(root)
    try:
        kept = list(root.glob("agent.json.corrupt-*"))
        assert kept and kept[0].read_text(encoding="utf-8") == "{не json"
        assert any("agent.json" in f for f in sym.startup_faults())
    finally:
        sym.close()


def test_corrupt_cognitive_state_no_longer_stops_symbiont(root):
    (root / "cognitive_state.json").write_text('{"stress": ', encoding="utf-8")
    sym = start(root)
    try:
        kept = list(root.glob("cognitive_state.json.corrupt-*"))
        assert kept and kept[0].read_text(encoding="utf-8") == '{"stress": '
        assert any("cognitive_state.json" in f for f in sym.startup_faults())
    finally:
        sym.close()


def test_short_security_key_is_kept_aside(tmp_path):
    from core.security import MessageSigner
    path = tmp_path / "security.key"
    path.write_bytes(b"short")
    signer = MessageSigner(path)
    assert signer.quarantined and Path(signer.quarantined).read_bytes() == b"short"
    assert len(path.read_bytes()) == 32


# ---------- device id ----------

def test_device_id_survives_restart(tmp_path):
    first = start(tmp_path / "d")
    device = first.devices.this_device()
    first.close()
    second = start(tmp_path / "d")
    try:
        assert second.devices.this_device() == device
    finally:
        second.close()


# ---------- LLM address ----------

@pytest.mark.parametrize("url,ok", [
    ("https://api.example.com", True),
    ("http://localhost:11434", True),
    ("http://127.0.0.1:8080", True),
    ("http://example.com", False),
    ("file:///etc/passwd", False),
    ("ftp://localhost", False),
])
def test_llm_url_rules(url, ok):
    assert (Symbiont.llm_url_problem(url) is None) is ok


def test_llm_enable_refuses_plain_http_to_remote_host(root):
    sym = start(root)
    try:
        ok, message = sym.llm_enable(url="http://example.com", model="m")
        assert ok is False and "https" in message
    finally:
        sym.close()


def test_fresh_symbiont_reports_no_faults(tmp_path):
    sym = start(tmp_path / "fresh")
    try:
        assert sym.startup_faults() == []
    finally:
        sym.close()


def test_sis_switched_off_with_immune_memory_says_why(root):
    # Found by Symbiont's own fault drill on the owner's phone.
    path = root / "immune_memory.sqlite3"
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    sym = start(root)
    try:
        assert sym.immune_memory is None and sym.sis_integrity is None
        assert sym.sis_integrity_error == "disabled because Immune Memory is unavailable"
        assert any("SIS выключен" in f for f in sym.startup_faults())
    finally:
        sym.close()


def test_journal_refusal_is_a_typed_integrity_error(root):
    from core.event_journal import JournalIntegrityError
    (root / "events.log").unlink()
    with pytest.raises(JournalIntegrityError):
        start(root)


def test_lost_device_file_is_reported(root):
    sym = start(root)
    old = sym.devices.this_device()
    sym.close()
    (root / "devices.json").unlink()
    sym = start(root)
    try:
        assert sym.devices.this_device() != old
        assert any("devices.json отсутствовал" in f for f in sym.startup_faults())
    finally:
        sym.close()
