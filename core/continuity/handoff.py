"""SCA-1 body handoff state machine."""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from .body import BodyIdentity, BodyStatus
from .ledger import ContinuityLedger
from .state import ContinuityState


class BodyHandoffError(Exception):
    pass


@dataclass(frozen=True)
class BodyHandoff:
    source_body_id: Optional[str]
    target_body_id: str
    state_version: int
    source_state_hash: str
    event_sequence: int

    def as_dict(self):
        return {
            "source_body_id": self.source_body_id,
            "target_body_id": self.target_body_id,
            "state_version": self.state_version,
            "source_state_hash": self.source_state_hash,
            "event_sequence": self.event_sequence,
        }


class BodyHandoffManager:
    """Coordinates body lifecycle without touching Core business data."""

    def __init__(
        self,
        ledger: ContinuityLedger,
        state: Optional[ContinuityState] = None,
        state_commit=None,
    ):
        self.ledger = ledger
        self.state = state or ContinuityState()
        self._state_commit = state_commit
        self._authorizer = None
        self.bodies: Dict[str, BodyIdentity] = {}
        self._restore_bodies_from_ledger()

    def set_authorizer(self, authorizer) -> None:
        """Attach Core's authoritative permission decision for mutations."""
        self._authorizer = authorizer

    def _authorize(self, operation: str, body_id: Optional[str] = None) -> None:
        if self._authorizer is not None and not self._authorizer(operation, body_id):
            raise PermissionError(
                f"SCA-1 Body operation '{operation}' is not permitted"
            )

    def _append_body_event(
        self,
        event_type: str,
        state: ContinuityState,
        payload: dict,
        body_id: Optional[str],
    ):
        # Every body event carries a recoverable snapshot because Recovery
        # validates the latest Ledger event, not the latest state transition.
        event_payload = dict(payload)
        event_payload["state_snapshot"] = state.as_dict()
        event = self.ledger.append(
            event_type,
            state.state_version,
            event_payload,
            body_id=body_id,
            state_hash=state.content_hash(),
        )
        if self._state_commit is not None:
            self._state_commit(state)
        self.state = state
        return event

    def _restore_bodies_from_ledger(self) -> None:
        """Rebuild the in-memory body registry from the existing ledger."""
        for event in self.ledger.events():
            event_type = event.event_type
            payload = event.payload or {}

            if event_type == "BODY_REGISTERED":
                body_data = payload.get("body")
                if not body_data:
                    continue

                body = BodyIdentity.from_dict(body_data)
                self.bodies[body.body_id] = body

            elif event_type == "BODY_ATTACHED":
                body_id = payload.get("target_body_id") or event.body_id
                if body_id in self.bodies:
                    body = self.bodies[body_id]
                    body.status = (
                        BodyStatus.ACTIVE
                        if self.state.active_body == body_id
                        else BodyStatus.ATTACHED
                    )

            elif event_type == "BODY_DETACHED":
                body_id = payload.get("body_id") or event.body_id
                if body_id in self.bodies:
                    self.bodies[body_id].status = BodyStatus.DETACHED

            elif event_type == "BODY_HANDOFF":
                source_id = payload.get("source_body_id")
                target_id = payload.get("target_body_id") or event.body_id

                if source_id in self.bodies:
                    self.bodies[source_id].status = BodyStatus.DETACHED

                if target_id in self.bodies:
                    self.bodies[target_id].status = BodyStatus.ACTIVE

            elif event_type == "BODY_REVOKED":
                body_id = payload.get("body_id") or event.body_id
                if body_id in self.bodies:
                    self.bodies[body_id].status = BodyStatus.REVOKED

            elif event_type == "BODY_RECONCILED":
                active_id = payload.get("active_body")
                for body_id, body in self.bodies.items():
                    if body.status == BodyStatus.REVOKED:
                        continue
                    body.status = (
                        BodyStatus.ACTIVE if body_id == active_id
                        else BodyStatus.DETACHED
                    )

    def register(self, body: BodyIdentity) -> BodyIdentity:
        self._authorize("register", body.body_id)
        if body.body_id in self.bodies:
            raise BodyHandoffError("body already registered")
        self._append_body_event(
            "BODY_REGISTERED", self.state, {"body": body.as_dict()}, body.body_id
        )
        self.bodies[body.body_id] = body
        return body

    def attach(self, body_id: str, activate: bool = True) -> BodyHandoff:
        self._authorize("activate" if activate else "attach", body_id)
        body = self._body(body_id)
        if body.status == BodyStatus.REVOKED:
            raise BodyHandoffError("revoked body cannot be attached")
        current = self.state.active_body
        if current and current != body_id and activate:
            self.detach(current)
        next_state = self.state.next(active_body=body_id if activate else self.state.active_body)
        event = self._append_body_event(
            "BODY_ATTACHED", next_state,
            {"source_body_id": current, "target_body_id": body_id}, body_id
        )
        body.touch()
        body.status = BodyStatus.ACTIVE if activate else BodyStatus.ATTACHED
        return BodyHandoff(current, body_id, self.state.state_version,
                           self.state.content_hash(), event.event_sequence)

    def detach(self, body_id: str) -> None:
        self._authorize("detach", body_id)
        body = self._body(body_id)
        was_active = self.state.active_body == body_id
        next_state = self.state.next(active_body=None if was_active else self.state.active_body)
        self._append_body_event(
            "BODY_DETACHED", next_state, {"body_id": body_id}, body_id
        )
        body.touch()
        body.status = BodyStatus.DETACHED

    def handoff(self, source_body_id: str, target_body_id: str) -> BodyHandoff:
        self._authorize("activate", target_body_id)
        if source_body_id == target_body_id:
            raise BodyHandoffError("source and target body must differ")
        if self.state.active_body != source_body_id:
            raise BodyHandoffError("source body is not active")
        source = self._body(source_body_id)
        target = self._body(target_body_id)
        if target.status == BodyStatus.REVOKED:
            raise BodyHandoffError("target body is revoked")
        # The target must be registered before it can become active.
        next_state = self.state.next(active_body=target_body_id)
        event = self._append_body_event(
            "BODY_HANDOFF", next_state,
            {
                "source_body_id": source_body_id,
                "target_body_id": target_body_id,
                "source_state_hash": self.state.content_hash(),
            }, target_body_id
        )
        source.touch()
        target.touch()
        source.status = BodyStatus.DETACHED
        target.status = BodyStatus.ACTIVE
        return BodyHandoff(
            source_body_id,
            target_body_id,
            self.state.state_version,
            self.state.content_hash(),
            event.event_sequence,
        )

    def reconcile_active_body(self, body_id: Optional[str], *, confirmed: bool = False):
        """Append an explicit, auditable operator decision for the active Body."""
        self._authorize("reconcile", body_id)
        if confirmed is not True:
            raise BodyHandoffError("explicit confirmation required")
        if body_id is not None:
            body = self._body(body_id)
            if body.status == BodyStatus.REVOKED:
                raise BodyHandoffError("revoked body cannot become active")
        next_state = self.state.next(active_body=body_id)
        event = self._append_body_event(
            "BODY_RECONCILED",
            next_state,
            {
                "active_body": body_id,
                "previous_active_body": self.state.active_body,
                "operator_confirmed": True,
            },
            body_id,
        )
        for current_id, current in self.bodies.items():
            if current.status == BodyStatus.REVOKED:
                continue
            current.status = (
                BodyStatus.ACTIVE if current_id == body_id
                else BodyStatus.DETACHED
            )
        return event

    def revoke(self, body_id: str) -> None:
        self._authorize("revoke", body_id)
        body = self._body(body_id)
        if self.state.active_body == body_id:
            raise BodyHandoffError("active body must be handed off before revocation")
        self._append_body_event(
            "BODY_REVOKED", self.state, {"body_id": body_id}, body_id
        )
        body.status = BodyStatus.REVOKED
        body.touch()

    def authorize(self, body_id: str) -> bool:
        body = self._body(body_id)
        return (
            body.status == BodyStatus.ACTIVE
            and self.state.active_body == body_id
            and body.status != BodyStatus.REVOKED
        )

    def _body(self, body_id: str) -> BodyIdentity:
        try:
            return self.bodies[str(body_id)]
        except KeyError:
            raise BodyHandoffError("unknown body")

