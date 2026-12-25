"""SIS integrity adapter for SSS Immune Memory evidence."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

from core.sss.sis_anchor_ledger import AnchorLedger
from core.sss.sis_witness import Anchor, PersistentWitness, WitnessError


def _derived(anchor_key: bytes, purpose: str) -> bytes:
    purpose = str(purpose).strip()
    if not purpose:
        raise ValueError("purpose is required")
    return hmac.new(anchor_key, b"SIS-DERIVED-KEY/1:" + purpose.encode("utf-8"), hashlib.sha256).digest()


def key_from_file(root: str | Path, purpose: str) -> bytes | None:
    """Тот же ключ, что даёт derive_key, но прямо из файла: для печатей и ловушек, когда сам SIS выключен поломкой."""
    try:
        anchor_key = (Path(root) / "anchor.key").read_bytes()
    except OSError:
        return None
    return _derived(anchor_key, purpose) if len(anchor_key) == 32 else None


class SISIntegrity:
    """Anchor Immune Memory evidence and optionally cross-check a Witness."""

    VERSION = "SIS-SSS-INTEGRITY/1"

    def __init__(
        self,
        root: str | Path,
        witness: PersistentWitness | None = None,
    ):
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)

        self.ledger = AnchorLedger(
            root / "anchors.sqlite3",
            root / "checkpoint.json",
            root / "anchor.key",
        )
        self.witness = witness

    def derive_key(self, purpose: str) -> bytes:
        """A separate key for another SIS-protected record (domain-separated).

        The anchor key itself never leaves the Anchor Ledger; other layers get
        HMAC(anchor_key, purpose), so one purpose cannot forge another's MACs.
        """
        return _derived(self.ledger.key, purpose)

    def _check_witness(self, *, recover_pending: bool = False) -> str:
        if self.witness is None:
            return "DISABLED"

        local = self.ledger.head_anchor()
        current = self.witness.current
        pending = self.witness.pending

        if pending is not None:
            expected, candidate = pending
            if current != expected:
                raise WitnessError("Pending operation has stale expected state")
            if local == candidate:
                if recover_pending:
                    self.witness.commit(candidate)
                    return "RECOVERED_COMMIT"
                return "RECOVERY_REQUIRED"
            if local == expected:
                raise WitnessError(
                    "Pending Witness operation is not reflected in the Ledger; "
                    "refusing further evidence writes"
                )
            raise WitnessError(
                "Pending Witness operation does not match the verified Ledger head"
            )

        result = self.witness.compare_local(local)
        if result != "MATCH":
            raise WitnessError(f"Witness/Ledger mismatch: {result}")
        return result

    def _manifest(self, evidence: dict[str, Any]) -> dict[str, str]:
        """What an anchor records about one Immune Memory evidence record."""
        return {
            "version": self.VERSION,
            "evidence_id": str(evidence["evidence_id"]),
            "source_event_id": str(evidence["source_event_id"]),
            "source_event_type": str(evidence["source_event_type"]),
            "source_event_hash": str(evidence["source_event_hash"]),
            "evidence_kind": str(evidence["evidence_kind"]),
            "incident_id": str(evidence["incident_id"]),
            "memory_record_hash": str(evidence["record_hash"]),
        }

    def cross_check(self, immune_memory) -> dict[str, Any]:
        """Compare every anchor with the Immune Memory record it anchors.

        Immune Memory's own hash chain is unkeyed, so a full rewrite of its
        database can still pass its verify(). The keyed Anchor Ledger is what
        makes such a rewrite visible, but only when the two are compared.
        """
        anchors = {}
        for event_id, summary in self.ledger.entries():
            try:
                anchors[event_id] = json.loads(summary)
            except Exception:
                anchors[event_id] = None
        evidence = {
            str(item["evidence_id"]): item
            for item in immune_memory.list_evidence()
        }
        mismatched = sorted(
            evidence_id for evidence_id, manifest in anchors.items()
            if evidence_id in evidence
            and manifest != self._manifest(evidence[evidence_id])
        )
        anchors_without_evidence = sorted(set(anchors) - set(evidence))
        unanchored_evidence = sorted(set(evidence) - set(anchors))
        return {
            "valid": not (mismatched or anchors_without_evidence or unanchored_evidence),
            "anchors_checked": len(anchors),
            "evidence_checked": len(evidence),
            "mismatched": mismatched,
            "anchors_without_evidence": anchors_without_evidence,
            "unanchored_evidence": unanchored_evidence,
        }

    def anchor_evidence(self, evidence: dict[str, Any]) -> str:
        required = (
            "evidence_id",
            "source_event_id",
            "source_event_type",
            "source_event_hash",
            "evidence_kind",
            "incident_id",
            "record_hash",
        )
        missing = [key for key in required if not evidence.get(key)]
        if missing:
            raise ValueError(
                "Incomplete Immune Memory evidence: " + ", ".join(missing)
            )

        # Anchor provenance and the memory record hash, not raw details.
        manifest = self._manifest(evidence)
        summary = json.dumps(
            manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

        if self.witness is None:
            return self.ledger.append(str(evidence["evidence_id"]), summary)

        self._check_witness(recover_pending=True)
        previous = self.ledger.head_anchor()
        record_hash = self.ledger.append(str(evidence["evidence_id"]), summary)
        candidate = self.ledger.head_anchor()

        # Duplicate delivery does not advance the Ledger. Verify its existing
        # anchor rather than asking Witness to prepare a nonexistent transition.
        if candidate == previous:
            self._check_witness(recover_pending=True)
            return record_hash

        if candidate.sequence != previous.sequence + 1:
            raise WitnessError("Ledger sequence did not advance by exactly one")

        self.witness.prepare(previous, candidate)
        self.witness.commit(candidate)
        self._check_witness()
        return record_hash

    def status(self) -> dict[str, Any]:
        valid, count = self.ledger.verify()
        result: dict[str, Any] = {
            "enabled": True,
            "valid": valid,
            "anchored_records": count,
            "version": self.VERSION,
            "witness_enabled": self.witness is not None,
        }
        if self.witness is not None:
            try:
                state = self._check_witness(recover_pending=False)
                result["witness_state"] = state
                result["witness_valid"] = state == "MATCH"
                if state != "MATCH":
                    result["valid"] = False
                    result["witness_error"] = (
                        "Witness synchronization is not complete"
                    )
            except (WitnessError, OSError, ValueError) as exc:
                result["witness_state"] = "ERROR"
                result["witness_valid"] = False
                result["witness_error"] = f"{type(exc).__name__}: {exc}"
                result["valid"] = False
        return result

    def close(self) -> None:
        self.ledger.close()
