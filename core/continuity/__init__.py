"""SCA-1: Symbiont Continuity Architecture.

Standalone continuity layer. It does not modify Symbiont Core state.
"""

from .identity import ContinuityIdentity
from .state import ContinuityState
from .events import ContinuityEvent
from .ledger import ContinuityLedger, ContinuityVerificationError
from .body import BodyIdentity, BodyStatus
from .handoff import BodyHandoff, BodyHandoffError, BodyHandoffManager
from .verifier import ContinuityVerifier
from .recovery import ContinuityRecovery
from .checkpoint import (
    CheckpointError, CheckpointIntegrityError, CheckpointRollbackError,
    CheckpointForkError, ComponentHead, ContinuityCheckpoint,
    create_checkpoint, verify_checkpoint, compare_component_heads,
    compare_with_trusted_anchor, verify_checkpoint_successor,
)
from .checkpoint_collector import (
    CheckpointCollectionError, collect_component_heads, create_verified_checkpoint,
)
from .anchor import (
    AnchorError, AnchorPolicy, WitnessUnavailableError, TrustedCheckpointAnchor,
    verify_checkpoint_attestations, classify_local_checkpoint,
)

__all__ = [
    "ContinuityIdentity",
    "ContinuityState",
    "ContinuityEvent",
    "ContinuityLedger",
    "ContinuityVerificationError",
    "BodyIdentity",
    "BodyStatus",
    "BodyHandoff",
    "BodyHandoffError",
    "BodyHandoffManager",
    "ContinuityVerifier",
    "ContinuityRecovery",
    "CheckpointError",
    "CheckpointIntegrityError",
    "CheckpointRollbackError",
    "CheckpointForkError",
    "ComponentHead",
    "ContinuityCheckpoint",
    "create_checkpoint",
    "verify_checkpoint",
    "compare_component_heads",
    "compare_with_trusted_anchor",
    "verify_checkpoint_successor",
    "CheckpointCollectionError",
    "collect_component_heads",
    "create_verified_checkpoint",
    "AnchorError",
    "AnchorPolicy",
    "WitnessUnavailableError",
    "TrustedCheckpointAnchor",
    "verify_checkpoint_attestations",
    "classify_local_checkpoint",
]


from .startup_guard import StartupDecision, evaluate_startup_checkpoint
__all__ += ["StartupDecision", "evaluate_startup_checkpoint"]
