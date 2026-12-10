import contextlib
import hashlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "active_immunity"))
from fault_drill import FaultDrill  # noqa: E402

from symbiont_core import Shell, Symbiont  # noqa: E402

BASE = {"started": True, "memories": 5, "journal_events": 10, "immune_evidence": 3, "sis_anchors": 3,
        "components": {"immune_memory": True, "sis": True, "tsk": True, "shadow": False,
                       "node_identity": True},
        "errors": {}, "reported_faults": [], "identity": "sym-1", "node_id": "N",
        "device": "d1", "profile_name": "Сим"}


def drill(tmp_path):
    (tmp_path / "data").mkdir(exist_ok=True)
    return FaultDrill(ROOT, tmp_path / "data")


def judge(tmp_path, obs, rel="x.json", kind="delete", damaged=None, events=(), unstable=()):
    return drill(tmp_path)._judge(BASE, {**BASE, **obs}, rel, kind, damaged, tmp_path / "case",
                                  list(events), unstable)


def rules(findings):
    return {f["rule_id"] for f in findings}


def test_silent_shrink_is_a_finding(tmp_path):
    assert rules(judge(tmp_path, {"memories": 0})) == {"RULE-NO-SILENT-LOSS"}


def test_reported_shrink_is_not_a_finding(tmp_path):
    assert judge(tmp_path, {"memories": 0, "reported_faults": ["память пропала"]}) == []
    assert judge(tmp_path, {"memories": 0}, events=["memory.restore_failed"]) == []


def test_unrelated_message_does_not_explain_a_loss(tmp_path):
    # Lesson from the owner's phone: a TSK complaint hid the loss of the journal.
    found = judge(tmp_path, {"journal_events": 1, "errors": {"tsk": "TSKPinError"}})
    assert rules(found) == {"RULE-NO-SILENT-LOSS"}
    assert "only unrelated messages" in found[0]["detail"]
    assert judge(tmp_path, {"journal_events": 1, "reported_faults": ["журнал повреждён"]}) == []


def test_baseline_messages_do_not_count_as_reporting(tmp_path):
    base_errors = {**BASE, "errors": {"shadow": "off"}}
    found = drill(tmp_path)._judge(base_errors, {**base_errors, "memories": 0}, "m", "delete",
                                   None, tmp_path, [], ())
    assert rules(found) == {"RULE-NO-SILENT-LOSS"}


def test_silent_disable_is_a_finding(tmp_path):
    comps = {**BASE["components"], "tsk": False}
    assert rules(judge(tmp_path, {"components": comps})) == {"RULE-NO-SILENT-DISABLE"}


def test_disable_with_reason_is_fine(tmp_path):
    comps = {**BASE["components"], "tsk": False}
    assert judge(tmp_path, {"components": comps, "errors": {"tsk": "TSKError"}}) == []


def test_unexplained_stop_vs_protective_stop(tmp_path):
    stop = {"started": False, "stop_type": "DatabaseError", "stop_message": "malformed"}
    assert rules(judge(tmp_path, stop)) == {"RULE-STOP-NEEDS-REASON"}
    protective = {"started": False, "stop_type": "IdentityError", "stop_message": "refusing"}
    assert judge(tmp_path, protective) == []


def test_silent_overwrite_and_quarantine(tmp_path):
    case = tmp_path / "case"
    case.mkdir()
    (case / "agent.json").write_text("{}")
    found = judge(tmp_path, {}, rel="agent.json", kind="garbage_middle", damaged=b"{broken")
    assert rules(found) == {"RULE-NO-SILENT-OVERWRITE"}
    (case / "agent.json.corrupt-1").write_bytes(b"{broken")
    assert judge(tmp_path, {}, rel="agent.json", kind="garbage_middle", damaged=b"{broken") == []


def test_unstable_value_is_not_repeated_per_case(tmp_path):
    assert rules(judge(tmp_path, {"device": "d2"})) == {"RULE-NO-SILENT-CHANGE"}
    assert judge(tmp_path, {"device": "d2"}, unstable={"device"}) == []


def test_discovery_skips_locks_reports_and_hidden(tmp_path):
    data = tmp_path / "data"
    (data / "immune_reports").mkdir(parents=True)
    (data / ".hidden").mkdir()
    for name in ("events.log", "events.log.lock", "a.sqlite3-wal", "agent.json.corrupt-1",
                 "immune_reports/r.json", ".hidden/k.json", "x.tmp"):
        (data / name).write_text("x")
    assert FaultDrill(ROOT, data).discover_files(data) == ["events.log"]


def tree_digest(root):
    h = hashlib.sha256()
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and not path.name.endswith((".lock", "-wal", "-shm")):
            h.update(str(path.relative_to(root)).encode()); h.update(path.read_bytes())
    return h.hexdigest()


@pytest.fixture
def live(tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):
        sym = Symbiont(tmp_path / "live", show_recovery_phrase=False)
    sym.remember("запись для полигона")
    sym.close()
    return tmp_path / "live"


def test_drill_runs_on_copies_and_never_touches_live_data(live):
    before = tree_digest(live)
    report = FaultDrill(ROOT, live, timeout_seconds=60).run()
    assert tree_digest(live) == before
    assert report["cases"] > 20 and report["action"] == "NONE"
    assert report["status"] in ("FINDINGS", "NO_FINDINGS")
    # Independent verification of the fixes: deleting the memory database or the
    # journal is now a protective stop, so the drill finds no gap there.
    touched = {(f["file"], f["fault"]) for f in report["findings"]}
    assert ("memory.sqlite3", "delete") not in touched
    assert ("events.log", "delete") not in touched


def test_drill_findings_are_recorded_as_anchored_suspicions(live, tmp_path):
    with contextlib.redirect_stdout(io.StringIO()):
        sym = Symbiont(live, show_recovery_phrase=False)
    try:
        report = {"version": "t", "cases": 1, "files": 1, "status": "FINDINGS", "started_at": "now",
                  "findings": [{"rule_id": "RULE-NO-SILENT-LOSS", "file": "m", "fault": "delete",
                                "severity": "high", "detail": "d"}]}
        result = FaultDrill.record(report, sym.immune_memory, sym.sis_integrity)
        again = FaultDrill.record(report, sym.immune_memory, sym.sis_integrity)
        assert result["findings_recorded"] == again["findings_recorded"] == 1
        kinds = [e["evidence_kind"] for e in sym.immune_memory.list_evidence()
                 if e["source_event_type"].startswith("immune.drill.")]
        assert sorted(kinds) == ["fact", "suspicion"]  # idempotent: no duplicates
        assert sym.sis_integrity.cross_check(sym.immune_memory)["valid"] is True
    finally:
        sym.close()


def test_shell_drill_asks_first(live, monkeypatch, capsys):
    with contextlib.redirect_stdout(io.StringIO()):
        sym = Symbiont(live, show_recovery_phrase=False)
    try:
        monkeypatch.setattr("builtins.input", lambda prompt="": "нет")
        Shell(sym).execute("immunity drill")
        assert "Отменено." in capsys.readouterr().out
        assert not list((live / "immune_reports").glob("fault-drill-*"))
    finally:
        sym.close()


def test_pgi_findings_become_anchored_suspicions(live, monkeypatch):
    pytest.importorskip("pgi.contracts")
    (live / "security_policy.json").write_text('{"payment.execute": true}', encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        sym = Symbiont(live, show_recovery_phrase=False)
    try:
        first = sym.record_pgi_findings()["recorded"]
        assert first >= 1
        assert sym.record_pgi_findings()["recorded"] == first
        pgi = [e for e in sym.immune_memory.list_evidence()
               if e["source_event_type"] == "immune.pgi.finding.candidate"]
        assert pgi and {e["evidence_kind"] for e in pgi} == {"suspicion"}
        assert len(pgi) == first  # recorded once, not duplicated
        assert sym.sis_integrity.cross_check(sym.immune_memory)["valid"] is True
    finally:
        sym.close()
