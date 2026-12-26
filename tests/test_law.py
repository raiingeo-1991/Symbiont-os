"""Закон в коде: сверка, утверждение владельцем, проверки статей, иммунитет."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

import symbiont_core as core
from core import law
from core.immunity_worker import ImmunityWorker
from core.owner_profile import OwnerProfile

ROOT = Path(__file__).resolve().parents[1]


class Journal:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append({"type": kind, "payload": payload})

    def all_events(self):
        return list(self.events)

    def verify(self):
        return True, len(self.events)


class ImmuneMemory:
    def __init__(self):
        self.items = {}

    def record_evidence(self, *, source_event_id, evidence_kind, incident_id, **kw):
        key = (source_event_id, evidence_kind)
        if key not in self.items:
            self.items[key] = {"evidence_id": f"ev-{len(self.items) + 1}", "incident_id": incident_id,
                               "evidence_kind": evidence_kind, "source_event_id": source_event_id, **kw}
        return self.items[key]["evidence_id"]

    def list_evidence(self, incident_id=None):
        return [i for i in self.items.values() if incident_id in (None, i["incident_id"])]


class SIS:
    def __init__(self):
        self.anchored = []

    def anchor_evidence(self, item):
        self.anchored.append(item["evidence_id"])

    def cross_check(self, memory):
        return {"valid": True, "evidence_checked": len(memory.list_evidence())}


@pytest.fixture
def project(tmp_path):
    """A copy of the Law files, so tests may change them."""
    root = tmp_path / "project"
    (root / "docs").mkdir(parents=True)
    (root / "law").mkdir()
    shutil.copy(ROOT / "docs" / "LAW.md", root / "docs" / "LAW.md")
    shutil.copy(ROOT / "law" / "law-v1.json", root / "law" / "law-v1.json")
    return root


@pytest.fixture
def guard(project, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return law.LawGuard(project, data, Journal())


# ---------------------------------------------------------------- the book

def test_real_law_files_are_valid():
    fingerprint = law.LawBook(ROOT).fingerprint()
    assert fingerprint["rules"] == 21 and fingerprint["version"] == "1.1"


@pytest.mark.parametrize("number, heading", [(1, "### Статья 1. Владелец решает"),
                                             (10, "### Статья 10. Возраст и опекуны"),
                                             (15, "## Статья 15. О самом Законе")])
def test_article_text(number, heading):
    text = law.LawBook(ROOT).article_text(number)
    assert text.startswith(heading)
    assert f"Статья {number + 1}." not in text


def test_missing_article():
    assert law.LawBook(ROOT).article_text(99) is None


def test_broken_rules_are_rejected(project):
    path = project / "law" / "law-v1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["rules"][0]["invariant"]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(law.LawError):
        law.LawBook(project).fingerprint()


# ---------------------------------------------------------------- approval

def test_not_approved_until_owner_approves(guard):
    assert guard.state()[0] == law.NOT_APPROVED
    memory, sis = ImmuneMemory(), SIS()
    record = guard.approve(memory, sis)
    assert guard.state()[0] == law.MATCH
    assert record["sis_anchored"] and sis.anchored
    event = [e for e in guard.journal.events if e["type"] == "security.law.approved"][0]
    assert event["payload"]["md_sha256"] == record["md_sha256"]
    assert event["payload"]["approved_by"] == "owner"
    kinds = {item["evidence_kind"] for item in memory.list_evidence()}
    assert kinds == {"fact"}


def test_changed_text_is_an_alarm(guard, project):
    guard.approve()
    with (project / "docs" / "LAW.md").open("a", encoding="utf-8") as f:
        f.write("\nСимбионт может сам менять Закон.\n")
    state, details = guard.state()
    assert state == law.CHANGED and details["changed"] == ["docs/LAW.md"]


def test_forged_approval_file_is_caught_by_the_journal(guard, project):
    guard.approve()
    with (project / "law" / "law-v1.json").open("a", encoding="utf-8") as f:
        f.write(" ")
    # an attacker also rewrites the approval file to the new hashes
    forged = law.LawBook(project).fingerprint()
    guard.approvals[-1].update({"md_sha256": forged["md_sha256"], "json_sha256": forged["json_sha256"]})
    state, details = guard.state()
    assert state == law.CHANGED and "журнале" in details["changed"][0]


def test_damaged_approval_file_is_quarantined(project, tmp_path):
    data = tmp_path / "data2"
    data.mkdir()
    (data / "law_approval.json").write_text("{oops", encoding="utf-8")
    guard = law.LawGuard(project, data, Journal())
    assert guard.quarantined and guard.state()[0] == law.NOT_APPROVED
    assert list(data.glob("law_approval.json.corrupt-*"))


def test_lost_approval_file_falls_back_to_the_journal(guard, project):
    guard.approve()
    guard.path.unlink()
    reloaded = law.LawGuard(project, guard.path.parent, guard.journal)
    state, details = reloaded.state()
    assert state == law.MATCH and details["source"] == "journal"


def test_lost_approval_file_and_changed_law_is_an_alarm(guard, project):
    guard.approve()
    guard.path.unlink()
    (project / "docs" / "LAW.md").write_text("подменено", encoding="utf-8")
    reloaded = law.LawGuard(project, guard.path.parent, guard.journal)
    state, details = reloaded.state()
    assert state == law.CHANGED and "law_approval.json нет" in details["changed"][0]


def test_older_journal_approval_with_other_field_names_counts(project, tmp_path):
    """The owner's approval of 9 December was written before law_approval.json existed."""
    data = tmp_path / "data3"
    data.mkdir()
    current = law.LawBook(project).fingerprint()
    journal = Journal()
    journal.append("security.law.approved", {"files": {"docs/LAW.md": current["md_sha256"],
                                                        "law/law-v1.json": current["json_sha256"]}})
    state, details = law.LawGuard(project, data, journal).state()
    assert state == law.MATCH and details["source"] == "journal"


def test_reapproval_keeps_history(guard, project):
    guard.approve()
    (project / "docs" / "LAW.md").write_text("# Закон v2\n", encoding="utf-8")
    guard.approve()
    assert len(guard.approvals) == 2 and guard.state()[0] == law.MATCH


# ---------------------------------------------------------------- checks

def fake_sym(tmp_path, journal_valid=True, age=None):
    owner = OwnerProfile(tmp_path / "owner.json")
    if age is not None:
        owner.update({"age": age}, complete=True)
    journal = SimpleNamespace(verify=lambda: (journal_valid, 7))
    memory = ImmuneMemory()
    return SimpleNamespace(
        root=tmp_path, permissions=core.PermissionGate(), owner=owner, journal=journal,
        immune_memory=memory, sis_integrity=SIS(), mind=SimpleNamespace(proactive=False),
        memory=SimpleNamespace(), listener=SimpleNamespace(is_active=lambda: False),
        p2p=SimpleNamespace(security_startup_guard=lambda net: (False, "")),
        economy=SimpleNamespace(settle_quest_reward=lambda *a: None),
        immunity_worker=ImmunityWorker(lambda: {}, journal=Journal()),
        _memory_integrity_status=lambda: {"status": "VALID"},
        memory_integrity_pending=lambda: [],
    )


def by_id(report):
    return {item["rule_id"]: item for item in report["rules"]}


def test_every_rule_gets_a_status(guard, tmp_path):
    guard.approve()
    report = law.check_law(fake_sym(tmp_path, age=40), guard)
    rules = by_id(report)
    assert len(rules) == 21
    assert rules["LAW-BASE-1"]["status"] == law.HUMAN
    assert rules["LAW-AUT-1"]["status"] in (law.PASS, law.UNKNOWN)
    assert rules["LAW-LAW-1"]["status"] == law.PASS
    assert rules["LAW-HIST-1"]["status"] == law.PASS
    assert rules["LAW-MEM-2"]["status"] == law.PASS
    assert rules["LAW-AGE-1"]["status"] == law.NOT_APPLICABLE
    assert rules["LAW-ECO-1"]["status"] == law.DEVIATION
    assert rules["LAW-CONT-1"]["status"] == law.DEVIATION
    assert report["alarm"] is False


def test_broken_journal_and_changed_law_raise_the_alarm(guard, project, tmp_path):
    guard.approve()
    (project / "docs" / "LAW.md").write_text("подменено", encoding="utf-8")
    report = law.check_law(fake_sym(tmp_path, journal_valid=False), guard)
    rules = by_id(report)
    assert rules["LAW-HIST-1"]["status"] == law.DEVIATION
    assert rules["LAW-LAW-1"]["status"] == law.DEVIATION
    assert report["alarm"] is True


def test_minor_owner_is_a_deviation_until_guardians_exist(guard, tmp_path):
    report = law.check_law(fake_sym(tmp_path, age=14), guard)
    assert by_id(report)["LAW-AGE-1"]["status"] == law.DEVIATION


def test_policy_file_contradicting_the_core_is_caught(guard, tmp_path):
    (tmp_path / "security_policy.json").write_text('{"payment.execute": true}', encoding="utf-8")
    report = law.check_law(fake_sym(tmp_path), guard)
    assert by_id(report)["LAW-OWN-1"]["status"] == law.DEVIATION


def test_checks_are_read_only(guard, tmp_path):
    sym = fake_sym(tmp_path, age=40)
    before = sym.permissions.snapshot()
    law.check_law(sym, guard)
    assert sym.permissions.snapshot() == before
    assert guard.approvals == []          # checking never approves


def test_deviations_become_anchored_suspicions_once(guard, tmp_path):
    sym = fake_sym(tmp_path)
    report = law.check_law(sym, guard)
    first = law.record_deviations(report, sym.immune_memory, sym.sis_integrity)
    second = law.record_deviations(report, sym.immune_memory, sym.sis_integrity)
    deviations = sum(1 for item in report["rules"] if item["status"] == law.DEVIATION)
    assert first["recorded"] == deviations > 0
    assert len(sym.immune_memory.list_evidence()) == deviations   # idempotent
    assert {i["evidence_kind"] for i in sym.immune_memory.list_evidence()} == {"suspicion"}


def test_rule_labels():
    assert law.rule_label("foundation") == "Основа"
    assert law.rule_label("article-6") == "ст. 6"
    assert law.rule_label("article-6-addition") == "ст. 6 (доп.)"


# ---------------------------------------------------------------- immunity worker

def test_scan_duration_is_recorded_and_law_alarm_alerts():
    journal = Journal()
    worker = ImmunityWorker(lambda: {"law_alarm": True, "law_deviations": 2}, journal=journal)
    worker.run_once()
    status = worker.status()
    assert isinstance(status["last_duration_seconds"], float)
    cycle = [e for e in journal.events if e["type"] == "immunity.cycle.completed"][0]
    assert "duration_seconds" in cycle["payload"] and cycle["payload"]["law_deviations"] == 2
    alerts = worker.pop_alerts()
    assert alerts and "law" in alerts[0]["reason"]


# ---------------------------------------------------------------- core and shell

@pytest.fixture
def sym(tmp_path):
    instance = core.Symbiont(tmp_path / "sym", show_recovery_phrase=False)
    yield instance
    instance.close()


def test_core_starts_with_law_not_approved(sym):
    assert sym.law.state()[0] == law.NOT_APPROVED
    assert not [f for f in sym.startup_faults() if "Закон" in f]


def test_changed_law_is_a_startup_fault(sym, project):
    sym.law = law.LawGuard(project, sym.root, sym.journal)
    sym.law.approve()
    (project / "docs" / "LAW.md").write_text("подменено", encoding="utf-8")
    assert any("Закон изменён без утверждения" in f for f in sym.startup_faults())


def run_shell(sym, command, answers, monkeypatch, capsys):
    queue = list(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": queue.pop(0) if queue else "нет")
    core.Shell(sym).execute(command)
    return capsys.readouterr().out


def test_shell_approval_needs_owner_yes(sym, monkeypatch, capsys):
    out = run_shell(sym, "закон утвердить", ["нет"], monkeypatch, capsys)
    assert "не утверждаю" in out and sym.law.state()[0] == law.NOT_APPROVED
    out = run_shell(sym, "закон утвердить", ["да"], monkeypatch, capsys)
    assert "Закон утверждён" in out and sym.law.state()[0] == law.MATCH
    assert any(e["type"] == "security.law.approved" for e in sym.journal.all_events())


def test_shell_shows_article_and_report(sym, monkeypatch, capsys):
    out = run_shell(sym, "закон 9", [], monkeypatch, capsys)
    assert out.startswith("### Статья 9. Приватность чужих голосов")
    out = run_shell(sym, "закон", [], monkeypatch, capsys)
    assert "ещё не утверждён" in out and "Отклонения:" in out
    assert not any(e["type"] == "security.law.checked" for e in sym.journal.all_events())


def test_shell_check_records_deviations(sym, monkeypatch, capsys):
    out = run_shell(sym, "закон проверить", [], monkeypatch, capsys)
    assert "Отклонения записаны в иммунную память как подозрения" in out
    assert any(e["type"] == "security.law.checked" for e in sym.journal.all_events())


def test_tampered_memory_is_a_startup_alarm(tmp_path):
    import sqlite3
    root = tmp_path / "tampered"
    first = core.Symbiont(root, show_recovery_phrase=False)
    first.remember("если давление ниже 2 бар, то котёл останавливается")
    first.create_memory_integrity_baseline()
    assert not [f for f in first.startup_faults() if "Память изменена" in f]
    first.close()
    db = sqlite3.connect(root / "memory.sqlite3")
    db.execute("update memories set text = replace(text, 'ниже 2 бар', 'ниже 5 бар')")
    db.commit()
    db.close()
    second = core.Symbiont(root, show_recovery_phrase=False)
    try:
        faults = [f for f in second.startup_faults() if "Память изменена" in f]
        assert faults and "изменено: 1" in faults[0]
    finally:
        second.close()


def test_trust_without_a_command_is_not_a_pass(sym, monkeypatch):
    """Статья 13: доверие отзываемо, только если владелец может его отозвать, а не потому что есть функция."""
    rule = lambda: by_id(sym.law_check())["LAW-NET-1"]
    assert rule()["status"] == law.DEVIATION and "отозвать" in rule()["evidence"]
    for name in ("confirm_peer_trust", "revoke_peer_trust"):
        monkeypatch.setattr(sym, name, lambda *args: True, raising=False)
    assert rule()["status"] == law.PASS
