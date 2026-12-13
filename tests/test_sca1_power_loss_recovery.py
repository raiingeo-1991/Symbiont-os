"""SCA-1: восстановление после внезапного выключения (только подписанный журнал)."""
import json
from pathlib import Path

import pytest

from core.continuity.ledger import ContinuityLedger, ContinuityVerificationError
from core.node_identity import NodeIdentity


@pytest.fixture()
def signer(tmp_path):
    return NodeIdentity(tmp_path / "node.json")


def ledger_path(tmp_path):
    return tmp_path / "continuity" / "ledger.jsonl"


def fill(tmp_path, signer, n=3):
    ledger = ContinuityLedger(ledger_path(tmp_path), signer=signer)
    for i in range(n):
        ledger.append("CORE_X", i + 1, {"i": i})
    return ledger


def crash_before_high_water(ledger):
    """Событие целиком на диске, отметка уровня не обновлена."""
    def no_anchor(event):
        raise OSError("power lost")
    ledger._write_high_water = no_anchor
    with pytest.raises(OSError):
        ledger.append("CORE_X", 99, {"last": True})


def test_complete_event_without_high_water_is_accepted(tmp_path, signer):
    crash_before_high_water(fill(tmp_path, signer))
    again = ContinuityLedger(ledger_path(tmp_path), signer=signer)
    assert len(again.events()) == 4 and again.events()[-1].payload == {"last": True}
    assert again.recovery_note["kind"] == "high_water_advanced"
    assert again.tamper_check()
    again.append("CORE_X", 100, {"after": True})        # журнал снова пишет
    assert ContinuityLedger(ledger_path(tmp_path), signer=signer).recovery_note is None


def test_first_event_without_high_water_is_accepted(tmp_path, signer):
    crash_before_high_water(ContinuityLedger(ledger_path(tmp_path), signer=signer))
    again = ContinuityLedger(ledger_path(tmp_path), signer=signer)
    assert len(again.events()) == 1 and again.tamper_check()


def test_torn_last_line_is_quarantined(tmp_path, signer):
    fill(tmp_path, signer)
    path = ledger_path(tmp_path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"schema": "SCA-1", "event_seq')          # выключение посреди записи
    again = ContinuityLedger(path, signer=signer)
    assert len(again.events()) == 3 and again.tamper_check()
    assert again.recovery_note["kind"] == "torn_tail_quarantined"
    torn = list(path.parent.glob("ledger.jsonl.torn-*"))
    assert len(torn) == 1 and "event_seq" in torn[0].read_text(encoding="utf-8")
    again.append("CORE_X", 4, {"after": True})
    assert len(ContinuityLedger(path, signer=signer).events()) == 4


def test_forged_extra_event_is_still_rejected(tmp_path, signer):
    """Без ключа узла «догнать отметку» нельзя: подпись не сойдётся."""
    from core.continuity.events import ContinuityEvent
    ledger = fill(tmp_path, signer)
    previous = ledger.latest()
    forged = ContinuityEvent(
        event_type="CORE_X", event_sequence=previous.event_sequence + 1,
        state_version=99, payload={"evil": True}, body_id=None,
        previous_event_hash=previous.content_hash(), state_hash=None,
    )
    (tmp_path / "attacker").mkdir()
    attacker = NodeIdentity(tmp_path / "attacker" / "node.json")
    forged.signature = attacker.sign(forged.signing_bytes())
    with ledger_path(tmp_path).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(forged.as_dict(), sort_keys=True, ensure_ascii=False) + "\n")
    with pytest.raises(ContinuityVerificationError, match="signature"):
        ContinuityLedger(ledger_path(tmp_path), signer=signer)


def test_two_events_ahead_is_still_rejected(tmp_path, signer):
    ledger = fill(tmp_path, signer)
    hw = Path(str(ledger_path(tmp_path)) + ".highwater")
    old_anchor = hw.read_text(encoding="utf-8")
    ledger.append("CORE_X", 4, {})
    ledger.append("CORE_X", 5, {})
    hw.write_text(old_anchor, encoding="utf-8")
    with pytest.raises(ContinuityVerificationError, match="ahead of high-water"):
        ContinuityLedger(ledger_path(tmp_path), signer=signer)


def test_rollback_is_still_rejected(tmp_path, signer):
    fill(tmp_path, signer)
    path = ledger_path(tmp_path)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:-1]), encoding="utf-8")
    with pytest.raises(ContinuityVerificationError, match="rollback"):
        ContinuityLedger(path, signer=signer)


def test_garbage_in_the_middle_is_still_rejected(tmp_path, signer):
    fill(tmp_path, signer)
    path = ledger_path(tmp_path)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    lines.insert(1, '{"broken":\n')
    path.write_text("".join(lines), encoding="utf-8")
    with pytest.raises(ContinuityVerificationError, match="malformed"):
        ContinuityLedger(path, signer=signer)


def test_torn_line_with_newline_is_corruption_not_power_loss(tmp_path, signer):
    fill(tmp_path, signer)
    path = ledger_path(tmp_path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"broken":\n')
    with pytest.raises(ContinuityVerificationError, match="malformed"):
        ContinuityLedger(path, signer=signer)


def test_torn_tail_after_missing_high_water_update_is_rejected(tmp_path, signer):
    """Оборванная строка допустима, только если остальное ровно совпадает с отметкой."""
    ledger = fill(tmp_path, signer)
    crash_before_high_water(ledger)
    path = ledger_path(tmp_path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"schema": "SCA')
    with pytest.raises(ContinuityVerificationError):
        ContinuityLedger(path, signer=signer)


def test_unsigned_ledger_keeps_strict_behaviour(tmp_path):
    ledger = ContinuityLedger(ledger_path(tmp_path))
    ledger.append("CORE_X", 1, {})
    crash_before_high_water(ledger)
    with pytest.raises(ContinuityVerificationError, match="ahead of high-water"):
        ContinuityLedger(ledger_path(tmp_path))


def test_shadow_restarts_after_power_loss_between_event_and_anchor(tmp_path, signer):
    from core.continuity.shadow import ContinuityShadow
    root = tmp_path / "sim"

    def core_event(i, previous):
        return {"event_id": f"e{i}", "type": "memory.created", "payload": {"n": i},
                "hash": f"{i:064d}", "previous": previous}

    shadow = ContinuityShadow(root, signer)
    shadow.on_core_event(core_event(1, "0" * 64))
    shadow.on_core_event(core_event(2, f"{1:064d}"))
    shadow.ledger._write_high_water = lambda event: (_ for _ in ()).throw(OSError("power"))
    with pytest.raises(OSError):
        shadow.on_core_event(core_event(3, f"{2:064d}"))

    again = ContinuityShadow(root, signer)
    status = again.status()
    assert status["health"] == "healthy"
    assert status["recovered_at_start"]["kind"] == "high_water_advanced"
    assert status["memory_version"] == 3 and status["ledger_events"] == 3
    again.on_core_event(core_event(4, f"{3:064d}"))      # и дальше пишет по порядку
    assert ContinuityShadow(root, signer).status()["ledger_events"] == 4
