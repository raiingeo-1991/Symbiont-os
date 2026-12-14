"""SCA-1 append-only continuity ledger."""

from pathlib import Path
from typing import Any, Dict, List, Optional
import hashlib
import json
import os
import threading

from .events import ContinuityEvent
from core.sss.sis_witness import Anchor, PersistentWitness, WitnessError


class ContinuityVerificationError(Exception):
    pass


class ContinuityLedger:
    VERSION = "SCA-1"

    def __init__(
        self,
        path: Optional[str] = None,
        signer: Optional[Any] = None,
        max_event_age: Optional[int] = None,
        witness: Optional[PersistentWitness] = None,
    ):
        self.path = Path(path) if path else None
        self.signer = signer
        self.max_event_age = max_event_age
        self.witness = witness
        self._events: List[ContinuityEvent] = []
        self._lock = threading.RLock()
        self._write_failed = False
        self._write_failure_reason: Optional[str] = None
        # Что восстановлено при запуске после внезапного выключения (или None).
        self.recovery_note: Optional[Dict[str, Any]] = None
        self.high_water_path = (
            self.path.with_suffix(self.path.suffix + ".highwater")
            if self.path else None
        )
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._load()

    def _load(self) -> None:
        if not self.path:
            return

        ledger_exists = self.path.exists()
        anchor_exists = bool(
            self.high_water_path and self.high_water_path.exists()
        )

        if not ledger_exists:
            if anchor_exists:
                raise ContinuityVerificationError(
                    "ledger missing while high-water anchor exists"
                )
            if self.witness is not None:
                self._check_witness(recover_pending=True)
            return

        torn_tail = None
        try:
            raw = self.path.read_text(encoding="utf-8")
            raw_lines = raw.splitlines()
            events = []
            for index, line in enumerate(raw_lines):
                if not line.strip():
                    continue
                try:
                    events.append(ContinuityEvent.from_dict(json.loads(line)))
                except Exception:
                    # Только последняя строка без перевода строки может быть
                    # оборвана выключением посреди записи. Всё остальное — порча.
                    is_last = index == len(raw_lines) - 1
                    if self.signer is None or not is_last or raw.endswith("\n"):
                        raise
                    torn_tail = line
        except Exception as exc:
            raise ContinuityVerificationError(
                "ledger file is malformed or unreadable"
            ) from exc

        self._events = events
        self.verify()
        if torn_tail is not None:
            # Оборванная строка не попала под отметку уровня: журнал без неё
            # должен точно совпасть с отметкой, иначе — отказ, как раньше.
            self._verify_high_water()
            self._quarantine_torn_tail(raw, torn_tail)
        else:
            self._verify_high_water_or_recover()
        if self.witness is not None:
            self._check_witness(recover_pending=True)

    def _head_anchor(self) -> Anchor:
        latest = self._events[-1] if self._events else None
        if latest is None:
            return Anchor(0, "0" * 64)
        return Anchor(latest.event_sequence, latest.content_hash())

    def head_anchor(self) -> Anchor:
        with self._lock:
            return self._head_anchor()

    def attach_witness(self, witness: PersistentWitness) -> str:
        """Start using a witness on a running ledger; it must already match the head."""
        with self._lock:
            previous = self.witness
            self.witness = witness
            try:
                return self._check_witness(recover_pending=False)
            except Exception:
                self.witness = previous
                raise

    def _check_witness(self, *, recover_pending: bool = False) -> str:
        if self.witness is None:
            return "DISABLED"

        local = self._head_anchor()
        current = self.witness.current
        pending = self.witness.pending

        if pending is not None:
            expected, candidate = pending
            if current != expected:
                raise WitnessError("Pending witness transition has stale expected state")
            if local == candidate:
                if recover_pending:
                    self.witness.commit(candidate)
                    return "RECOVERED_COMMIT"
                return "RECOVERY_REQUIRED"
            if local == expected:
                if recover_pending:
                    self.witness.abort(expected, candidate)
                    return "RECOVERED_ABORT"
                return "RECOVERY_REQUIRED"
            raise WitnessError("Pending witness transition does not match the verified SCA-1 ledger")

        result = self.witness.compare_local(local)
        if result != "MATCH":
            raise WitnessError(f"SCA-1 Ledger/Witness mismatch: {result}")
        return result

    def witness_status(self) -> dict:
        if self.witness is None:
            return {"enabled": False, "valid": None, "state": "DISABLED"}
        try:
            state = self._check_witness(recover_pending=False)
            return {"enabled": True, "valid": state == "MATCH", "state": state}
        except Exception as exc:
            return {
                "enabled": True,
                "valid": False,
                "state": "ERROR",
                "error": f"{type(exc).__name__}: {exc}",
            }

    def _fsync_parent(self, path: Path) -> None:
        """Persist directory-entry changes where the filesystem supports it."""
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(str(path.parent), flags)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _write_high_water(self, event: ContinuityEvent) -> None:
        if not self.high_water_path:
            return

        data = {
            "schema": self.VERSION,
            "event_sequence": int(event.event_sequence),
            "event_hash": event.content_hash(),
            "event_id": event.event_id,
        }

        tmp = self.high_water_path.with_suffix(
            self.high_water_path.suffix + ".tmp"
        )
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                fh.write(json.dumps(
                    data, sort_keys=True, ensure_ascii=False, indent=2
                ))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.high_water_path)
            self._fsync_parent(self.high_water_path)
        finally:
            # Safe after replace (the temporary path no longer exists).
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass

    def _verify_high_water(self) -> None:
        if not self.high_water_path:
            return

        if not self.high_water_path.exists():
            if self._events:
                raise ContinuityVerificationError(
                    "high-water anchor missing"
                )
            return

        if not self._events:
            raise ContinuityVerificationError(
                "ledger empty while high-water anchor exists"
            )

        try:
            anchor = json.loads(
                self.high_water_path.read_text(encoding="utf-8")
            )
            if not isinstance(anchor, dict):
                raise ValueError("anchor must be an object")
            if anchor.get("schema") != self.VERSION:
                raise ValueError("anchor schema mismatch")
            anchor_sequence = anchor.get("event_sequence")
            if (
                isinstance(anchor_sequence, bool)
                or not isinstance(anchor_sequence, int)
                or anchor_sequence < 1
            ):
                raise ValueError("invalid anchor sequence")
            anchor_hash = anchor.get("event_hash")
            anchor_event_id = anchor.get("event_id")
            if not isinstance(anchor_hash, str) or not anchor_hash:
                raise ValueError("invalid anchor hash")
            if not isinstance(anchor_event_id, str) or not anchor_event_id:
                raise ValueError("invalid anchor event id")
        except Exception as exc:
            raise ContinuityVerificationError(
                "invalid high-water anchor"
            ) from exc

        latest = self._events[-1]

        if latest.event_sequence < anchor_sequence:
            raise ContinuityVerificationError(
                "ledger rollback detected: sequence below high-water"
            )

        if latest.event_sequence > anchor_sequence:
            raise ContinuityVerificationError(
                "ledger ahead of high-water anchor"
            )

        if (
            anchor_hash != latest.content_hash()
            or anchor_event_id != latest.event_id
        ):
            raise ContinuityVerificationError(
                "ledger rollback detected: latest event differs from high-water"
            )

    # ------------------------------------------------ crash recovery
    #
    # Телефон может выключиться посреди записи. Два безопасных случая
    # восстанавливаются сами — только у подписанного журнала (ядро всегда
    # подписывает), поэтому подделать «восстановление» без ключа узла нельзя:
    #   1. событие записано целиком, а отметка уровня не успела обновиться —
    #      событие проверено цепочкой и подписью, отметка догоняет его;
    #   2. последняя строка оборвана — она уходит в карантин рядом с журналом,
    #      а журнал без неё обязан точно совпасть с отметкой.
    # Всё прочее (откат, дыры, порча в середине) по-прежнему отказ.

    def _verify_high_water_or_recover(self) -> None:
        try:
            self._verify_high_water()
            return
        except ContinuityVerificationError as exc:
            if not self._can_advance_high_water():
                raise exc
        latest = self._events[-1]
        self._write_high_water(latest)
        self.recovery_note = {
            "kind": "high_water_advanced",
            "event_sequence": int(latest.event_sequence),
            "event_id": latest.event_id,
        }

    def _can_advance_high_water(self) -> bool:
        if self.signer is None or len(self._events) < 1 or not self.high_water_path:
            return False
        latest = self._events[-1]
        if not self.high_water_path.exists():
            # Первое событие записано, отметки ещё не было.
            return len(self._events) == 1
        try:
            anchor = json.loads(self.high_water_path.read_text(encoding="utf-8"))
            if not isinstance(anchor, dict) or anchor.get("schema") != self.VERSION:
                return False
            if len(self._events) < 2:
                return False
            previous = self._events[-2]
            return (
                anchor.get("event_sequence") == previous.event_sequence
                and anchor.get("event_hash") == previous.content_hash()
                and anchor.get("event_id") == previous.event_id
                and latest.event_sequence == previous.event_sequence + 1
            )
        except Exception:
            return False

    def _quarantine_torn_tail(self, raw: str, torn_tail: str) -> None:
        import time
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        torn_path = self.path.with_name(f"{self.path.name}.torn-{stamp}")
        torn_path.write_text(torn_tail, encoding="utf-8")
        kept = raw[: len(raw) - len(torn_tail)]
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(kept)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)
        self._fsync_parent(self.path)
        self.recovery_note = {"kind": "torn_tail_quarantined", "file": torn_path.name}

    def _append_disk(self, event: ContinuityEvent) -> None:
        if not self.path:
            return
        line = json.dumps(
            event.as_dict(), sort_keys=True, ensure_ascii=False
        ) + "\n"
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
        self._fsync_parent(self.path)

    def _sign(self, event: ContinuityEvent) -> None:
        if self.signer is not None:
            event.signature = self.signer.sign(event.signing_bytes())

    def _verify_signature(self, event: ContinuityEvent) -> bool:
        if self.signer is None:
            return True
        if not event.signature:
            return False
        return bool(self.signer.verify(event.signing_bytes(), event.signature))

    def append(
        self,
        event_type: str,
        state_version: int,
        payload: Optional[Dict[str, Any]] = None,
        body_id: Optional[str] = None,
        state_hash: Optional[str] = None,
    ) -> ContinuityEvent:
        with self._lock:
            if self._write_failed:
                raise ContinuityVerificationError(
                    "ledger writes disabled after persistence failure: "
                    + str(self._write_failure_reason or "unknown error")
                )

            previous = self._events[-1] if self._events else None
            sequence = previous.event_sequence + 1 if previous else 1
            event = ContinuityEvent(
                event_type=event_type,
                event_sequence=sequence,
                state_version=int(state_version),
                payload=dict(payload or {}),
                body_id=body_id,
                previous_event_hash=previous.content_hash() if previous else None,
                state_hash=state_hash,
            )
            event.signing_bytes()
            self._sign(event)
            if not self._verify_signature(event):
                raise ContinuityVerificationError("event signature verification failed")
            if previous and event.previous_event_hash != previous.content_hash():
                raise ContinuityVerificationError("event chain construction failed")

            previous_anchor = self._head_anchor()
            candidate_anchor = Anchor(event.event_sequence, event.content_hash())
            if self.witness is not None:
                self._check_witness(recover_pending=True)
                self.witness.prepare(previous_anchor, candidate_anchor)

            self._events.append(event)
            try:
                self._append_disk(event)
                self._write_high_water(event)
            except Exception as exc:
                self._events.pop()
                self._write_failed = True
                self._write_failure_reason = (
                    f"{type(exc).__name__}: {exc}"
                )
                # Keep the witness prepare record. On restart, a verified old
                # ledger head permits an explicit abort; a partial/corrupt
                # disk write remains fail-closed.
                raise

            if self.witness is not None:
                try:
                    self.witness.commit(candidate_anchor)
                except Exception as exc:
                    self._write_failed = True
                    self._write_failure_reason = (
                        f"witness commit failed: {type(exc).__name__}: {exc}"
                    )
                    raise
            return event

    def events(self) -> List[ContinuityEvent]:
        with self._lock:
            return list(self._events)

    def latest(self) -> Optional[ContinuityEvent]:
        with self._lock:
            return self._events[-1] if self._events else None

    def verify(self) -> bool:
        with self._lock:
            previous = None
            expected_sequence = 1
            for event in self._events:
                if event.schema != self.VERSION:
                    raise ContinuityVerificationError("invalid event schema")
                if event.event_sequence != expected_sequence:
                    raise ContinuityVerificationError("event sequence mismatch")
                expected_previous = previous.content_hash() if previous else None
                if event.previous_event_hash != expected_previous:
                    raise ContinuityVerificationError("event hash chain mismatch")
                if not event.payload_hash:
                    raise ContinuityVerificationError("missing payload hash")
                expected_payload_hash = hashlib.sha256(
                    json.dumps(
                        event.payload, sort_keys=True,
                        separators=(",", ":"), ensure_ascii=False
                    ).encode("utf-8")
                ).hexdigest()
                if event.payload_hash != expected_payload_hash:
                    raise ContinuityVerificationError("payload hash mismatch")
                if not self._verify_signature(event):
                    raise ContinuityVerificationError("event signature mismatch")
                previous = event
                expected_sequence += 1
            return True

    def tamper_check(self) -> bool:
        try:
            self.verify()
            self._verify_high_water()
            return True
        except ContinuityVerificationError:
            return False

    def close(self) -> None:
        if self.witness is not None:
            self.witness.close()

    def export(self) -> List[Dict[str, Any]]:
        return [e.as_dict() for e in self.events()]

