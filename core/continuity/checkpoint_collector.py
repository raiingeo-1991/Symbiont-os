"""Fail-closed collection of verified IH-03 continuity component heads."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from .checkpoint import (
    ComponentHead, ContinuityCheckpoint, CheckpointError, create_checkpoint,
)


class CheckpointCollectionError(CheckpointError):
    """A required subsystem could not provide a verified checkpoint head."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def collect_component_heads(*, event_journal: Any, continuity_ledger: Any,
                            memory_integrity: Any, tsk: Any) -> dict[str, ComponentHead]:
    """Verify each real subsystem, then capture its current head.

    This is deliberately read-only. Missing, invalid, unsealed, or inconsistent
    components raise instead of being represented by a fabricated genesis head.
    """
    if event_journal is None or continuity_ledger is None or memory_integrity is None or tsk is None:
        raise CheckpointCollectionError("all four checkpoint subsystems are required")

    try:
        valid, count = event_journal.verify()
        if valid is not True:
            raise CheckpointCollectionError("EventJournal integrity verification failed")
        events = event_journal.all_events()
        if len(events) != count:
            raise CheckpointCollectionError("EventJournal changed during checkpoint collection")
        event_hash = events[-1]["hash"] if events else event_journal.GENESIS_HASH
        if events and events[-1].get("hash") != event_hash:
            raise CheckpointCollectionError("EventJournal head is invalid")
        event_head = ComponentHead(count, event_hash)
    except CheckpointCollectionError:
        raise
    except Exception as exc:
        raise CheckpointCollectionError("EventJournal is unavailable or invalid") from exc

    try:
        if continuity_ledger.verify() is not True:
            raise CheckpointCollectionError("ContinuityLedger verification failed")
        witness_status = continuity_ledger.witness_status()
        if witness_status.get("enabled") and witness_status.get("valid") is not True:
            raise CheckpointCollectionError("PersistentWitness does not match ContinuityLedger")
        anchor = continuity_ledger.head_anchor()
        ledger_head = ComponentHead(anchor.sequence, anchor.head_hash)
    except CheckpointCollectionError:
        raise
    except Exception as exc:
        raise CheckpointCollectionError("ContinuityLedger is unavailable or invalid") from exc

    try:
        memory_result = memory_integrity.assert_valid()
        if memory_result.get("valid") is not True or memory_result.get("seal", {}).get("status") != "SEALED":
            raise CheckpointCollectionError("MemoryIntegrity is not valid and sealed")
        entries = memory_integrity._read_ledger()
        ledger_hash = entries[-1]["hash"] if entries else memory_integrity.GENESIS
        manifest_hash = hashlib.sha256(memory_integrity.manifest_path.read_bytes()).hexdigest()
        seal_hash = hashlib.sha256(memory_integrity.seal_path.read_bytes()).hexdigest()
        memory_payload = {
            "schema": "IH03-MEMORY-HEAD/1", "ledger_head": ledger_hash,
            "manifest_sha256": manifest_hash, "seal_sha256": seal_hash,
        }
        memory_head = ComponentHead(len(entries), hashlib.sha256(_canonical(memory_payload)).hexdigest())
    except CheckpointCollectionError:
        raise
    except Exception as exc:
        raise CheckpointCollectionError("MemoryIntegrity is unavailable or invalid") from exc

    try:
        if tsk.verify_state() is not True:
            raise CheckpointCollectionError("TSK signed state verification failed")
        registry = tsk.get_witness_registry_head()
        registry_head = ComponentHead(registry["sequence"], registry["head_hash"])
    except CheckpointCollectionError:
        raise
    except Exception as exc:
        raise CheckpointCollectionError("TSK witness registry is unavailable or invalid") from exc

    return {
        "event_journal": event_head,
        "continuity_ledger": ledger_head,
        "memory_integrity": memory_head,
        "witness_registry": registry_head,
    }


def create_verified_checkpoint(*, signer: Any, event_journal: Any,
                               continuity_ledger: Any, memory_integrity: Any,
                               epoch: int, previous_checkpoint_hash: str | None,
                               network_policy_epoch: int, network_policy_hash: str,
                               created_at: int | None = None,
                               checkpoint_id: str | None = None) -> ContinuityCheckpoint:
    """Collect verified component heads and sign one coherent checkpoint."""
    heads = collect_component_heads(
        event_journal=event_journal, continuity_ledger=continuity_ledger,
        memory_integrity=memory_integrity, tsk=signer,
    )
    return create_checkpoint(
        signer=signer, components=heads, epoch=epoch,
        previous_checkpoint_hash=previous_checkpoint_hash,
        network_policy_epoch=network_policy_epoch,
        network_policy_hash=network_policy_hash,
        created_at=created_at, checkpoint_id=checkpoint_id,
    )
