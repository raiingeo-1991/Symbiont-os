"""Read-only cross-layer comparison for PGI v1.5.

Static dependencies, observed runtime interactions, and evidence provenance
remain separate layers. Missing runtime evidence is never treated as proof
that a static dependency does not exist.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Iterable, Mapping
import hashlib
import json


class FindingKind(str, Enum):
    RUNTIME_EDGE_NOT_IN_STATIC = "RUNTIME_EDGE_NOT_IN_STATIC"
    STATIC_EDGE_UNOBSERVED = "STATIC_EDGE_UNOBSERVED"
    OBSERVED_EDGE = "OBSERVED_EDGE"
    PROVENANCE_MISMATCH = "PROVENANCE_MISMATCH"
    MISSING_PROVENANCE = "MISSING_PROVENANCE"
    UNEXPECTED_INTERACTION = "UNEXPECTED_INTERACTION"


class Certainty(str, Enum):
    OBSERVED = "OBSERVED"
    UNOBSERVED = "UNOBSERVED"
    UNKNOWN = "UNKNOWN"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True, order=True)
class Edge:
    source: str
    target: str
    relation: str = "depends_on"

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "Edge":
        return cls(str(value["source"]), str(value["target"]), str(value.get("relation", "depends_on")))


@dataclass(frozen=True)
class RuntimeRecord:
    edge: Edge
    event_id: str
    evidence_ref: str | None = None
    evidence_hash: str | None = None
    source_version: str | None = None
    unexpected: bool = False

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RuntimeRecord":
        edge_value = value.get("edge", value)
        return cls(
            edge=Edge.from_mapping(edge_value),
            event_id=str(value["event_id"]),
            evidence_ref=value.get("evidence_ref"),
            evidence_hash=value.get("evidence_hash"),
            source_version=value.get("source_version"),
            unexpected=bool(value.get("unexpected", False)),
        )


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_ref: str
    evidence_hash: str
    source_version: str | None = None
    anchor_hash: str | None = None
    anchored: bool | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "EvidenceRecord":
        return cls(
            evidence_ref=str(value["evidence_ref"]),
            evidence_hash=str(value["evidence_hash"]),
            source_version=value.get("source_version"),
            anchor_hash=value.get("anchor_hash"),
            anchored=value.get("anchored"),
        )


@dataclass(frozen=True)
class Finding:
    kind: FindingKind
    certainty: Certainty
    edge: Edge | None = None
    event_id: str | None = None
    evidence_ref: str | None = None
    detail: str = ""


@dataclass
class AnalysisReport:
    static_graph_status: str
    runtime_graph_status: str
    findings: list[Finding] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)
    manifest_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "pgi.cross-layer-report.v1",
            "static_graph_status": self.static_graph_status,
            "runtime_graph_status": self.runtime_graph_status,
            "summary": dict(sorted(self.summary.items())),
            "findings": [
                {
                    "kind": f.kind.value,
                    "certainty": f.certainty.value,
                    "edge": asdict(f.edge) if f.edge else None,
                    "event_id": f.event_id,
                    "evidence_ref": f.evidence_ref,
                    "detail": f.detail,
                }
                for f in self.findings
            ],
            "manifest_sha256": self.manifest_sha256,
            "limitations": [
                "Static and runtime graphs are independent evidence layers.",
                "An unobserved runtime edge does not prove a dependency is absent.",
                "This report does not modify source, SIS, permissions, or trust roots.",
            ],
        }


class CrossLayerAnalyzer:
    """Compare supplied snapshots; performs no project scanning or mutation."""

    def analyze(
        self,
        static_edges: Iterable[Mapping[str, Any] | Edge] | None,
        runtime_records: Iterable[Mapping[str, Any] | RuntimeRecord] | None,
        evidence_records: Iterable[Mapping[str, Any] | EvidenceRecord] | None,
        *,
        expected_source_version: str | None = None,
    ) -> AnalysisReport:
        static_known = static_edges is not None
        runtime_known = runtime_records is not None
        evidence_known = evidence_records is not None
        static = {e if isinstance(e, Edge) else Edge.from_mapping(e) for e in (static_edges or [])}
        runtime = [r if isinstance(r, RuntimeRecord) else RuntimeRecord.from_mapping(r) for r in (runtime_records or [])]
        evidence = [e if isinstance(e, EvidenceRecord) else EvidenceRecord.from_mapping(e) for e in (evidence_records or [])]
        evidence_by_ref = {e.evidence_ref: e for e in evidence}
        findings: list[Finding] = []

        runtime_edges = {r.edge for r in runtime}
        if static_known and runtime_known:
            for edge in sorted(runtime_edges - static):
                findings.append(Finding(FindingKind.RUNTIME_EDGE_NOT_IN_STATIC, Certainty.REVIEW_REQUIRED, edge=edge,
                                        detail="Observed runtime edge is absent from the supplied static snapshot; inspect coverage and provenance."))
            for edge in sorted(static - runtime_edges):
                findings.append(Finding(FindingKind.STATIC_EDGE_UNOBSERVED, Certainty.UNOBSERVED, edge=edge,
                                        detail="No matching runtime event in this observation window; this is not evidence of absence."))
            for edge in sorted(static & runtime_edges):
                findings.append(Finding(FindingKind.OBSERVED_EDGE, Certainty.OBSERVED, edge=edge,
                                        detail="The edge appears in both supplied snapshots."))
        elif static_known:
            for edge in sorted(static):
                findings.append(Finding(FindingKind.STATIC_EDGE_UNOBSERVED, Certainty.UNKNOWN, edge=edge,
                                        detail="Runtime layer was not supplied; observation status is unknown."))
        elif runtime_known:
            for edge in sorted(runtime_edges):
                findings.append(Finding(FindingKind.RUNTIME_EDGE_NOT_IN_STATIC, Certainty.UNKNOWN, edge=edge,
                                        detail="Static layer was not supplied; no static comparison is possible."))

        for record in runtime:
            if record.unexpected:
                findings.append(Finding(FindingKind.UNEXPECTED_INTERACTION, Certainty.REVIEW_REQUIRED,
                                        edge=record.edge, event_id=record.event_id, evidence_ref=record.evidence_ref,
                                        detail="Runtime record is explicitly marked unexpected by its source."))
            if not record.evidence_ref:
                findings.append(Finding(FindingKind.MISSING_PROVENANCE, Certainty.UNKNOWN, edge=record.edge,
                                        event_id=record.event_id,
                                        detail="Runtime record has no evidence reference."))
                continue
            evidence_item = evidence_by_ref.get(record.evidence_ref)
            if evidence_item is None:
                findings.append(Finding(FindingKind.MISSING_PROVENANCE, Certainty.UNKNOWN, edge=record.edge,
                                        event_id=record.event_id, evidence_ref=record.evidence_ref,
                                        detail="Referenced evidence record was not supplied."))
                continue
            mismatch_reasons = []
            if record.evidence_hash and record.evidence_hash != evidence_item.evidence_hash:
                mismatch_reasons.append("evidence hash differs")
            if record.source_version and evidence_item.source_version and record.source_version != evidence_item.source_version:
                mismatch_reasons.append("source version differs")
            if expected_source_version and evidence_item.source_version and evidence_item.source_version != expected_source_version:
                mismatch_reasons.append("evidence source version differs from expected version")
            if evidence_item.anchor_hash and evidence_item.anchor_hash != evidence_item.evidence_hash:
                mismatch_reasons.append("anchor hash differs from evidence hash")
            if evidence_item.anchored is False:
                mismatch_reasons.append("evidence explicitly marked unanchored")
            if mismatch_reasons:
                findings.append(Finding(FindingKind.PROVENANCE_MISMATCH, Certainty.REVIEW_REQUIRED,
                                        edge=record.edge, event_id=record.event_id,
                                        evidence_ref=record.evidence_ref,
                                        detail="; ".join(mismatch_reasons)))

        findings.sort(key=lambda f: (f.kind.value, f.edge or Edge("", ""), f.event_id or "", f.evidence_ref or ""))
        counts: dict[str, int] = {}
        for finding in findings:
            counts[finding.kind.value] = counts.get(finding.kind.value, 0) + 1
        report = AnalysisReport(
            static_graph_status="AVAILABLE" if static_known else "UNKNOWN",
            runtime_graph_status=("OBSERVED_SUBGRAPH" if runtime else "EMPTY_OBSERVATION") if runtime_known else "UNKNOWN",
            findings=findings,
            summary=counts,
        )
        canonical = json.dumps(report.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        report.manifest_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return report
