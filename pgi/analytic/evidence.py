"""Evidence correlation for PGI v1.2.

This module correlates caller-supplied, normalized evidence records. It does not
fetch or mutate Symbiont records and does not infer source independence.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
from typing import Any, Iterable


VALID_POLARITIES = {"SUPPORTS", "REFUTES", "NEUTRAL"}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    source: str
    claim_key: str
    polarity: str
    observed_at: str
    provenance: dict
    content_hash: str | None = None
    independence_group: str | None = None
    source_version: str | None = None
    freshness: str = "UNKNOWN"

    @classmethod
    def from_mapping(cls, raw: dict) -> "EvidenceRecord":
        if not isinstance(raw, dict):
            raise TypeError("evidence record must be a mapping")
        required = ("evidence_id", "source", "claim_key", "polarity", "observed_at", "provenance")
        missing = [key for key in required if key not in raw or raw[key] in (None, "")]
        if missing:
            raise ValueError("missing required evidence fields: " + ", ".join(missing))
        polarity = str(raw["polarity"]).upper()
        if polarity not in VALID_POLARITIES:
            raise ValueError(f"invalid polarity: {polarity}")
        if not isinstance(raw["provenance"], dict):
            raise TypeError("provenance must be a mapping")
        return cls(
            evidence_id=str(raw["evidence_id"]), source=str(raw["source"]),
            claim_key=str(raw["claim_key"]), polarity=polarity,
            observed_at=str(raw["observed_at"]), provenance=dict(raw["provenance"]),
            content_hash=(str(raw["content_hash"]) if raw.get("content_hash") else None),
            independence_group=(str(raw["independence_group"]) if raw.get("independence_group") else None),
            source_version=(str(raw["source_version"]) if raw.get("source_version") else None),
            freshness=str(raw.get("freshness", "UNKNOWN")).upper(),
        )

    def fingerprint(self) -> str:
        body = asdict(self)
        body.pop("evidence_id", None)
        return sha256(_canonical(body).encode("utf-8")).hexdigest()


class PGIEvidenceCorrelator:
    VERSION = "PGI-EVIDENCE-CORRELATOR/1.2"

    def correlate(self, records: Iterable[dict]) -> dict:
        parsed = [EvidenceRecord.from_mapping(item) for item in records]
        ids = [item.evidence_id for item in parsed]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate evidence_id values are not allowed")

        unique = {}
        duplicates = []
        for item in parsed:
            fingerprint = item.fingerprint()
            if fingerprint in unique:
                duplicates.append({"evidence_id": item.evidence_id,
                                   "duplicate_of": unique[fingerprint].evidence_id,
                                   "fingerprint": fingerprint})
            else:
                unique[fingerprint] = item

        groups = defaultdict(list)
        for item in unique.values():
            groups[item.claim_key].append(item)

        claims = {}
        for claim_key, items in sorted(groups.items()):
            supporting = [x for x in items if x.polarity == "SUPPORTS"]
            refuting = [x for x in items if x.polarity == "REFUTES"]
            sources = sorted({x.source for x in items})
            declared_groups = sorted({x.independence_group for x in items if x.independence_group})
            if supporting and refuting:
                status = "CONFLICT"
            elif len(items) == 1:
                status = "SINGLE_SOURCE"
            elif len(sources) > 1 and len(declared_groups) > 1:
                status = "CORROBORATED_BY_DECLARED_GROUPS"
            elif len(sources) > 1:
                status = "MULTI_SOURCE_INDEPENDENCE_UNVERIFIED"
            else:
                status = "REPEATED_SOURCE_ONLY"
            claims[claim_key] = {
                "status": status,
                "evidence_count": len(items),
                "supporting_count": len(supporting),
                "refuting_count": len(refuting),
                "sources": sources,
                "declared_independence_groups": declared_groups,
                "independence_verified_by_pgi": False,
                "evidence": [asdict(x) for x in items],
            }

        return {
            "schema": "PGI-EVIDENCE-CORRELATION/1",
            "version": self.VERSION,
            "status": "AVAILABLE" if parsed else "UNKNOWN",
            "input_count": len(parsed),
            "unique_evidence_count": len(unique),
            "duplicate_count": len(duplicates),
            "duplicates": duplicates,
            "claims": claims,
            "limitations": [
                "Records are caller-supplied; this correlator does not read Symbiont stores.",
                "Different source names do not prove independent origin.",
                "Independence groups are declarations, not independently verified facts.",
                "Correlation status does not promote a hypothesis to FACT.",
                "Freshness is reported as supplied and is not inferred from timestamps.",
            ],
            "action": "NONE",
            "execution_permitted": False,
        }
