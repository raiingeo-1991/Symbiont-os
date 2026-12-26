"""Trusted adapter contract for obtaining independent checkpoint evidence.

The provider is injected by trusted local application wiring. This module does
not implement transport, discover peers, choose network policy, enroll a node,
or mutate personal Core state.

Не подключено (26.12.2026): ядро этот модуль не вызывает, работают с ним только тесты. Он ждёт свидетелей с других устройств.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from .anchor import AnchorPolicy
from .checkpoint import ContinuityCheckpoint
from core.sss.witness_protocol import Attestation, WitnessKeyRecord


@dataclass(frozen=True)
class AnchorEvidence:
    """A checkpoint and the attestations returned by one provider operation."""

    checkpoint: ContinuityCheckpoint | Mapping[str, Any]
    attestations: tuple[Attestation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.attestations, tuple):
            raise TypeError("attestations must be an immutable tuple")
        if not self.attestations:
            raise ValueError("anchor evidence must contain attestations")


@runtime_checkable
class CheckpointAnchorProvider(Protocol):
    """Read-only boundary between Core startup and an anchor transport.

    Implementations must authenticate their transport and return data only;
    cryptographic and policy validation remains in startup_guard. The policy
    and registry must come from the locally trusted, active network context,
    never from an unauthenticated response bundled with remote evidence.
    """

    def load_local_checkpoint(self, symbiont_id: str) -> ContinuityCheckpoint | Mapping[str, Any] | None:
        """Load the local signed checkpoint; never create or replace one."""
        ...

    def network_available(self) -> bool:
        """Report transport availability, not whether an anchor is valid."""
        ...

    def fetch_latest_anchor(self, symbiont_id: str, network_id: str) -> AnchorEvidence | None:
        """Fetch the latest remote checkpoint and its witness attestations."""
        ...

    def load_cached_anchor(self, symbiont_id: str, network_id: str) -> AnchorEvidence | None:
        """Load previously received evidence for restricted offline startup."""
        ...

    def active_policy(self, network_id: str) -> AnchorPolicy:
        """Return policy already authenticated by local network governance."""
        ...

    def witness_registry(self, network_id: str) -> Mapping[object, WitnessKeyRecord]:
        """Return the locally verified TSK witness key registry."""
        ...


def evaluate_startup_with_provider(
    *, provider: CheckpointAnchorProvider,
    symbiont_id: str,
    network_id: str,
    current_components: Mapping[str, Any],
    owner_verifier: Any,
    now: int | None = None,
):
    """Resolve provider evidence and delegate all trust decisions to the guard.

    Provider errors fail closed. No missing checkpoint is silently enrolled,
    and cached evidence can only produce LIMITED_OFFLINE through the guard.
    """
    from .startup_guard import StartupDecision, evaluate_startup_checkpoint

    try:
        if not isinstance(symbiont_id, str) or not symbiont_id.strip():
            raise ValueError("symbiont_id is required")
        if not isinstance(network_id, str) or not network_id.strip():
            raise ValueError("network_id is required")
        local = provider.load_local_checkpoint(symbiont_id)
        if local is None:
            return StartupDecision(
                "ANCHOR_MISSING", False, False, False, True,
                "no enrolled local checkpoint exists; owner-authorized enrollment is required",
            )
        policy = provider.active_policy(network_id)
        if not isinstance(policy, AnchorPolicy) or policy.network_id != network_id:
            raise ValueError("provider returned an invalid active network policy")
        registry = provider.witness_registry(network_id)
        if not isinstance(registry, Mapping):
            raise ValueError("provider returned an invalid witness registry")
        online = provider.network_available()
        if not isinstance(online, bool):
            raise ValueError("provider returned an invalid network availability flag")
        live = provider.fetch_latest_anchor(symbiont_id, network_id) if online else None
        cached = None if online else provider.load_cached_anchor(symbiont_id, network_id)
        if live is not None and not isinstance(live, AnchorEvidence):
            raise ValueError("provider returned malformed live anchor evidence")
        if cached is not None and not isinstance(cached, AnchorEvidence):
            raise ValueError("provider returned malformed cached anchor evidence")
        return evaluate_startup_checkpoint(
            local_checkpoint=local,
            current_components=current_components,
            owner_verifier=owner_verifier,
            policy=policy,
            witness_registry=registry,
            remote_checkpoint=live.checkpoint if live else None,
            remote_attestations=live.attestations if live else None,
            cached_checkpoint=cached.checkpoint if cached else None,
            cached_attestations=cached.attestations if cached else None,
            network_available=online,
            now=now,
        )
    except Exception as exc:
        return StartupDecision(
            "WITNESS_UNAVAILABLE", False, False, False, False,
            f"checkpoint anchor provider failed: {type(exc).__name__}",
        )
