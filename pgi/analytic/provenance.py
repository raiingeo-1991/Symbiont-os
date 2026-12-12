"""Evidence provenance and integrity checks for PGI v1.3.

Checks caller-supplied payloads against declared SHA-256 digests and compares
current evidence with a caller-supplied baseline manifest. A matching digest
is an integrity consistency check, NOT proof of source authenticity or trust.
No Symbiont store is read or modified.
"""
from __future__ import annotations

from hashlib import sha256
import json
from typing import Any, Iterable


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False, default=str)


def payload_digest(payload: Any) -> str:
    return sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class PGIProvenanceVerifier:
    VERSION = "PGI-PROVENANCE-VERIFIER/1.3"

    def verify_record(self, record: dict) -> dict:
        if not isinstance(record, dict):
            raise TypeError("record must be a mapping")
        required = ("evidence_id", "source", "source_record_id", "payload", "content_hash")
        missing = [key for key in required if key not in record or record[key] in (None, "")]
        if missing:
            return self._result("INSUFFICIENT_INFORMATION", record,
                                errors=["missing required fields: " + ", ".join(missing)])

        computed = payload_digest(record["payload"])
        declared = str(record["content_hash"]).lower()
        if len(declared) != 64 or any(c not in "0123456789abcdef" for c in declared):
            return self._result("INVALID_DIGEST_FORMAT", record, computed=computed,
                                errors=["content_hash must be a 64-character SHA-256 hex digest"])
        if computed != declared:
            return self._result("CONTENT_HASH_MISMATCH", record, computed=computed,
                                errors=["payload does not match declared content_hash"])

        anchor_hash = record.get("anchor_hash")
        anchor_source = record.get("anchor_source")
        if anchor_hash:
            if not isinstance(anchor_hash, str) or len(anchor_hash) != 64:
                return self._result("INVALID_ANCHOR_DIGEST_FORMAT", record,
                                    computed=computed,
                                    errors=["anchor_hash must be a SHA-256 hex digest"])
            if anchor_hash.lower() != declared:
                return self._result("ANCHOR_HASH_MISMATCH", record, computed=computed,
                                    errors=["declared anchor hash differs from content_hash"])
            status = "HASH_AND_DECLARED_ANCHOR_MATCHED"
        else:
            status = "CONTENT_HASH_MATCHED_ANCHOR_UNVERIFIED"

        return self._result(status, record, computed=computed,
                            anchor_source=anchor_source,
                            limitations=["Digest equality does not authenticate the source.",
                                         "A declared anchor is not independently queried or verified."])

    def compare_manifest(self, baseline: Iterable[dict], current: Iterable[dict]) -> dict:
        """Compare evidence IDs and declared digests; baseline trust is not assumed."""
        old = self._index_manifest(baseline, "baseline")
        new = self._index_manifest(current, "current")
        changes = []
        for evidence_id in sorted(set(old) | set(new)):
            if evidence_id not in old:
                status = "NEW"
            elif evidence_id not in new:
                status = "MISSING"
            elif old[evidence_id] != new[evidence_id]:
                status = "CHANGED"
            else:
                status = "UNCHANGED"
            changes.append({"evidence_id": evidence_id, "status": status,
                            "baseline_hash": old.get(evidence_id),
                            "current_hash": new.get(evidence_id)})
        counts = {name: sum(item["status"] == name for item in changes)
                  for name in ("UNCHANGED", "NEW", "MISSING", "CHANGED")}
        return {
            "schema": "PGI-PROVENANCE-MANIFEST-COMPARISON/1",
            "version": self.VERSION,
            "status": "AVAILABLE" if changes else "UNKNOWN",
            "counts": counts,
            "changes": changes,
            "baseline_authenticity": "NOT_VERIFIED",
            "action": "NONE",
            "execution_permitted": False,
            "limitations": [
                "Manifest comparison detects differences only relative to the supplied baseline.",
                "If an attacker can replace both baseline and current data, this comparison cannot detect it.",
                "The verifier does not read EventJournal, SIS Anchor Ledger, or PersistentWitness.",
            ],
        }

    @staticmethod
    def _index_manifest(records: Iterable[dict], label: str) -> dict:
        result = {}
        for item in records:
            if not isinstance(item, dict) or not item.get("evidence_id") or not item.get("content_hash"):
                raise ValueError(f"{label} manifest entries require evidence_id and content_hash")
            evidence_id = str(item["evidence_id"])
            if evidence_id in result:
                raise ValueError(f"duplicate evidence_id in {label} manifest: {evidence_id}")
            result[evidence_id] = str(item["content_hash"]).lower()
        return result

    def _result(self, status: str, record: dict, **extra) -> dict:
        return {
            "schema": "PGI-EVIDENCE-PROVENANCE/1",
            "version": self.VERSION,
            "evidence_id": record.get("evidence_id"),
            "source": record.get("source"),
            "source_record_id": record.get("source_record_id"),
            "status": status,
            "action": "NONE",
            "execution_permitted": False,
            **extra,
        }
