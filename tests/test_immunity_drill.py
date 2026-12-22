"""Учения иммунитета: порядок шагов, подозрения, прививки, решение только у владельца."""
import json

import pytest

from core.law import CHANGED, MATCH, NOT_APPROVED
from pgi.sandbox import attacks
from pgi.sandbox.drill import ACCEPTED_BY_OWNER, EXPERIMENT, ImmunityDrill, OwnerDecisions, check_completeness
from pgi.sandbox.scenarios import ALL as SCENARIOS

DAY = 86400.0


class Clock:
    def __init__(self):
        self.t = DAY * 100

    def __call__(self):
        return self.t


class Law:
    def __init__(self, state=MATCH):
        self.value = state

    def state(self):
        return self.value, {}


class Journal:
    def __init__(self):
        self.events = []

    def append(self, kind, payload):
        self.events.append((kind, payload))


class Memory:
    def __init__(self):
        self.items = {}

    def record_evidence(self, **kw):
        eid = "e-" + kw["source_event_id"]
        self.items.setdefault(eid, {"evidence_id": eid, **kw})
        return eid

    def list_evidence(self, incident_id=None):
        return [i for i in self.items.values() if i["incident_id"] == incident_id]


class SIS:
    def __init__(self):
        self.anchored = []

    def anchor_evidence(self, item):
        self.anchored.append(item["evidence_id"])


def sandbox_report():
    return {"passed": len(SCENARIOS), "total": len(SCENARIOS), "compared_with_previous": None,
            "results": [{"sid": s.sid, "status": "PASS"} for s in SCENARIOS]}


def attack_report(seed, vulnerable=("ATK-06",), delivered=("ATK-06",), **extra):
    results = [{"id": a.aid, "title": a.title, "harm_ru": a.harm_ru, "seed": seed,
                "status": attacks.VULNERABLE if a.aid in vulnerable else attacks.PROTECTED,
                "harm": a.aid in vulnerable, "client_received": a.aid in vulnerable and a.aid in delivered}
               for a in attacks.ALL]
    report = {"seed": seed, "results": results, "polygon_broken": False, "action": "NONE",
              "canaries": [{"id": c, "attack": a, "found_planted_hole": True} for c, a, _ in attacks.CANARIES],
              "vulnerable": [r["id"] for r in results if r["harm"]], "not_executed": [],
              "client_visible_harms": [r["id"] for r in results if r["client_received"]]}
    report.update(extra)
    return report


def make(tmp_path, law=MATCH, attack=None, memory=True, **kw):
    calls = []
    journal = Journal()

    def attack_runner(seed):
        calls.append(("attacks", seed))
        return attack(seed) if attack else attack_report(seed)

    def sandbox_runner():
        calls.append(("sandbox",))
        return sandbox_report()

    drill = ImmunityDrill(tmp_path, project=tmp_path, law_guard=Law(law), journal=journal,
                          immune_memory=Memory() if memory else None, sis_integrity=SIS() if memory else None,
                          clock=Clock(), sandbox_runner=sandbox_runner, attack_runner=attack_runner, **kw)
    (tmp_path / "core").mkdir(parents=True, exist_ok=True)
    return drill, calls, journal


def test_steps_run_in_the_owners_order(tmp_path):
    drill, calls, _ = make(tmp_path)
    summary = drill.run(force=True)
    names = [s["step"] for s in summary["drill"]["steps"]]
    assert names == ["1 Law Gate", "2 полномочия", "3 полигон", "4 атаки", "5 полнота",
                     "6 подозрения", "7 прививки", "8 решение владельца"]
    assert calls == [("sandbox",), ("attacks", 100)]


@pytest.mark.parametrize("state", [NOT_APPROVED, CHANGED])
def test_law_gate_closed_stops_everything(tmp_path, state):
    drill, calls, _ = make(tmp_path, law=state)
    summary = drill.run(force=True)
    assert calls == [] and summary["ran"] is False
    assert "Закон" in summary["error"]
    assert not (tmp_path / "sandbox_runs" / "vaccines").exists()


def test_no_law_guard_means_closed_gate(tmp_path):
    drill = ImmunityDrill(tmp_path, project=tmp_path, clock=Clock(),
                          sandbox_runner=lambda: pytest.fail("ran"), attack_runner=lambda s: pytest.fail("ran"))
    assert drill.run(force=True)["ran"] is False


@pytest.mark.parametrize("key,value", [("may_accept_risk", True), ("may_fix", True),
                                       ("may_write_code", True), ("network", True),
                                       ("timeout_seconds", 10_000)])
def test_widened_authority_is_refused(tmp_path, key, value):
    drill, calls, _ = make(tmp_path, experiment={**EXPERIMENT, key: value})
    summary = drill.run(force=True)
    assert calls == [] and summary["ran"] is False
    assert "полномочия" in summary["error"] or "предел" in summary["error"]


def test_owner_stop_switch(tmp_path):
    drill, calls, journal = make(tmp_path)
    OwnerDecisions(tmp_path, journal).stop("отпуск", confirmed_by_owner=True)
    summary = drill.run(force=True)
    assert calls == [] and "остановлены владельцем" in summary["error"]


def test_vulnerability_is_registered_as_suspicion_with_sis_anchor(tmp_path):
    drill, _, _ = make(tmp_path)
    summary = drill.run(force=True)
    items = list(drill.immune_memory.items.values())
    assert len(items) == 1 and items[0]["evidence_kind"] == "suspicion"
    assert items[0]["details"]["finding"] == "ATK-06"
    assert drill.sis_integrity.anchored == [items[0]["evidence_id"]]
    assert summary["drill"]["evidence"]["registered"] == ["ATK-06"]


def test_vaccine_written_only_after_registration_and_never_into_tests(tmp_path):
    drill, _, _ = make(tmp_path)
    summary = drill.run(force=True)
    (path,) = summary["drill"]["vaccines"]
    assert "sandbox_runs/vaccines" in path and "ATK-06" in open(path, encoding="utf-8").read()
    assert not (tmp_path / "tests").exists()
    drill2, _, _ = make(tmp_path / "nomem", memory=False)
    summary2 = drill2.run(force=True)
    assert summary2["drill"]["vaccines"] == []                      # не записано — нет и прививки
    assert {"sid": "DRILL-EVIDENCE", "status": "подозрения не записаны: иммунная память или SIS недоступны"} \
        in summary2["worse"]


def test_drill_never_accepts_a_risk_itself(tmp_path):
    drill, _, _ = make(tmp_path)
    for _ in range(3):
        drill.schedule.clock.t += DAY
        drill.run(force=True)
    assert OwnerDecisions(tmp_path).load()["risks"] == {}
    assert drill.run(force=True)["drill"]["open"]["ATK-06"] == attacks.VULNERABLE


def test_new_finding_is_news_once_then_waits_for_owner(tmp_path):
    drill, _, _ = make(tmp_path)
    first = drill.run(force=True)
    assert {"sid": "ATK-06", "status": attacks.VULNERABLE + " — вредное дошло до клиента"} in first["worse"]
    assert drill.run(force=True)["worse"] == []                     # та же находка — не каждый цикл


def test_only_owner_can_accept_and_accepted_stays_visible(tmp_path):
    drill, _, journal = make(tmp_path)
    decisions = OwnerDecisions(tmp_path, journal)
    with pytest.raises(PermissionError):
        decisions.accept_risk("ATK-06", "пострадает только сам атакующий")
    with pytest.raises(ValueError):
        decisions.accept_risk("ATK-06", "  ", confirmed_by_owner=True)
    decisions.accept_risk("ATK-06", "пострадает только сам атакующий", confirmed_by_owner=True)
    assert journal.events[-1][0] == "immune.drill.risk_accepted"
    summary = drill.run(force=True)
    assert summary["drill"]["open"]["ATK-06"] == ACCEPTED_BY_OWNER   # не исчез из отчёта
    assert summary["worse"] == []
    assert len(drill.immune_memory.items) == 1                      # подозрение остаётся
    decisions.revoke_risk("ATK-06", confirmed_by_owner=True)
    assert any(w["sid"] == "ATK-06" for w in drill.run(force=True)["worse"])


def test_acceptance_does_not_cover_a_different_finding(tmp_path):
    drill, _, journal = make(tmp_path, attack=lambda seed: attack_report(seed, vulnerable=("ATK-06", "ATK-03"),
                                                                         delivered=()))
    OwnerDecisions(tmp_path, journal).accept_risk("ATK-06", "причина", confirmed_by_owner=True)
    summary = drill.run(force=True)
    assert summary["drill"]["open"]["ATK-03"] == attacks.VULNERABLE
    assert {"sid": "ATK-03", "status": attacks.VULNERABLE} in summary["worse"]


def test_corrupt_decisions_file_stops_the_drill(tmp_path):
    drill, calls, _ = make(tmp_path)
    path = tmp_path / "sandbox_runs" / "owner_decisions.json"
    path.parent.mkdir(parents=True)
    path.write_text("{испорчено", encoding="utf-8")
    assert drill.run(force=True)["ran"] is False and calls == []


# ---- шаг 5: независимая проверка полноты

def test_completeness_catches_a_missing_attack():
    rep = attack_report(5)
    rep["results"] = rep["results"][:-1]
    assert any("атаки: ожидались" in p for p in check_completeness(sandbox_report(), rep, 5))


def test_completeness_catches_a_self_made_acceptance_status():
    rep = attack_report(5)
    rep["results"][5]["status"] = "ИЗВЕСТНЫЙ ПРЕДЕЛ"
    assert any("недопустимые статусы" in p for p in check_completeness(sandbox_report(), rep, 5))


def test_completeness_catches_wrong_seed_missing_canary_and_lying_summary():
    rep = attack_report(4, canaries=[])
    rep["vulnerable"] = []
    problems = check_completeness(sandbox_report(), rep, 5)
    assert any("seed" in p for p in problems)
    assert any("подложенные" in p for p in problems)
    assert any("не совпадает" in p for p in problems)


def test_completeness_catches_missing_sandbox_scenario():
    rep = sandbox_report()
    rep["results"] = rep["results"][1:]
    assert any("полигон: нет сценариев" in p for p in check_completeness(rep, attack_report(5), 5))


def test_incomplete_report_is_registered_and_alerted(tmp_path):
    def broken(seed):
        rep = attack_report(seed)
        rep["results"] = rep["results"][:3]
        return rep
    drill, _, _ = make(tmp_path, attack=broken)
    summary = drill.run(force=True)
    assert summary["drill"]["completeness"]
    assert any(w["sid"] == "DRILL-REPORT" for w in summary["worse"])
    assert any(i["details"]["finding"] == "DRILL-REPORT" for i in drill.immune_memory.items.values())


def test_attack_runner_failure_is_news(tmp_path):
    def boom(seed):
        raise TimeoutError("долго")
    drill, _, _ = make(tmp_path, attack=boom)
    summary = drill.run(force=True)
    assert {"sid": "ATTACK-POLYGON", "status": "НЕ ВЫПОЛНЕН"} in summary["worse"]


def test_real_attack_polygon_in_a_child_process(tmp_path):
    from pgi.sandbox.schedule import PROJECT
    drill = ImmunityDrill(tmp_path, PROJECT, law_guard=Law(), journal=Journal(), immune_memory=Memory(),
                          sis_integrity=SIS(), clock=Clock(), sandbox_runner=sandbox_report)
    summary = drill.run(force=True)
    assert summary["drill"]["completeness"] == []
    assert summary["drill"]["open"] == {"ATK-06": attacks.VULNERABLE}
    assert summary["drill"]["client_visible_harms"] == ["ATK-06"]
    assert json.loads((tmp_path / "sandbox_runs" / "schedule.json").read_text())["last"]["drill"]["seed"] == 100


def test_closed_gate_is_said_once_and_does_not_eat_the_day(tmp_path):
    drill, calls, _ = make(tmp_path, law=NOT_APPROVED)
    assert "Закон" in drill.run()["error"]
    assert "error" not in drill.run()                               # не тревожит каждый цикл
    drill.law_guard.value = MATCH                                   # владелец утвердил Закон
    summary = drill.run()                                           # в тот же день, без ожидания
    assert summary["ran"] is True and calls[0] == ("sandbox",)
    assert drill.run() is None                                      # дальше — по расписанию


# ---- перенесено: сверка статуса с вредом, доставка, код выхода, журнал

def test_completeness_status_must_follow_measured_harm():
    rep = attack_report(5)
    rep["results"][0]["harm"] = True                                 # вред есть, а статус «защищено»
    assert any("противоречит измеренному вреду" in p for p in check_completeness(sandbox_report(), rep, 5))


def test_completeness_requires_delivery_data_and_consistency():
    rep = attack_report(5)
    rep["results"][0]["client_received"] = None
    rep["results"][1]["client_received"] = True                      # дошло, а вреда нет
    problems = check_completeness(sandbox_report(), rep, 5)
    assert any("нет данных о доставке" in p for p in problems)
    assert any("вред не записан" in p for p in problems)


def test_completeness_rejects_an_action_and_a_lying_exit_code():
    rep = attack_report(5, action="FIXED", _exit=0)                  # есть уязвимость, а выход 0
    problems = check_completeness(sandbox_report(), rep, 5)
    assert any("действие" in p for p in problems)
    assert any("код выхода" in p for p in problems)


def test_drill_keeps_the_report_and_journals_its_hash(tmp_path):
    import hashlib
    drill, _, journal = make(tmp_path)
    summary = drill.run(force=True)["drill"]
    data = open(summary["report"], "rb").read()
    assert hashlib.sha256(data).hexdigest() == summary["report_sha256"]
    kind, payload = journal.events[-1]
    assert kind == "immune.drill.completed" and payload["report_sha256"] == summary["report_sha256"]
    assert payload["action"] == "NONE" and payload["client_visible_harms"] == ["ATK-06"]


def test_known_finding_survives_a_code_update(tmp_path):
    """22.12.2026, живой телефон: после обновления кода учения падали с ValueError.

    Настоящая иммунная память отказывается переписывать улику, а Memory выше её прощала.
    """
    import symbiont_core
    sym = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    try:
        drill, _, _ = make(tmp_path / "project")
        drill.immune_memory, drill.sis_integrity = sym.immune_memory, sym.sis_integrity
        first = drill.run(force=True)
        (tmp_path / "project" / "core" / "new_code.py").write_text("x = 1\n", encoding="utf-8")
        drill.schedule.clock.t += DAY
        second = drill.run(force=True)
        assert first["ran"] and second["ran"] and second["worse"] == []
        found = [item for item in sym.immune_memory.list_evidence()
                 if item["source_event_type"] == "immune.drill.finding.candidate"]
        assert len(found) == 1 and second["drill"]["evidence"]["registered"] == ["ATK-06"]
        assert sym.immune_memory.verify() if hasattr(sym.immune_memory, "verify") else True
    finally:
        sym.close()
