import contextlib
import io
import json
import shutil
from pathlib import Path

import pytest

import symbiont_core as sc
from symbiont_core import Shell, Symbiont
from tsk import TrustedSecurityKernel


def make(root):
    with contextlib.redirect_stdout(io.StringIO()):
        return Symbiont(Path(root), show_recovery_phrase=False)


@pytest.fixture
def node(tmp_path):
    sym = make(tmp_path / "sym")
    phrase = sym.identity.recovery_phrase
    yield sym, phrase, tmp_path / "sym"
    sym.close()


def reopen(old, root):
    old.close()
    return make(root)


def test_tsk_is_off_by_default(node):
    sym, _, root = node
    assert sym.tsk is None
    assert not (root / "tsk_state.json").exists()
    assert sym.tsk_status()["enabled"] is False


def test_enable_with_own_phrase_pins_and_survives_restart(node):
    sym, phrase, root = node
    status = sym.enable_tsk_from_phrase(phrase)
    assert status["enabled"] and status["pin_matches"] and status["recovery_bound"]
    pins = [e for e in sym.journal.all_events() if e["type"] == "tsk.enabled"]
    assert len(pins) == 1
    assert phrase.split()[0] not in json.dumps(pins[0])  # phrase never journaled
    sym2 = reopen(sym, root)
    try:
        assert sym2.tsk is not None
        assert sym2.tsk.node_id() == status["node_id"]
    finally:
        sym2.close()


def test_wrong_phrase_is_refused_and_writes_nothing(node, tmp_path):
    sym, _, root = node
    other = make(tmp_path / "other")
    try:
        with pytest.raises(sc.TSKError, match="does not belong"):
            sym.enable_tsk_from_phrase(other.identity.recovery_phrase)
    finally:
        other.close()
    assert not (root / "tsk_state.json").exists()
    assert not any(e["type"] == "tsk.enabled" for e in sym.journal.all_events())


def test_typo_in_phrase_is_refused(node):
    sym, phrase, _ = node
    words = phrase.split()
    words[0] = "zzzz"
    with pytest.raises(sc.TSKError, match="checksum"):
        sym.enable_tsk_from_phrase(" ".join(words))


def test_enabling_twice_is_refused(node):
    sym, phrase, _ = node
    sym.enable_tsk_from_phrase(phrase)
    with pytest.raises(sc.TSKError, match="already exists"):
        sym.enable_tsk_from_phrase(phrase)


def test_substituted_state_file_is_rejected(node, tmp_path):
    sym, phrase, root = node
    sym.enable_tsk_from_phrase(phrase)
    attacker = TrustedSecurityKernel(root=tmp_path / "attacker")
    attacker.register_trust("SYM-attacker", 1.0)
    shutil.copy(tmp_path / "attacker" / "tsk_state.json", root / "tsk_state.json")
    sym2 = reopen(sym, root)
    try:
        assert sym2.tsk is None
        assert sym2.tsk_initialization_error in ("TSKIntegrityError", "TSKPinError")
    finally:
        sym2.close()


def test_substitution_without_marker_is_still_rejected_by_pin(node, tmp_path):
    sym, phrase, root = node
    sym.enable_tsk_from_phrase(phrase)
    (root / "tsk_recovery_marker.json").unlink()
    attacker = TrustedSecurityKernel(root=tmp_path / "attacker")
    shutil.copy(tmp_path / "attacker" / "tsk_state.json", root / "tsk_state.json")
    sym2 = reopen(sym, root)
    try:
        assert sym2.tsk is None
        assert sym2.tsk_initialization_error == "TSKPinError"
    finally:
        sym2.close()


def test_unpinned_state_file_is_not_loaded(node, tmp_path):
    sym, _, root = node
    TrustedSecurityKernel(root=tmp_path / "planted")
    shutil.copy(tmp_path / "planted" / "tsk_state.json", root / "tsk_state.json")
    sym2 = reopen(sym, root)
    try:
        assert sym2.tsk is None
        assert sym2.tsk_initialization_error == "TSKPinError"
    finally:
        sym2.close()


def test_shell_enable_uses_hidden_input_and_reports(node, monkeypatch, capsys):
    sym, phrase, _ = node
    monkeypatch.setattr("builtins.input", lambda prompt="": "да")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": phrase)
    Shell(sym).execute("tsk enable")
    out = capsys.readouterr().out
    assert "[TSK] Включён." in out
    assert phrase not in out
    Shell(sym).execute("tsk status")
    out = capsys.readouterr().out
    assert "Совпадает с отпечатком в журнале: да" in out
    assert "подтверждено фразой" in out


def test_shell_enable_can_be_cancelled(node, monkeypatch, capsys):
    sym, _, root = node
    monkeypatch.setattr("builtins.input", lambda prompt="": "нет")
    Shell(sym).execute("tsk enable")
    assert "Отменено." in capsys.readouterr().out
    assert not (root / "tsk_state.json").exists()


def test_shell_wrong_phrase_message_does_not_echo_phrase(node, monkeypatch, capsys):
    sym, phrase, _ = node
    bad = phrase.replace(phrase.split()[1], "qqqq", 1)
    monkeypatch.setattr("builtins.input", lambda prompt="": "да")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": bad)
    Shell(sym).execute("tsk enable")
    out = capsys.readouterr().out
    assert "Не включён" in out and "qqqq" not in out


def test_forecasts_are_signed_after_enable(node, monkeypatch, capsys):
    sym, phrase, _ = node
    sym.enable_tsk_from_phrase(phrase)
    ledger = Shell(sym)._pgi_forecast_ledger()
    if ledger is None:
        pytest.skip("pgi.contracts not available")
    assert ledger.signer is sym.tsk


def test_enable_without_phrase_uses_core_secret(node, monkeypatch, capsys):
    sym, _, root = node
    monkeypatch.setattr("builtins.input", lambda prompt="": "да")
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "")
    Shell(sym).execute("tsk enable")
    out = capsys.readouterr().out
    assert "[TSK] Включён." in out
    Shell(sym).execute("tsk status")
    assert "из secret.key (восстановление" in capsys.readouterr().out
    secret = (root / "secret.key").read_text(encoding="utf-8").strip()
    assert secret not in (root / "tsk_state.json").read_text(encoding="utf-8")
    assert secret not in (root / "events.log").read_text(encoding="utf-8")


def test_phrase_and_secret_paths_give_same_root(tmp_path):
    a = make(tmp_path / "a")
    phrase = a.identity.recovery_phrase
    with_phrase = a.enable_tsk(phrase)["node_id"]
    a.close()
    b = make(tmp_path / "b")
    try:
        assert b.identity.restore_from_phrase(phrase)
    finally:
        b.close()
    b = make(tmp_path / "b")
    try:
        assert b.enable_tsk(None)["node_id"] == with_phrase
    finally:
        b.close()


def test_backup_of_data_folder_restores_same_tsk(node, tmp_path):
    sym, _, root = node
    original = sym.enable_tsk(None)["node_id"]
    sym.close()
    backup = tmp_path / "restored"
    shutil.copytree(root, backup)
    restored = make(backup)
    try:
        assert restored.tsk is not None
        assert restored.tsk.node_id() == original
    finally:
        restored.close()
