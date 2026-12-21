"""IH-03 startup gate for continuity checkpoint verification.

This adapter performs no network I/O and never mutates personal Core state.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .anchor import (
    AnchorPolicy, WitnessUnavailableError, verify_checkpoint_attestations,
    classify_local_checkpoint,
)
from .checkpoint import (
    ContinuityCheckpoint, CheckpointForkError, CheckpointRollbackError,
    verify_checkpoint, compare_component_heads,
)
from core.sss.witness_protocol import Attestation, WitnessKeyRecord


@dataclass(frozen=True)
class StartupDecision:
    state: str
    allow_core_start: bool
    allow_critical_mutations: bool
    allow_network_quorum_operations: bool
    requires_owner_recovery: bool
    reason: str


def evaluate_startup_checkpoint(
    *, local_checkpoint: ContinuityCheckpoint | Mapping[str, Any],
    current_components: Mapping[str, Any], owner_verifier: Any,
    policy: AnchorPolicy, witness_registry: Mapping[object, WitnessKeyRecord],
    remote_checkpoint: ContinuityCheckpoint | Mapping[str, Any] | None = None,
    remote_attestations: Sequence[Attestation] | None = None,
    cached_checkpoint: ContinuityCheckpoint | Mapping[str, Any] | None = None,
    cached_attestations: Sequence[Attestation] | None = None,
    network_available: bool = True, now: int | None = None,
) -> StartupDecision:
    """Return a fail-closed startup decision; never perform recovery itself.

    Cached evidence supports only a restricted offline start. It cannot prove
    that a newer checkpoint does not exist. Only a live quorum enables critical
    mutations or network quorum operations.
    """
    try:
        checkpoint = (local_checkpoint if isinstance(local_checkpoint, ContinuityCheckpoint)
                      else ContinuityCheckpoint.from_dict(local_checkpoint))
        verify_checkpoint(checkpoint, owner_verifier)
        component_result = compare_component_heads(checkpoint, current_components)
        if not component_result["match"]:
            return StartupDecision(
                "CHECKPOINT_MISMATCH", False, False, False, True,
                "local component heads do not match the signed checkpoint",
            )
    except Exception as exc:
        return StartupDecision(
            "RECOVERY_REQUIRED", False, False, False, True,
            f"local checkpoint or component verification failed: {type(exc).__name__}",
        )

    if network_available:
        if remote_checkpoint is None or remote_attestations is None:
            return StartupDecision(
                "WITNESS_UNAVAILABLE", False, False, False, False,
                "live latest checkpoint and its witness attestations are required",
            )
        try:
            anchor_checkpoint = (remote_checkpoint if isinstance(remote_checkpoint, ContinuityCheckpoint)
                                 else ContinuityCheckpoint.from_dict(remote_checkpoint))
            verify_checkpoint(anchor_checkpoint, owner_verifier)
            if anchor_checkpoint.symbiont_id != checkpoint.symbiont_id:
                raise ValueError("remote anchor belongs to another Symbiont")
            anchor = verify_checkpoint_attestations(
                anchor_checkpoint, remote_attestations, witness_registry, policy, now=now,
            )
            state = classify_local_checkpoint(checkpoint, anchor)
            return StartupDecision(
                state, state == "MATCH", state == "MATCH", state == "MATCH", False,
                "live independent witness quorum verified the checkpoint",
            )
        except WitnessUnavailableError as exc:
            return StartupDecision(
                "WITNESS_UNAVAILABLE", False, False, False, False, str(exc),
            )
        except CheckpointRollbackError as exc:
            return StartupDecision("ROLLBACK_DETECTED", False, False, False, True, str(exc))
        except CheckpointForkError as exc:
            return StartupDecision("FORK_DETECTED", False, False, False, True, str(exc))
        except Exception as exc:
            return StartupDecision(
                "ANCHOR_INVALID", False, False, False, True,
                f"live independent anchor verification failed: {type(exc).__name__}",
            )

    if cached_checkpoint is not None and cached_attestations:
        try:
            anchor_checkpoint = (cached_checkpoint if isinstance(cached_checkpoint, ContinuityCheckpoint)
                                 else ContinuityCheckpoint.from_dict(cached_checkpoint))
            verify_checkpoint(anchor_checkpoint, owner_verifier)
            if anchor_checkpoint.symbiont_id != checkpoint.symbiont_id:
                raise ValueError("cached anchor belongs to another Symbiont")
            anchor = verify_checkpoint_attestations(
                anchor_checkpoint, cached_attestations, witness_registry, policy, now=now,
            )
            state = classify_local_checkpoint(checkpoint, anchor)
            if state != "MATCH":
                return StartupDecision(
                    state, False, False, False, True,
                    "local checkpoint does not match the cached independent anchor",
                )
        except Exception as exc:
            return StartupDecision(
                "WITNESS_UNAVAILABLE", False, False, False, False,
                f"cached anchor evidence is unusable: {type(exc).__name__}",
            )
        return StartupDecision(
            "LIMITED_OFFLINE", True, False, False, False,
            "local checkpoint matches cached witness evidence, but freshness cannot be established offline",
        )

    return StartupDecision(
        "WITNESS_UNAVAILABLE", False, False, False, False,
        "no live or cached independent anchor is available",
    )
