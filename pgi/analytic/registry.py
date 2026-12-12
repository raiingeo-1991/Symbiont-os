"""PGI component and boundary registry; declarations are hypotheses, not runtime proof."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


@dataclass(frozen=True)
class Component:
    component_id: str
    key: str
    label: str
    observation_source: str
    status: str = "DECLARED"


@dataclass(frozen=True)
class Boundary:
    boundary_id: str
    source_id: str
    target_id: str
    relation: str
    evidence_type: str
    status: str
    rationale: str


COMPONENTS = (
    Component("PGI-C01", "event_journal", "EventJournal", "journal.verify"),
    Component("PGI-C02", "memory_vault", "MemoryVault", "memory.count"),
    Component("PGI-C03", "memory_integrity", "MemoryIntegrity", "memory_integrity.verify"),
    Component("PGI-C04", "immune_memory", "ImmuneMemory", "immune_memory.verify"),
    Component("PGI-C05", "sis_integrity", "SISIntegrity", "sis_integrity.status"),
    Component("PGI-C06", "permission_gate", "PermissionGate", "permissions.snapshot"),
    Component("PGI-C07", "immunity_worker", "ImmunityWorker", "immunity_worker.status"),
)

# Only relationships directly evidenced by this repository's wiring/contracts.
# These are declared architecture edges, not proof of every runtime execution.
BOUNDARIES = (
    Boundary("PGI-E01", "PGI-C01", "PGI-C04", "journal_event_to_immune_evidence", "source_wiring", "DECLARED", "Symbiont subscribes _record_immune_evidence to EventJournal with replay."),
    Boundary("PGI-E02", "PGI-C04", "PGI-C05", "evidence_anchor_cross_check", "source_api", "DECLARED", "SISIntegrity.cross_check compares ImmuneMemory evidence with ledger anchors."),
    Boundary("PGI-E03", "PGI-C07", "PGI-C01", "worker_event_logging", "source_api", "DECLARED", "ImmunityWorker receives EventJournal and records lifecycle/alert events."),
    Boundary("PGI-E04", "PGI-C06", "PGI-C01", "permission_change_audit", "source_wiring", "DECLARED", "PermissionGate listener in Symbiont records capability changes in EventJournal."),
    Boundary("PGI-E05", "PGI-C02", "PGI-C03", "memory_record_integrity", "source_wiring", "DECLARED", "MemoryIntegrity observes canonical MemoryVault records."),
)


class PGIRegistry:
    VERSION = "PGI-REGISTRY/0.2"

    def inventory(self, core: Any) -> dict[str, Any]:
        keys = {
            "event_journal": "journal", "memory_vault": "memory",
            "memory_integrity": "memory_integrity", "immune_memory": "immune_memory",
            "sis_integrity": "sis_integrity", "permission_gate": "permissions",
            "immunity_worker": "immunity_worker",
        }
        components = []
        for item in COMPONENTS:
            present = getattr(core, keys[item.key], None) is not None
            components.append({**asdict(item), "availability": "AVAILABLE" if present else "UNAVAILABLE"})
        return {
            "schema": "PGI-REGISTRY/1", "version": self.VERSION,
            "components": components,
            "boundaries": [asdict(item) for item in BOUNDARIES],
            "boundary_semantics": "DECLARED architecture relationships; not runtime interaction traces",
        }
