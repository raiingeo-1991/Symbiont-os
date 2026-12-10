import contextlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "active_immunity"))
from p2p_drill import P2PDrill  # noqa: E402

from symbiont_core import Shell, Symbiont  # noqa: E402


@pytest.fixture(scope="module")
def report():
    return P2PDrill(ROOT, trickle_seconds=10, slot_deadline=10).run()


def test_drill_runs_against_a_working_network(report):
    assert report["status"] in ("FINDINGS", "NO_FINDINGS")
    assert report["action"] == "NONE"
    assert "127.0.0.1" in report["network"]


def test_no_attack_changes_state(report):
    # Forged, replayed, spoofed and malformed traffic must never reach handlers.
    assert all(int(s.get("effects", 0) or 0) == 0 for s in report["scenarios"])
    assert not [f for f in report["findings"] if f["rule_id"] == "RULE-NO-EFFECT"]


def test_attacks_do_not_break_the_trusted_peer(report):
    broken = [f for f in report["findings"]
              if f["rule_id"] == "RULE-STAYS-AVAILABLE"
              and f["scenario"] not in ("idle_slot_exhaustion", "connection_flood",
                                        # known trade-off: a flood from the peer's own
                                        # address (shared NAT) uses up that address's rate
                                        "shared_address_flood")]
    assert broken == []


def test_slots_come_back_after_attacker_leaves(report):
    assert not [f for f in report["findings"] if f["rule_id"] == "RULE-RELEASES"]


def test_findings_are_recorded_as_suspicions(tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):
        sym = Symbiont(tmp_path / "s", show_recovery_phrase=False)
    try:
        rep = {"version": "t", "status": "FINDINGS", "started_at": "now",
               "scenarios": [{"scenario": "x"}],
               "findings": [{"rule_id": "RULE-LEAVES-TRACE", "scenario": "x", "detail": "d", "severity": "medium"}]}
        assert P2PDrill.record(rep, sym.immune_memory, sym.sis_integrity)["findings_recorded"] == 1
        kinds = {e["evidence_kind"] for e in sym.immune_memory.list_evidence()
                 if e["source_event_type"] == "immune.drill.finding.candidate"}
        assert kinds == {"suspicion"}
    finally:
        sym.close()


def test_shell_asks_before_attacking(tmp_path, monkeypatch, capsys):
    with contextlib.redirect_stdout(io.StringIO()):
        sym = Symbiont(tmp_path / "s", show_recovery_phrase=False)
    try:
        monkeypatch.setattr("builtins.input", lambda prompt="": "нет")
        Shell(sym).execute("immunity p2p")
        assert "Отменено." in capsys.readouterr().out
    finally:
        sym.close()


def test_every_rejected_attack_leaves_a_trace(report):
    # Fixed after the first drill: refusals are journaled as security.p2p_rejected.
    assert not [f for f in report["findings"] if f["rule_id"] == "RULE-LEAVES-TRACE"]


def test_trickling_connections_are_cut(report):
    assert not [f for f in report["findings"] if f["rule_id"] == "RULE-BOUNDED-TIME"]


def test_one_address_cannot_lock_out_a_trusted_peer(report):
    flood = next(s for s in report["scenarios"] if s["scenario"] == "connection_flood")
    if flood["attacker_address"] == "127.0.0.1":
        pytest.skip("only one loopback address: attacker and peer cannot be told apart")
    blocked = [f for f in report["findings"] if f["rule_id"] == "RULE-STAYS-AVAILABLE"
               and f["scenario"] in ("idle_slot_exhaustion", "connection_flood")]
    assert blocked == []
