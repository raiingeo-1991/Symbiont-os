"""Иммунная память участвует во всём: помнит выводы и решения, знает, чем кончилось подозрение, и узнаёт повтор."""
import hashlib
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "active_immunity"))

from core import law  # noqa: E402
from core.adaptive_immunity import seen_before  # noqa: E402
from core.provenance import OWNER, run_as  # noqa: E402
from core.sss import evidence_domains  # noqa: E402
from core.sss.immune_memory import Suspicions  # noqa: E402
from fault_drill import FaultDrill  # noqa: E402
from immune_cycle import ImmuneCycle  # noqa: E402
from mutation_drill import MutationDrill  # noqa: E402
from p2p_drill import P2PDrill  # noqa: E402
from pgi.contracts import ImmuneChainProbe  # noqa: E402
from pgi.sandbox import attacks, borders  # noqa: E402
from pgi.sandbox.drill import ImmunityDrill, OwnerDecisions  # noqa: E402
from ui.shell import Shell  # noqa: E402

HASH = hashlib.sha256(b"x").hexdigest()


@pytest.fixture
def world(tmp_path):
    world = borders.make_core(tmp_path)
    yield world
    world.close()


@pytest.fixture
def sim(world):
    return world.sym


def kinds(sim, prefix=""):
    return [(e["evidence_kind"], e["source_event_type"]) for e in sim.immune_memory.list_evidence()
            if e["source_event_type"].startswith(prefix)]


def say(sim, command):
    out = io.StringIO()
    with redirect_stdout(out):
        Shell(sim).execute(command)
    return out.getvalue()


def decide(sim, confirmed):
    [pid] = sim.adaptive_immunity.proposals()
    run_as(OWNER, sim.adaptive_immunity.decide, pid, confirmed=confirmed)
    return pid


def attack(world):
    borders._steal(world)
    world.sym.adaptive_immunity.tick()


def everything_matches(sim):
    check = ImmuneChainProbe(sim.journal, sim.immune_memory, sim.sis_integrity).check()
    return check["status"] == "PASS" and sim.sis_integrity.cross_check(sim.immune_memory)["valid"]


# ============================================================ выводы и решения

def test_the_memory_keeps_what_was_recognised_and_what_the_owner_decided(world, sim):
    attack(world)
    [proposal] = sim.adaptive_immunity.proposals().values()
    pid = decide(sim, True)
    run_as(OWNER, OwnerDecisions(sim.root, sim.journal).accept_risk, "ATK-06", "проверка", confirmed_by_owner=True)
    story = [e["source_event_type"] for e in sim.immune_memory.list_evidence(incident_id=proposal["signature"])]
    assert story == ["immune.pattern.recognized", "immune.antibody.proposed"]
    [verdict] = sim.immune_memory.list_evidence(incident_id=pid)
    assert verdict["details"]["payload"]["status"] == "confirmed"
    [risk] = sim.immune_memory.list_evidence(incident_id="ATK-06")
    assert risk["source_event_type"] == "immune.drill.risk_accepted"
    assert everything_matches(sim)


def test_a_sim_that_lived_on_the_old_version_catches_up_without_an_alarm(tmp_path, monkeypatch):
    new = evidence_domains.EVIDENCE_DOMAINS
    monkeypatch.setattr(evidence_domains, "EVIDENCE_DOMAINS", new[:6])
    world = borders.make_core(tmp_path)
    attack(world)
    decide(world.sym, False)
    assert kinds(world.sym, "immune.") == []
    world.close()
    monkeypatch.setattr(evidence_domains, "EVIDENCE_DOMAINS", new)
    world = borders.make_core(tmp_path)
    try:
        sim = world.sym
        assert [kind for _, kind in kinds(sim, "immune.")] == [
            "immune.pattern.recognized", "immune.antibody.proposed", "immune.antibody.decided"]
        assert everything_matches(sim) and sim.record_pgi_findings()["findings"] == [] and sim.startup_faults() == []
        attack(world)
        assert "Такое уже было 1 раз" in borders._owner_sees(world)
    finally:
        world.close()


def test_a_fact_written_without_a_journal_event_is_not_an_orphan(sim):
    """Учения на отказ пишут immune.drill.completed прямо в иммунную память: для PGI это не потеря."""
    FaultDrill.record({"status": "NO_FINDINGS", "cases": 3, "findings": []}, sim.immune_memory, sim.sis_integrity)
    assert ("fact", "immune.drill.completed") in kinds(sim) and everything_matches(sim)


# ============================================================ повтор

def test_a_repeated_attack_is_told_as_a_repeat(world, sim):
    attack(world)
    assert "Такое уже было" not in borders._owner_sees(world)
    decide(sim, True)
    attack(world)
    told = borders._owner_sees(world)
    assert "Такое уже было 1 раз" in told and "Тогда ты решил: тревога верная." in told
    assert "Тогда ты решил: тревога верная." in say(sim, "immunity атаки")
    decide(sim, False)
    attack(world)
    assert "Такое уже было 2 раза" in (told := borders._owner_sees(world)) and "тревога ложная" in told
    borders._smuggle(world)
    sim.adaptive_immunity.tick()
    assert "Такое уже было" not in borders._owner_sees(world)           # другая атака, и она первая


def test_a_silent_memory_does_not_silence_the_alarm(world, sim, monkeypatch):
    attack(world)
    decide(sim, True)
    borders._owner_sees(world)
    monkeypatch.setattr(sim.immune_memory, "list_evidence", lambda **kwargs: 1 / 0)
    attack(world)
    told = borders._owner_sees(world)
    assert "Атака:" in told and "не знаю: иммунная память не отвечает" in told
    monkeypatch.setattr(sim, "immune_memory", None)
    assert "не отвечает" in say(sim, "immunity атаки")


@pytest.mark.parametrize("times, words", [(1, "1 раз,"), (2, "2 раза,"), (5, "5 раз,"), (12, "12 раз,"), (22, "22 раза,")])
def test_words_for_a_repeat(times, words):
    told = seen_before({"times": times, "last": "2026-12-25T10:00:00+00:00", "verdict": None})
    assert words in told and "25.12.2026" in told and "Решения тогда не было." in told
    assert seen_before(None) == ""


# ============================================================ побег кода модели

def test_an_escape_is_an_ordinary_alarm(world, sim):
    run_as(OWNER, sim.approve_law)
    borders._escape(world)
    sim.adaptive_immunity.tick()
    assert "sandbox-model, пробовал выйти из клетки" in borders._owner_sees(world)
    assert ("fact", "security.cage.refused") in kinds(sim) and ("fact", "immune.antibody.proposed") in kinds(sim)
    assert sim.sar_evaluate()["operational_state"] == "DEGRADED"
    decide(sim, False)
    assert sim.sar_evaluate()["operational_state"] == "NORMAL"


def test_a_quiet_healing_is_not_an_alarm(world, sim):
    borders._by_healing(world, "обычный текст")
    assert "security.cage.refused" not in {e["type"] for e in sim.journal.all_events()}
    assert ("fact", "immunity.heal.prepared") in kinds(sim)


# ============================================================ жизнь подозрения

def note(suspicions, **changed):
    fields = {"source_id": "s", "event_type": "immune.pgi.finding.candidate", "source_hash": HASH, "summary": "расходится",
              "details": {"n": 1}, **changed}
    return suspicions.found("беда", **fields)


def test_a_suspicion_has_an_end_and_a_return(sim):
    suspicions = Suspicions(sim.immune_memory, sim.sis_integrity)
    assert not suspicions.gone("беда", "никто")                         # закрывать нечего
    assert note(suspicions) == "new"
    assert note(suspicions, details={"n": 2}, summary="иначе") == "same"        # подробности изменились, беда та же
    assert set(suspicions.open()) == {"беда"} and suspicions.open("immune.law.") == {}
    assert suspicions.gone("беда", "та же проверка") and not suspicions.gone("беда", "та же проверка")
    assert suspicions.open() == {}
    assert note(suspicions) == "back" and suspicions.gone("беда", "та же проверка") and note(suspicions) == "back"
    story = sim.immune_memory.list_evidence(incident_id="беда")
    assert [e["evidence_kind"] for e in story] == ["suspicion", "conclusion"] * 2 + ["suspicion"]
    assert story[1]["summary"] == "Проверено, больше не находится. расходится" and story[2]["summary"].startswith("Вернулось.")
    assert story[1]["details"] == {"status": "not_found", "checked_by": "та же проверка", "closes": story[0]["evidence_id"]}
    assert everything_matches(sim)
    told = say(sim, "immunity подозрения")
    assert "открыто: 1, снято проверкой: 2" in told and "PGI: части Сима расходятся: 1" in told


def test_no_memory_or_sis_no_suspicions(sim):
    for pair in ((None, sim.sis_integrity), (sim.immune_memory, None)):
        with pytest.raises(RuntimeError):
            Suspicions(*pair)


# ============================================================ закрывает только проверка, которая искала

def drill(sim, statuses, completeness=(), broken=False):
    it = ImmunityDrill(sim.root, law_guard=sim.law, immune_memory=sim.immune_memory, sis_integrity=sim.sis_integrity)
    it._seed, it._completeness = 1, list(completeness)
    it._attack_report = None if statuses is None else {
        "polygon_broken": broken, "results": [{"id": aid, "status": status, "harm_ru": "вред", "seed": 1}
                                              for aid, status in statuses.items()]}
    return it.register(it._findings())


def test_drills_close_what_they_repelled(sim):
    assert drill(sim, {"ATK-11": attacks.VULNERABLE, "ATK-12": attacks.VULNERABLE})["registered"] == ["ATK-11", "ATK-12"]
    safe = {"ATK-11": attacks.PROTECTED, "ATK-12": attacks.PROTECTED}
    assert drill(sim, None)["closed"] == []                             # полигон не выполнился
    assert drill(sim, safe, completeness=["нет сценария"])["closed"] == []
    assert drill(sim, safe, broken=True)["closed"] == []
    # Первый чистый прогон снимает и «отчёт неполный», и «полигон сломан»: теперь это проверено.
    assert sorted(drill(sim, {**safe, "ATK-12": attacks.NOT_RUN})["closed"]) == ["ATK-11", "ATTACK-POLYGON", "DRILL-REPORT"]
    assert drill(sim, safe)["closed"] == ["ATK-12"] and drill(sim, safe)["closed"] == []
    assert drill(sim, {**safe, "ATK-11": attacks.VULNERABLE})["registered"] == ["ATK-11"]
    [back] = Suspicions(sim.immune_memory, sim.sis_integrity).open("immune.drill.finding").values()
    assert back["summary"].startswith("Вернулось.")


def report(contract="a->b", findings=(), counts=None):
    return {"version": "V", "contract": {"contract_id": contract}, "counts": {"PASS": 1} if counts is None else counts,
            "findings": [{"record_id": r, "status": s, "reason": why} for r, s, why in findings]}


def test_pgi_closes_only_a_contract_it_has_checked(sim, monkeypatch):
    now = []
    monkeypatch.setattr(sim, "pgi_chain_reports", lambda: now)
    bad = report(findings=[("m1", "DEVIATION", "LOST")])
    now[:] = [bad]
    assert sim.record_pgi_findings()["recorded"] == 1
    for blind in (report(contract="c->d"), report(counts={}), report(findings=[(None, "UNKNOWN", "SOURCE")]),
                  report(findings=[("m1", "UNKNOWN", "?")]), report(findings=[("x", "UNKNOWN", "CHECK_FAILED")])):
        now[:] = [blind]
        assert sim.record_pgi_findings()["closed"] == 0, blind
    now[:] = [{**bad, "version": "V2"}]                                 # новая версия пробы не спорит со старой записью
    assert sim.record_pgi_findings() == {"recorded": 1, "findings": ["a->b|m1|LOST"], "closed": 0}
    now[:] = [report(findings=[("m2", "UNKNOWN", "?")])]                # о другой записи не знает — эта проверена
    assert sim.record_pgi_findings()["closed"] == 1
    now[:] = [{"version": "V", "contracts": [], "counts": {"a->b": {"PASS": 2}, "c->d": {}}, "findings": []}]
    assert sim._checked_contracts(now) == ({"a->b"}, set())


def test_the_law_closes_a_rule_that_holds_again(sim):
    memory = sim.immune_memory, sim.sis_integrity

    def check(status, evidence="было"):
        return law.record_deviations({"rules": [{"rule_id": "LAW-X-1", "status": status, "evidence": evidence, "article": 1,
                                                 "severity": "high"}]}, *memory)
    assert check(law.DEVIATION) == {"recorded": 1, "closed": 0}
    assert check(law.UNKNOWN)["closed"] == 0
    assert check(law.DEVIATION, "стало иначе") == {"recorded": 1, "closed": 1}      # прежнее ушло, новое открыто
    assert check(law.PASS)["closed"] == 1


def test_a_mutation_the_tests_notice_now_is_closed(sim):
    def run(status, rule=None, tests=3):
        finding = [{"rule_id": rule, "id": "p1", "module": "core/x.py", "line": 5, "tests_run": tests}] if rule else []
        return MutationDrill.record({"started_at": f"{status}{tests}", "results": [{"id": "p1", "status": status}],
                                     "findings": finding}, sim.immune_memory, sim.sis_integrity)["findings_closed"]
    assert run("uncovered", "RULE-NO-TESTS-FOR-LINE") == 0
    assert run("survived", "RULE-TESTS-MISS-MUTATION") == 1             # тест до строки дошёл, но не заметил
    assert run("survived", "RULE-TESTS-MISS-MUTATION", tests=9) == 0    # раньше здесь учения падали: «конфликт улик»
    assert run("error") == 0 and run("killed") == 1
    assert Suspicions(sim.immune_memory, sim.sis_integrity).open("immune.mutation_drill") == {}


def test_fault_and_network_drills_close_only_their_own(sim):
    memory = sim.immune_memory, sim.sis_integrity
    fault = {"rule_id": "R", "file": "a.json", "fault": "empty"}
    wire = {"rule_id": "R", "scenario": "flood", "severity": "high", "detail": "d"}
    ran = {"status": "NO_FINDINGS", "cases": 2, "findings": []}
    assert FaultDrill.record({**ran, "status": "FINDINGS", "findings": [fault]}, *memory)["findings_closed"] == 0
    assert P2PDrill.record({**ran, "status": "FINDINGS", "findings": [wire], "scenarios": [{"scenario": "flood"}]},
                           *memory)["findings_closed"] == 0
    assert drill(sim, {"ATK-11": attacks.VULNERABLE})["registered"] == ["ATK-11"]
    assert FaultDrill.record({**ran, "status": "UNKNOWN", "cases": 0}, *memory)["findings_closed"] == 0
    assert FaultDrill.record({**ran, "started_at": 1}, *memory)["findings_closed"] == 1
    assert P2PDrill.record({**ran, "scenarios": [{"scenario": "flood", "attack_error": "OSError"}]},
                           *memory)["findings_closed"] == 0
    assert P2PDrill.record({**ran, "scenarios": [{"scenario": "flood"}, {"scenario": "x"}]}, *memory)["findings_closed"] == 1
    assert len(Suspicions(*memory).open()) == 1                         # находка полигона атак осталась


def test_the_code_scan_closes_a_candidate_only_after_a_full_look(sim, tmp_path):
    cycle = ImmuneCycle(ROOT, tmp_path)
    found = {"status": "candidate", "rule_id": "R", "path": "core/x.py", "line": 1, "source_sha256": HASH}

    def scan(findings, complete=True, files=1):
        return cycle.record_scan_report(sim.immune_memory, sim.sis_integrity, {
            "scanner": "S", "scan_complete": complete, "files_scanned": files, "findings": findings})["candidates_closed"]
    assert scan([found]) == 0 and scan([], complete=False) == 0 and scan([], files=2) == 1


def test_the_memory_is_append_only_through_the_whole_life(sim):
    """Закрыть — не стереть: каждая прежняя запись остаётся такой, какой была (Закон, статья 5)."""
    suspicions = Suspicions(sim.immune_memory, sim.sis_integrity)
    note(suspicions)
    before = json.dumps(sim.immune_memory.list_evidence(), sort_keys=True)
    suspicions.gone("беда", "проверка")
    note(suspicions)
    after = sim.immune_memory.list_evidence()
    assert json.dumps(after[:-2], sort_keys=True) == before and sim.immune_memory.verify()[0]
