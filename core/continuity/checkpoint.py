"""IH-03: signed, cross-component continuity checkpoints.

A checkpoint binds verified component heads into one owner-identity-signed
record. It does not itself provide an independent rollback anchor: callers
must compare it with a checkpoint authenticated by an independently operated
witness/quorum before treating freshness as externally confirmed.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Mapping

CHECKPOINT_SCHEMA = "IH03-CHECKPOINT/1"
GENESIS_HASH = "0" * 64
REQUIRED_COMPONENTS = frozenset({
    "event_journal", "continuity_ledger", "memory_integrity", "witness_registry",
})


class CheckpointError(ValueError):
    """Invalid checkpoint data or unsupported operation."""


class CheckpointIntegrityError(CheckpointError):
    """Checkpoint signature or component binding is invalid."""


class CheckpointRollbackError(CheckpointIntegrityError):
    """Local checkpoint is older than an independently trusted anchor."""


class CheckpointForkError(CheckpointIntegrityError):
    """Two different checkpoints claim the same epoch."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _is_hash(value: Any, *, allow_genesis: bool = False) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and re.fullmatch(r"[0-9a-f]{64}", value) is not None
            and (allow_genesis or value != GENESIS_HASH))


@dataclass(frozen=True)
class ComponentHead:
    """Verified sequence and digest for one protected subsystem."""
    sequence: int
    head_hash: str

    def __post_init__(self) -> None:
        if not isinstance(self.sequence, int) or isinstance(self.sequence, bool) or self.sequence < 0:
            raise CheckpointError("component sequence must be a non-negative integer")
        if not _is_hash(self.head_hash, allow_genesis=True):
            raise CheckpointError("component head_hash must be a lowercase SHA-256 digest")
        if self.sequence == 0 and self.head_hash != GENESIS_HASH:
            raise CheckpointError("empty component must use the genesis hash")
        if self.sequence > 0 and self.head_hash == GENESIS_HASH:
            raise CheckpointError("non-empty component cannot use the genesis hash")

    def as_dict(self) -> dict[str, Any]:
        return {"sequence": self.sequence, "head_hash": self.head_hash}

    @classmethod
    def from_value(cls, value: Any) -> "ComponentHead":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise CheckpointError("component head must be a ComponentHead or mapping")
        return cls(sequence=value.get("sequence"), head_hash=value.get("head_hash"))


@dataclass(frozen=True)
class ContinuityCheckpoint:
    """One signed snapshot binding all required component heads."""
    symbiont_id: str
    epoch: int
    previous_checkpoint_hash: str | None
    components: Mapping[str, ComponentHead]
    network_policy_epoch: int
    network_policy_hash: str
    created_at: int
    checkpoint_id: str
    signer_id: str
    signature: str
    schema: str = CHECKPOINT_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != CHECKPOINT_SCHEMA:
            raise CheckpointError("unsupported checkpoint schema")
        if not isinstance(self.symbiont_id, str) or not self.symbiont_id.strip():
            raise CheckpointError("symbiont_id is required")
        for field_name, value in (("epoch", self.epoch), ("network_policy_epoch", self.network_policy_epoch), ("created_at", self.created_at)):
            minimum = 1 if field_name == "epoch" else 0
            if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
                raise CheckpointError(f"invalid {field_name}")
        if self.previous_checkpoint_hash is not None and not _is_hash(self.previous_checkpoint_hash):
            raise CheckpointError("invalid previous checkpoint hash")
        if self.epoch == 1 and self.previous_checkpoint_hash is not None:
            raise CheckpointError("genesis checkpoint cannot have a predecessor")
        if self.epoch > 1 and self.previous_checkpoint_hash is None:
            raise CheckpointError("non-genesis checkpoint requires a predecessor")
        if not _is_hash(self.network_policy_hash, allow_genesis=True):
            raise CheckpointError("invalid network policy hash")
        if not isinstance(self.checkpoint_id, str) or not self.checkpoint_id.strip():
            raise CheckpointError("checkpoint_id is required")
        if not isinstance(self.signer_id, str) or not self.signer_id.strip():
            raise CheckpointError("signer_id is required")
        if not isinstance(self.signature, str) or not self.signature.strip():
            raise CheckpointError("signature is required")
        if not isinstance(self.components, Mapping) or set(self.components) != REQUIRED_COMPONENTS:
            raise CheckpointError("component set must contain exactly the four required components")
        normalized = {name: ComponentHead.from_value(head) for name, head in self.components.items()}
        object.__setattr__(self, "components", normalized)

    def unsigned_payload(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "symbiont_id": self.symbiont_id,
            "epoch": self.epoch,
            "previous_checkpoint_hash": self.previous_checkpoint_hash,
            "components": {name: self.components[name].as_dict() for name in sorted(self.components)},
            "network_policy_epoch": self.network_policy_epoch,
            "network_policy_hash": self.network_policy_hash,
            "created_at": self.created_at,
            "checkpoint_id": self.checkpoint_id,
            "signer_id": self.signer_id,
        }

    def signing_bytes(self) -> bytes:
        return _canonical(self.unsigned_payload())

    def digest(self) -> str:
        return hashlib.sha256(self.signing_bytes()).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        return dict(self.unsigned_payload(), signature=self.signature)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ContinuityCheckpoint":
        if not isinstance(data, Mapping):
            raise CheckpointError("checkpoint must be a mapping")
        return cls(
            schema=data.get("schema", ""), symbiont_id=data.get("symbiont_id", ""),
            epoch=data.get("epoch"), previous_checkpoint_hash=data.get("previous_checkpoint_hash"),
            components=data.get("components", {}), network_policy_epoch=data.get("network_policy_epoch"),
            network_policy_hash=data.get("network_policy_hash", ""), created_at=data.get("created_at"),
            checkpoint_id=data.get("checkpoint_id", ""), signer_id=data.get("signer_id", ""),
            signature=data.get("signature", ""),
        )


def create_checkpoint(*, signer: Any, components: Mapping[str, Any], epoch: int,
                      previous_checkpoint_hash: str | None, network_policy_epoch: int,
                      network_policy_hash: str, created_at: int | None = None,
                      checkpoint_id: str | None = None) -> ContinuityCheckpoint:
    """Create a checkpoint signed by the stable TSK root identity.

    Component heads must be collected only after each subsystem's own
    integrity verification succeeds. This function validates shape, not the
    truth of caller-supplied component state.
    """
    signer_id = signer.node_id()
    normalized = {name: ComponentHead.from_value(value) for name, value in components.items()}
    unsigned = {
        "schema": CHECKPOINT_SCHEMA, "symbiont_id": signer_id, "epoch": epoch,
        "previous_checkpoint_hash": previous_checkpoint_hash,
        "components": {name: normalized[name].as_dict() for name in sorted(normalized)},
        "network_policy_epoch": network_policy_epoch, "network_policy_hash": network_policy_hash,
        "created_at": int(time.time()) if created_at is None else created_at,
        "checkpoint_id": checkpoint_id or ("cp-" + uuid.uuid4().hex), "signer_id": signer_id,
    }
    signature = signer.sign(_canonical(unsigned))
    return ContinuityCheckpoint(
        **{key: value for key, value in unsigned.items() if key != "components"},
        components=normalized, signature=signature,
    )


def verify_checkpoint(checkpoint: ContinuityCheckpoint | Mapping[str, Any], verifier: Any) -> bool:
    """Verify the owner-root signature and signer identity."""
    if not isinstance(checkpoint, ContinuityCheckpoint):
        checkpoint = ContinuityCheckpoint.from_dict(checkpoint)
    if verifier.node_id() != checkpoint.signer_id or checkpoint.symbiont_id != checkpoint.signer_id:
        raise CheckpointIntegrityError("checkpoint signer does not match Symbiont root identity")
    if not verifier.verify(checkpoint.signing_bytes(), checkpoint.signature):
        raise CheckpointIntegrityError("checkpoint signature invalid")
    return True


def compare_component_heads(checkpoint: ContinuityCheckpoint, current_components: Mapping[str, Any]) -> dict[str, Any]:
    """Compare a checkpoint's captured heads with freshly verified local heads."""
    normalized = {name: ComponentHead.from_value(value) for name, value in current_components.items()}
    if set(normalized) != REQUIRED_COMPONENTS:
        raise CheckpointError("current component set does not match checkpoint schema")
    mismatches = {
        name: {"checkpoint": checkpoint.components[name].as_dict(), "current": normalized[name].as_dict()}
        for name in sorted(REQUIRED_COMPONENTS) if checkpoint.components[name] != normalized[name]
    }
    return {"match": not mismatches, "mismatches": mismatches}


def compare_with_trusted_anchor(checkpoint: ContinuityCheckpoint, trusted_anchor: Mapping[str, Any]) -> str:
    """Compare against an independently authenticated anchor.

    The caller MUST authenticate `trusted_anchor` (e.g. verify independent
    witness attestations and quorum) before passing it here. A plain local
    JSON object is not an independent trust anchor.
    """
    if not isinstance(trusted_anchor, Mapping):
        raise CheckpointError("trusted anchor must be an authenticated mapping")
    if trusted_anchor.get("symbiont_id") != checkpoint.symbiont_id:
        raise CheckpointIntegrityError("trusted anchor belongs to another Symbiont")
    epoch = trusted_anchor.get("epoch")
    anchor_hash = trusted_anchor.get("checkpoint_hash")
    if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 1:
        raise CheckpointError("trusted anchor epoch is invalid")
    if not _is_hash(anchor_hash):
        raise CheckpointError("trusted anchor checkpoint hash is invalid")
    if checkpoint.epoch < epoch:
        raise CheckpointRollbackError("local checkpoint is older than independent anchor")
    if checkpoint.epoch > epoch:
        return "LOCAL_AHEAD_UNANCHORED"
    if checkpoint.digest() != anchor_hash:
        raise CheckpointForkError("checkpoint fork: same epoch has a different digest")
    return "MATCH"


def verify_checkpoint_successor(
    previous: ContinuityCheckpoint | Mapping[str, Any],
    current: ContinuityCheckpoint | Mapping[str, Any],
    verifier: Any,
) -> bool:
    """Verify two consecutive checkpoints from the same stable TSK identity."""
    if not isinstance(previous, ContinuityCheckpoint):
        previous = ContinuityCheckpoint.from_dict(previous)
    if not isinstance(current, ContinuityCheckpoint):
        current = ContinuityCheckpoint.from_dict(current)
    verify_checkpoint(previous, verifier)
    verify_checkpoint(current, verifier)
    if previous.symbiont_id != current.symbiont_id:
        raise CheckpointIntegrityError("checkpoint chain changes Symbiont identity")
    if current.epoch != previous.epoch + 1:
        raise CheckpointIntegrityError("checkpoint epoch is not consecutive")
    if current.previous_checkpoint_hash != previous.digest():
        raise CheckpointIntegrityError("checkpoint predecessor hash mismatch")
    if current.created_at < previous.created_at:
        raise CheckpointIntegrityError("checkpoint timestamp moved backwards")
    return True
