"""SCA-1 Shadow Mode integration.

Observes Core EventJournal and mirrors selected events into an
independent SCA-1 ledger/state store. Core data is never modified.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .identity import ContinuityIdentity
from .ledger import ContinuityLedger, ContinuityVerificationError
from .recovery import ContinuityRecovery
from .state import ContinuityState
from core.sss.sis_witness import PersistentWitness


class ContinuityShadow:
    VERSION = "SCA-1-SHADOW/1"

    @staticmethod
    def witness_enabled_from_env() -> bool:
        return os.getenv("SYMBIONT_SCA1_WITNESS", "0").strip().lower() in {
            "1", "true", "yes", "on"
        }

    @staticmethod
    def enabled_from_env() -> bool:
        enabled = os.getenv("SYMBIONT_SCA1_SHADOW", "0").strip().lower() in {
            "1", "true", "yes", "on"
        }
        return enabled or ContinuityShadow.witness_enabled_from_env()

    def __init__(
        self, root: Path, core_identity: Any,
        witness: Optional[PersistentWitness] = None,
    ):
        self.root = Path(root)
        self.path = self.root / "continuity"
        self.path.mkdir(parents=True, exist_ok=True)

        if callable(getattr(core_identity, "identity", None)):
            self.identity = ContinuityIdentity.from_node_identity(core_identity)
            if self.identity.algorithm != "Ed25519":
                raise ValueError("SCA-1 requires an Ed25519 NodeIdentity")
        else:
            # Compatibility for isolated legacy unit fixtures only.
            # Core integration must pass NodeIdentity, never Core Identity/HMAC.
            self.identity = ContinuityIdentity(
                symbiont_id=str(core_identity.id()),
                public_key=str(core_identity.public_key()),
                algorithm="UNVERIFIED-LEGACY",
                version="SCA-1",
            )

        # Core integration must cryptographically sign every SCA-1 event with
        # the same Ed25519 NodeIdentity that owns this continuity identity.
        # The unsigned legacy fixture path is retained only for isolated tests.
        ledger_signer = (
            core_identity
            if callable(getattr(core_identity, "identity", None))
            and self.identity.algorithm == "Ed25519"
            else None
        )
        self.ledger = ContinuityLedger(
            self.path / "ledger.jsonl",
            signer=ledger_signer,
            witness=witness,
        )
        self.recovery = ContinuityRecovery(
            self.path / "state.json",
            self.ledger,
        )

        loaded_state = self.recovery.load_or_recover()
        latest_event = self.ledger.latest()

        if loaded_state is None:
            self.state = ContinuityState()
        else:
            if (
                latest_event is not None
                and loaded_state.content_hash() != latest_event.state_hash
            ):
                raise ContinuityVerificationError(
                    "state.json does not match latest Ledger state"
                )

            self.state = loaded_state

        self._events_seen = {
            event.payload.get("core_event_id")
            for event in self.ledger.events()
        }
        self._events_seen.discard(None)
        self._failed = False
        self._error_count = 0
        self._body_manager = None
        self._last_error = None
        latest_core_event = next(
            (
                event for event in reversed(self.ledger.events())
                if event.payload.get("core_event_id")
            ),
            None,
        )
        self._last_core_event_id = (
            latest_core_event.payload.get("core_event_id")
            if latest_core_event is not None else None
        )

    @property
    def body_manager(self):
        """Return the process-wide Body manager bound to this Shadow Ledger."""
        if self._failed:
            raise RuntimeError(
                "SCA-1 Shadow is degraded; restart required before Body operations"
            )
        if self._body_manager is None:
            from .handoff import BodyHandoffManager

            self._body_manager = BodyHandoffManager(
                self.ledger,
                state=self.state,
                state_commit=self._commit_body_state,
            )
        return self._body_manager

    def _commit_body_state(self, state: ContinuityState) -> None:
        if self._failed:
            raise RuntimeError(
                "SCA-1 Shadow is degraded; restart required"
            )
        try:
            self.recovery.save(state)
        except Exception as exc:
            self._failed = True
            self._error_count += 1
            self._last_error = {
                "error_type": type(exc).__name__,
                "message": str(exc),
                "event_type": "BODY_STATE_COMMIT",
            }
            raise
        self.state = state

    @staticmethod
    def _category(event_type: str) -> Optional[str]:
        if event_type.startswith("memory."):
            return "memory_version"
        if event_type.startswith("learning."):
            return "knowledge_version"
        if event_type.startswith("economy."):
            return "economy_version"
        if event_type.startswith("quest."):
            return "quest_version"
        if event_type == "sync.merge" or event_type.startswith("p2p."):
            return "p2p_version"
        return None

    @staticmethod
    def _sca_event_type(event_type: str) -> str:
        mapping = {
            "memory.created": "MEMORY_CREATED",
            "learning.confirmed": "KNOWLEDGE_UPDATED",
            "learning.conflict_resolved": "KNOWLEDGE_UPDATED",

            "economy.escrow_reserved": "ECONOMY_RESERVED",
            "economy.escrow_released": "ECONOMY_RELEASED",
            "economy.escrow_refunded": "ECONOMY_REFUNDED",
            "economy.escrow_frozen": "ECONOMY_FROZEN",

            "quest.created": "QUEST_CREATED",
            "quest.delegated.done": "QUEST_COMPLETED",
            "quest.incoming.done": "QUEST_COMPLETED",

            "sync.merge": "P2P_SYNC",
        }

        return mapping.get(
            event_type,
            "CORE_" + event_type.upper().replace(".", "_")
        )

    @staticmethod
    def _safe_payload(payload: Any) -> Dict[str, Any]:
        if isinstance(payload, dict):
            try:
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                )
                return dict(payload)
            except Exception:
                return {"repr": repr(payload)}

        return {"value": repr(payload)}

    def on_core_event(self, event: Dict[str, Any]) -> None:
        if self._failed:
            raise RuntimeError(
                "SCA-1 Shadow is degraded after a previous event-processing failure; restart required"
            )

        try:
            self._process_core_event(event)
        except Exception as exc:
            self._failed = True
            self._error_count += 1
            self._last_error = {
                "error_type": type(exc).__name__,
                "message": str(exc),
                "event_id": str(event.get("event_id", "")),
                "event_type": str(event.get("type", "core.event")),
            }
            raise

    def _process_core_event(self, event: Dict[str, Any]) -> None:
        core_event_id = str(event.get("event_id", ""))

        if not core_event_id or core_event_id in self._events_seen:
            return

        # Preserve Core EventJournal order. If a previous event was missed,
        # do not append a later event over the gap; startup replay can repair it.
        if "previous" in event:
            last_core_event = next(
                (
                    item for item in reversed(self.ledger.events())
                    if item.payload.get("core_event_id")
                ),
                None,
            )
            if last_core_event is None:
                expected_previous = "0" * 64
            else:
                expected_previous = last_core_event.payload.get(
                    "core_event_hash"
                )
                if not expected_previous:
                    raise ContinuityVerificationError(
                        "SCA-1 cannot verify the previous Core event hash"
                    )

            if event.get("previous") != expected_previous:
                raise ContinuityVerificationError(
                    "Core EventJournal gap detected; refusing out-of-order Shadow append"
                )

        event_type = str(event.get("type", "core.event"))

        category = self._category(event_type)
        changes: Dict[str, Any] = {}

        if category:
            changes[category] = int(
                getattr(self.state, category)
            ) + 1

        next_state = self.state.next(**changes)

        payload = self._safe_payload(
            event.get("payload", {})
        )

        payload["core_event_id"] = core_event_id
        payload["core_event_type"] = event_type
        payload["core_event_hash"] = event.get("hash")
        payload["state_snapshot"] = next_state.as_dict()

        self.ledger.append(
            self._sca_event_type(event_type),
            next_state.state_version,
            payload=payload,
            body_id=next_state.active_body,
            state_hash=next_state.content_hash(),
        )

        self.recovery.save(next_state)
        self.state = next_state
        if self._body_manager is not None:
            self._body_manager.state = next_state
        self._events_seen.add(core_event_id)
        self._last_core_event_id = core_event_id

    def status(self) -> Dict[str, Any]:
        witness_status = self.ledger.witness_status()
        return {
            "enabled": True,
            "mode": "shadow",
            "version": self.VERSION,
            "symbiont_id": self.identity.symbiont_id,
            "state_version": self.state.state_version,
            "memory_version": self.state.memory_version,
            "knowledge_version": self.state.knowledge_version,
            "economy_version": self.state.economy_version,
            "quest_version": self.state.quest_version,
            "p2p_version": self.state.p2p_version,
            "ledger_events": len(self.ledger.events()),
            "ledger_valid": self.ledger.tamper_check(),
            "witness_enabled": witness_status["enabled"],
            "witness_valid": witness_status["valid"],
            "witness_state": witness_status["state"],
            "witness_error": witness_status.get("error"),
            "health": (
                "degraded"
                if self._failed or (witness_status["enabled"] and not witness_status["valid"])
                else "healthy"
            ),
            "error_count": self._error_count,
            "last_error": self._last_error,
            "last_core_event_id": self._last_core_event_id,
            # Что журнал восстановил сам при запуске после внезапного выключения.
            "recovered_at_start": self.ledger.recovery_note,
            "core_mutation": False,
        }

    def close(self) -> None:
        self.ledger.close()

