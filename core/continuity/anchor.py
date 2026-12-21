"""IH-03 independent checkpoint anchoring and quorum verification.

This module verifies signed attestations supplied by an external transport. It
contains no network client and never grants witnesses authority over a personal
Core. The caller must obtain attestations from independently operated witnesses.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.sss.witness_protocol import (
    Attestation, WitnessKeyRecord, WitnessProtocolError, verify_attestation,
)
from .checkpoint import (
    ContinuityCheckpoint, CheckpointError, CheckpointForkError,
    CheckpointRollbackError, GENESIS_HASH,
)

ANCHOR_SCOPE = "continuity.checkpoint"
ANCHOR_EVENT_TYPE = "CONTINUITY_CHECKPOINT"


class AnchorError(CheckpointError):
    """Independent anchor evidence is missing, invalid, or insufficient."""


class WitnessUnavailableError(AnchorError):
    """No independently authenticated quorum is available."""


@dataclass(frozen=True)
class AnchorPolicy:
    network_id: str
    policy_epoch: int
    policy_hash: str
    quorum: int
    eligible_witness_ids: frozenset[str]

    def __post_init__(self) -> None:
        if not isinstance(self.network_id, str) or not self.network_id.strip():
            raise AnchorError("network_id is required")
        if not isinstance(self.policy_epoch, int) or isinstance(self.policy_epoch, bool) or self.policy_epoch < 0:
            raise AnchorError("invalid policy_epoch")
        if not isinstance(self.policy_hash, str) or len(self.policy_hash) != 64 or any(c not in "0123456789abcdef" for c in self.policy_hash):
            raise AnchorError("invalid policy_hash")
        if not isinstance(self.quorum, int) or isinstance(self.quorum, bool) or self.quorum < 1:
            raise AnchorError("quorum must be a positive integer")
        if not isinstance(self.eligible_witness_ids, frozenset) or len(self.eligible_witness_ids) < self.quorum:
            raise AnchorError("eligible witness set is smaller than quorum")
        if any(not isinstance(item, str) or not item.strip() for item in self.eligible_witness_ids):
            raise AnchorError("invalid eligible witness identity")


@dataclass(frozen=True)
class TrustedCheckpointAnchor:
    network_id: str
    symbiont_id: str
    epoch: int
    checkpoint_hash: str
    previous_checkpoint_hash: str | None
    policy_epoch: int
    policy_hash: str
    witness_ids: tuple[str, ...]

    def as_trusted_mapping(self) -> dict[str, Any]:
        """Mapping accepted by checkpoint.compare_with_trusted_anchor.

        Only construct this value through verify_checkpoint_attestations; do not
        deserialize it from local storage and treat it as authenticated.
        """
        return {
            "network_id": self.network_id,
            "symbiont_id": self.symbiont_id,
            "epoch": self.epoch,
            "checkpoint_hash": self.checkpoint_hash,
            "previous_checkpoint_hash": self.previous_checkpoint_hash,
            "policy_epoch": self.policy_epoch,
            "policy_hash": self.policy_hash,
            "witness_ids": list(self.witness_ids),
        }


def verify_checkpoint_attestations(
    checkpoint: ContinuityCheckpoint,
    attestations: Sequence[Attestation],
    registry: Mapping[object, WitnessKeyRecord],
    policy: AnchorPolicy,
    *,
    now: int | None = None,
) -> TrustedCheckpointAnchor:
    """Authenticate a checkpoint using distinct policy-eligible witnesses.

    All accepted attestations must bind the same checkpoint digest, subject,
    network, epoch, predecessor, event and scope. Duplicate witnesses never
    increase quorum. Any malformed/invalid submitted attestation fails closed.
    """
    if not isinstance(checkpoint, ContinuityCheckpoint):
        raise AnchorError("expected a validated ContinuityCheckpoint")
    if checkpoint.network_policy_epoch != policy.policy_epoch or checkpoint.network_policy_hash != policy.policy_hash:
        raise AnchorError("checkpoint network policy does not match anchor policy")
    if not isinstance(attestations, Sequence) or isinstance(attestations, (str, bytes)):
        raise AnchorError("attestations must be a sequence")
    if not attestations:
        raise WitnessUnavailableError("independent witness attestations are unavailable")

    digest = checkpoint.digest()
    predecessor = checkpoint.previous_checkpoint_hash or GENESIS_HASH
    accepted: set[str] = set()
    for attestation in attestations:
        if not isinstance(attestation, Attestation):
            raise AnchorError("invalid attestation object")
        if attestation.witness_id not in policy.eligible_witness_ids:
            raise AnchorError("attestation came from a witness outside the active policy")
        if attestation.event_type != ANCHOR_EVENT_TYPE or attestation.scope != ANCHOR_SCOPE:
            raise AnchorError("attestation is not a checkpoint anchor statement")
        if attestation.sequence != checkpoint.epoch or attestation.previous_hash != predecessor:
            raise AnchorError("attestation checkpoint epoch or predecessor mismatch")
        if attestation.verdict != "ACCEPT":
            raise AnchorError("a witness rejected the checkpoint")
        try:
            verify_attestation(
                attestation, registry,
                expected_network_id=policy.network_id,
                expected_subject_symbiont_id=checkpoint.symbiont_id,
                expected_event_id=checkpoint.checkpoint_id,
                expected_evidence_digest=digest,
                now=now,
            )
        except WitnessProtocolError as exc:
            raise AnchorError("witness attestation verification failed") from exc
        if attestation.witness_id in accepted:
            raise AnchorError("duplicate witness cannot count twice toward quorum")
        accepted.add(attestation.witness_id)

    if len(accepted) < policy.quorum:
        raise WitnessUnavailableError("independent witness quorum was not reached")
    return TrustedCheckpointAnchor(
        network_id=policy.network_id,
        symbiont_id=checkpoint.symbiont_id,
        epoch=checkpoint.epoch,
        checkpoint_hash=digest,
        previous_checkpoint_hash=checkpoint.previous_checkpoint_hash,
        policy_epoch=policy.policy_epoch,
        policy_hash=policy.policy_hash,
        witness_ids=tuple(sorted(accepted)),
    )


def classify_local_checkpoint(
    local: ContinuityCheckpoint,
    anchor: TrustedCheckpointAnchor,
) -> str:
    """Return a fail-closed freshness state for a locally stored checkpoint."""
    if local.symbiont_id != anchor.symbiont_id:
        raise AnchorError("anchor belongs to another Symbiont")
    if local.epoch < anchor.epoch:
        raise CheckpointRollbackError("local checkpoint is older than independent anchor")
    if local.epoch == anchor.epoch:
        if local.digest() != anchor.checkpoint_hash:
            raise CheckpointForkError("same checkpoint epoch has a different digest")
        return "MATCH"
    return "CHECKPOINT_MISMATCH"
