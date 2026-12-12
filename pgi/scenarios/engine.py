"""Deterministic, evidence-linked scenario evaluation. No probabilities or actions."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from enum import Enum
from hashlib import sha256
import json
from typing import Iterable

class EvidenceKind(str, Enum):
    OBSERVED_FACT = "OBSERVED_FACT"
    HYPOTHESIS = "HYPOTHESIS"
    FORECAST = "FORECAST"
    UNKNOWN = "UNKNOWN"

class Assessment(str, Enum):
    SUPPORTED = "SUPPORTED"
    CONDITIONAL = "CONDITIONAL"
    UNKNOWN = "UNKNOWN"
    CONTRADICTED = "CONTRADICTED"

@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    kind: EvidenceKind
    statement: str
    source_ref: str
    source_version: str
    content_hash: str

@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    title: str
    horizon: str
    assumptions: tuple[str, ...]
    expected_signals: tuple[str, ...]
    potential_consequences: tuple[str, ...]
    evidence_ids: tuple[str, ...]

@dataclass(frozen=True)
class ScenarioResult:
    scenario_id: str
    assessment: Assessment
    reasons: tuple[str, ...]
    missing_evidence: tuple[str, ...]
    contradictory_evidence: tuple[str, ...]

class ScenarioEngine:
    """Evaluates traceability and evidence sufficiency, not likelihood."""
    def __init__(self, evidence: Iterable[Evidence]):
        self.evidence = {e.evidence_id: e for e in evidence}
        if len(self.evidence) != len(list(self.evidence.values())):
            raise ValueError("duplicate evidence id")

    def evaluate(self, scenario: Scenario) -> ScenarioResult:
        reasons: list[str] = []
        missing: list[str] = []
        contradictions: list[str] = []
        linked = []
        for eid in scenario.evidence_ids:
            item = self.evidence.get(eid)
            if item is None:
                missing.append(eid)
                continue
            linked.append(item)
            if not item.source_ref or not item.source_version or not item.content_hash:
                missing.append(eid + ":incomplete_provenance")
            if item.kind == EvidenceKind.UNKNOWN:
                missing.append(eid + ":unknown")
            elif item.kind == EvidenceKind.HYPOTHESIS:
                reasons.append(f"{eid}: гипотеза, не подтверждённый факт")
            elif item.kind == EvidenceKind.FORECAST:
                reasons.append(f"{eid}: прогноз, не подтверждённый факт")
        observed = [e for e in linked if e.kind == EvidenceKind.OBSERVED_FACT]
        if not scenario.evidence_ids:
            assessment = Assessment.UNKNOWN
            reasons.append("Сценарий не связан с evidence")
        elif missing:
            assessment = Assessment.UNKNOWN
            reasons.append("Недостаточно данных или неполная provenance")
        elif observed and not contradictions:
            assessment = Assessment.SUPPORTED if len(observed) >= len(linked) else Assessment.CONDITIONAL
            reasons.append("Оценка отражает тип и полноту evidence, а не вероятность сценария")
        else:
            assessment = Assessment.CONDITIONAL
            reasons.append("Сценарий опирается на гипотезы/прогнозы; требуется проверка")
        return ScenarioResult(scenario.scenario_id, assessment, tuple(reasons), tuple(missing), tuple(contradictions))

    @staticmethod
    def report(results: Iterable[ScenarioResult]) -> dict:
        rows = [asdict(r) for r in results]
        for row in rows:
            row["assessment"] = row["assessment"].value
        payload = {"schema": "pgi.scenario-report.v1", "probabilities": None,
                   "decision_authority": "OWNER", "results": rows}
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        payload["sha256"] = sha256(canonical.encode()).hexdigest()
        return payload
