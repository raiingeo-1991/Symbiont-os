"""Надёжная доставка доказательств: EventJournal -> ImmuneMemory -> SIS.

Каждое событие из доменов доказательств (core/sss/evidence_domains.py) должно
стать записью в ImmuneMemory и якорем в SIS. Слушатель журнала делает это сразу,
но если запись сорвалась (диск, блокировка, сбой SIS), событие ждало следующего
запуска, а сбой был виден только как строка ошибки, которую стирала следующая
удачная запись.

Курсор доставки помнит, до какого события журнала доставка подтверждена, и
догоняет всё, что после него: при запуске, в цикле ImmunityWorker и по команде.
Источник правды один — EventJournal; второго журнала нет. Гарантия — «хотя бы
один раз» при идемпотентных приёмниках: ImmuneMemory не создаёт дубль для того
же source_event_id, SIS не двигает реестр при повторе.

Правила (WP-SAR-03.3):
* курсор сдвигается только после того, как событие дошло и до памяти, и до SIS;
* курсор не доверяется вслепую: он обязан совпасть с проверенным журналом
  (номер, event_id, hash), иначе состояние CURSOR_INVALID и ничего не делается;
* битое событие не пропускается никогда: доставка встаёт (BLOCKED) на нём и
  ждёт владельца; ничего не удаляется и не правится;
* курсор — отметка прогресса, а не доказательство целостности и не свидетель.

Полномочий у курсора нет: он не меняет журнал, Закон, мандаты и права.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX
    fcntl = None

from core.sss.evidence_domains import EVIDENCE_DOMAINS_VERSION, STORY_KEYS, is_evidence_event_type, story_of

SCHEMA_VERSION = 1
DEFAULT_CONSUMER_ID = "immune-evidence-v1"
ZERO_HASH = "0" * 64

STAGE_JOURNAL_VERIFY = "JOURNAL_VERIFY"
STAGE_MEMORY_WRITE = "MEMORY_WRITE"
STAGE_MEMORY_READBACK = "MEMORY_READBACK"
STAGE_SIS_ANCHOR = "SIS_ANCHOR"
STAGE_CURSOR_SAVE = "CURSOR_SAVE"

STATE_NOT_RUN = "NOT_RUN"
STATE_HEALTHY = "HEALTHY"
STATE_BACKLOG = "BACKLOG"
STATE_BLOCKED = "BLOCKED"
STATE_CURSOR_INVALID = "CURSOR_INVALID"
STATE_WAITING = "WAITING_FOR_SINKS"
PROBLEM_STATES = (STATE_BLOCKED, STATE_CURSOR_INVALID)

# How many journal events one pass may deliver. The first pass on an existing
# installation walks the whole journal (idempotently); the rest waits for the
# next pass, so a long history never blocks startup for long.
STARTUP_CATCH_UP_LIMIT = 5000
CATCH_UP_BATCH = 5000


class CursorError(RuntimeError):
    """The cursor is missing, unreadable or does not match the journal."""


class EvidenceDeliveryError(RuntimeError):
    """One stage of delivering an event failed; ``cause`` is the original error."""

    def __init__(self, stage: str, cause: BaseException):
        self.stage = stage
        self.cause = cause
        super().__init__(f"{stage}: {type(cause).__name__}: {cause}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------ одно событие

def evidence_fields(event: dict[str, Any]) -> dict[str, Any]:
    """Arguments for ImmuneMemory.record_evidence for one journal event.

    The live listener and the cursor must produce byte-identical evidence,
    otherwise ImmuneMemory rejects the second delivery as a conflict. Both call
    this function; do not build these fields anywhere else.
    """
    event_type = str(event.get("type", ""))
    payload = event.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    event_id = str(event["event_id"])
    incident_id = (
        payload.get("incident_id")
        or payload.get("quest_id")
        or payload.get("work_id")
        or story_of(event_type, payload)
        or event_id
    )
    domain = event_type.split(".", 1)[0]
    details = {"event_type": event_type, "payload": payload}
    if event_type.startswith(tuple(STORY_KEYS)):
        details["at"] = event.get("time")       # when it happened: an old event may be delivered much later
    return {
        "source_event_id": event_id,
        "source_event_type": event_type,
        "source_event_hash": str(event["hash"]),
        "evidence_kind": "fact",
        "summary": f"Observed Core {domain} event: {event_type}",
        "incident_id": str(incident_id),
        "details": details,
    }


def deliver_evidence(event, immune_memory, sis_integrity=None):
    """Deliver one journal event to ImmuneMemory and, if present, SIS.

    Returns the evidence record (or None for an event outside the evidence
    domains). Raises EvidenceDeliveryError naming the failed stage. Safe to
    repeat: both sinks are idempotent for the same event.
    """
    if not is_evidence_event_type(event.get("type")):
        return None
    try:
        fields = evidence_fields(event)
        evidence_id = immune_memory.record_evidence(**fields)
    except Exception as exc:
        raise EvidenceDeliveryError(STAGE_MEMORY_WRITE, exc) from exc
    if sis_integrity is None:
        return {"evidence_id": evidence_id}
    try:
        getter = getattr(immune_memory, "get_evidence", None)
        if getter is not None:
            evidence = getter(evidence_id)
        else:  # older or test doubles without the indexed lookup
            evidence = next(
                (
                    item
                    for item in immune_memory.list_evidence(incident_id=fields["incident_id"])
                    if item["evidence_id"] == evidence_id
                ),
                None,
            )
        if evidence is None:
            raise RuntimeError("Recorded Immune Memory evidence could not be retrieved")
    except Exception as exc:
        raise EvidenceDeliveryError(STAGE_MEMORY_READBACK, exc) from exc
    try:
        sis_integrity.anchor_evidence(evidence)
    except Exception as exc:
        raise EvidenceDeliveryError(STAGE_SIS_ANCHOR, exc) from exc
    return evidence


# ------------------------------------------------------------ файл курсора

def _validate_state(raw: Any, consumer_id: str) -> dict[str, Any]:
    required = {
        "schema_version", "consumer_id", "last_acked_ordinal",
        "last_acked_event_id", "last_acked_event_hash",
    }
    if not isinstance(raw, dict) or not required.issubset(raw):
        raise CursorError("Cursor schema is incomplete")
    if raw["schema_version"] != SCHEMA_VERSION:
        raise CursorError("Unsupported cursor schema version")
    if raw["consumer_id"] != consumer_id:
        raise CursorError("Cursor consumer identity mismatch")
    ordinal = raw["last_acked_ordinal"]
    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 0:
        raise CursorError("Invalid cursor ordinal")
    if ordinal == 0:
        if raw["last_acked_event_id"] is not None:
            raise CursorError("Genesis cursor must not contain an event ID")
        if raw["last_acked_event_hash"] != ZERO_HASH:
            raise CursorError("Genesis cursor hash mismatch")
    else:
        if not isinstance(raw["last_acked_event_id"], str) or not raw["last_acked_event_id"]:
            raise CursorError("Cursor event ID is missing")
        digest = raw["last_acked_event_hash"]
        if not isinstance(digest, str) or len(digest) != 64:
            raise CursorError("Cursor event hash is invalid")
    return raw


def _genesis_state() -> dict[str, Any]:
    return {"last_acked_ordinal": 0, "last_acked_event_id": None,
            "last_acked_event_hash": ZERO_HASH}


def _event_state(ordinal: int, event: dict[str, Any]) -> dict[str, Any]:
    return {"last_acked_ordinal": ordinal, "last_acked_event_id": str(event["event_id"]),
            "last_acked_event_hash": str(event["hash"])}


class CursorStore:
    """Atomic cursor file with a lock shared by cooperating processes."""

    def __init__(self, path, consumer_id: str = DEFAULT_CONSUMER_ID):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.consumer_id = str(consumer_id)
        if not self.consumer_id.strip():
            raise ValueError("consumer_id is required")
        self._thread_lock = threading.RLock()

    @contextmanager
    def exclusive(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._thread_lock:
            stream = None
            try:
                if fcntl is not None:
                    stream = self.lock_path.open("a+b")
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
                yield
            finally:
                if stream is not None:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                    stream.close()

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise CursorError("Cursor has not been initialized") from None
        except (OSError, ValueError, TypeError) as exc:
            raise CursorError("Cursor is unreadable or malformed") from exc
        return _validate_state(raw, self.consumer_id)

    def save(self, state: dict[str, Any]) -> None:
        document = dict(state)
        document["schema_version"] = SCHEMA_VERSION
        document["consumer_id"] = self.consumer_id
        document["domains_version"] = EVIDENCE_DOMAINS_VERSION
        document["updated_at"] = _now_iso()
        # Never make an invalid checkpoint visible: validate, then replace atomically.
        _validate_state(document, self.consumer_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(document, stream, sort_keys=True, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
            try:
                dir_fd = os.open(self.path.parent, os.O_RDONLY)
            except OSError:
                dir_fd = None
            if dir_fd is not None:
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def initialize(self) -> dict[str, Any]:
        """Create the cursor at genesis: every past event will be (re)delivered.

        Only from the start: skipping history ("at head") would silently leave
        past events without evidence, so it is deliberately not offered here.
        """
        if self.exists():
            return self.load()
        state = _genesis_state()
        state["created_at"] = _now_iso()
        state["bootstrap"] = "from_start"
        self.save(state)
        return self.load()


# ------------------------------------------------------------ догоняющий проход

class EvidenceReplayProcessor:
    """At-least-once replay of journal events into idempotent evidence sinks."""

    def __init__(self, journal, immune_memory, sis_integrity, cursor_store: CursorStore):
        if immune_memory is None or sis_integrity is None:
            raise ValueError("Both ImmuneMemory and SIS are required for acknowledged delivery")
        self.journal = journal
        self.immune_memory = immune_memory
        self.sis_integrity = sis_integrity
        self.cursor_store = cursor_store
        self.last_failure: Optional[dict[str, Any]] = None
        self.journal_length: Optional[int] = None

    def _verified_events(self) -> list[dict[str, Any]]:
        try:
            valid, _count = self.journal.verify()
            if not valid:
                raise RuntimeError("EventJournal verification failed")
            return self.journal.all_events()
        except Exception as exc:
            self.last_failure = {"event_id": None, "event_hash": None,
                                 "stage": STAGE_JOURNAL_VERIFY,
                                 "error_type": type(exc).__name__, "error": str(exc)[:300]}
            raise EvidenceDeliveryError(STAGE_JOURNAL_VERIFY, exc) from exc

    @staticmethod
    def _check_cursor(cursor, events):
        ordinal = cursor["last_acked_ordinal"]
        if ordinal > len(events):
            raise CursorError("Cursor points beyond EventJournal head")
        if ordinal == 0:
            return
        event = events[ordinal - 1]
        if (str(event.get("event_id")) != cursor["last_acked_event_id"]
                or str(event.get("hash")) != cursor["last_acked_event_hash"]):
            raise CursorError("Cursor event ID/hash does not match EventJournal")

    def process(self, *, max_events: Optional[int] = None) -> dict[str, Any]:
        if max_events is not None and max_events < 0:
            raise ValueError("max_events cannot be negative")
        # The whole read -> deliver -> acknowledge sequence holds the cursor lock,
        # so a second processor can never acknowledge past this one.
        with self.cursor_store.exclusive():
            events = self._verified_events()
            self.journal_length = len(events)
            if self.cursor_store.exists():
                cursor = self.cursor_store.load()
            else:
                cursor = self.cursor_store.initialize()
            self._check_cursor(cursor, events)

            start = cursor["last_acked_ordinal"]
            end = len(events) if max_events is None else min(len(events), start + max_events)
            processed = 0
            for index in range(start, end):
                event = events[index]
                stage = STAGE_MEMORY_WRITE
                try:
                    deliver_evidence(event, self.immune_memory, self.sis_integrity)
                    stage = STAGE_CURSOR_SAVE
                    next_state = _event_state(index + 1, event)
                    self.cursor_store.save(next_state)
                except Exception as exc:
                    if isinstance(exc, EvidenceDeliveryError):
                        stage, cause = exc.stage, exc.cause
                    else:
                        cause = exc
                    self.last_failure = {
                        "event_id": str(event.get("event_id")),
                        "event_hash": str(event.get("hash")),
                        "event_type": str(event.get("type", "")),
                        "ordinal": index + 1,
                        "stage": stage,
                        "error_type": type(cause).__name__,
                        "error": str(cause)[:300],
                    }
                    raise EvidenceDeliveryError(stage, cause) from exc
                cursor = next_state
                processed += 1
            self.last_failure = None
            return {
                "delivery_state": STATE_HEALTHY if end == len(events) else STATE_BACKLOG,
                "processed_this_run": processed,
                "last_acked_ordinal": cursor["last_acked_ordinal"],
                "last_acked_event_id": cursor["last_acked_event_id"],
                "last_acked_event_hash": cursor["last_acked_event_hash"],
                "pending_event_count": len(events) - cursor["last_acked_ordinal"],
            }


# ------------------------------------------------------------ для ядра

class EvidenceDelivery:
    """What the Core holds: runs catch-up passes and reports delivery health.

    ``catch_up`` never raises. Every outcome is a status that the owner and SAR
    can read: HEALTHY, BACKLOG, BLOCKED (an event cannot be delivered; the cursor
    waits on it), CURSOR_INVALID (the cursor does not match the journal) or
    WAITING_FOR_SINKS (ImmuneMemory or SIS is switched off). Nothing is skipped
    and nothing is repaired automatically.
    """

    def __init__(self, cursor_path, journal, memory_getter: Callable, sis_getter: Callable,
                 consumer_id: str = DEFAULT_CONSUMER_ID):
        self.store = CursorStore(cursor_path, consumer_id)
        self.journal = journal
        self._memory_getter = memory_getter
        self._sis_getter = sis_getter
        self._lock = threading.Lock()
        self._status: dict[str, Any] = {
            "consumer_id": self.store.consumer_id,
            "domains_version": EVIDENCE_DOMAINS_VERSION,
            "cursor_file": self.store.path.name,
            "delivery_state": STATE_NOT_RUN,
            "last_acked_ordinal": None,
            "last_acked_event_id": None,
            "pending_event_count": None,
            "last_attempt_at": None,
            "last_success_at": None,
            "last_failure": None,
            "waiting_for": [],
            "runs": 0,
            "delivered_total": 0,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._status)

    def problem(self) -> Optional[str]:
        """One line for the owner when delivery needs attention, else None."""
        status = self.status()
        state = status["delivery_state"]
        if state not in PROBLEM_STATES:
            return None
        failure = status.get("last_failure") or {}
        if state == STATE_CURSOR_INVALID:
            return ("курсор доставки доказательств не совпадает с журналом "
                    f"({failure.get('error', '?')}); доставка остановлена, нужен разбор")
        return ("доставка доказательств остановилась на событии "
                f"№{failure.get('ordinal', '?')} {failure.get('event_type', '')} "
                f"(этап {failure.get('stage', '?')}: {failure.get('error_type', '?')}); "
                "событие не пропущено и ждёт повторной доставки")

    def catch_up(self, max_events: Optional[int] = None) -> dict[str, Any]:
        memory, sis = self._memory_getter(), self._sis_getter()
        with self._lock:
            status = self._status
            status["last_attempt_at"] = _now_iso()
            status["runs"] += 1
            missing = [name for name, sink in (("immune_memory", memory), ("sis_integrity", sis))
                       if sink is None]
            if missing:
                status["delivery_state"] = STATE_WAITING
                status["waiting_for"] = missing
                return copy.deepcopy(status)
            status["waiting_for"] = []
            processor = EvidenceReplayProcessor(self.journal, memory, sis, self.store)
            try:
                result = processor.process(max_events=max_events)
            except CursorError as exc:
                status["delivery_state"] = STATE_CURSOR_INVALID
                status["last_failure"] = {"stage": "CURSOR", "error_type": type(exc).__name__,
                                          "error": str(exc)[:300]}
                return copy.deepcopy(status)
            except Exception as exc:
                status["delivery_state"] = STATE_BLOCKED
                status["last_failure"] = processor.last_failure or {
                    "stage": "UNKNOWN", "error_type": type(exc).__name__, "error": str(exc)[:300]}
                self._refresh_position(status, processor.journal_length)
                return copy.deepcopy(status)
            status.update({key: result[key] for key in (
                "delivery_state", "last_acked_ordinal", "last_acked_event_id", "pending_event_count")})
            status["delivered_total"] += result["processed_this_run"]
            status["last_success_at"] = status["last_attempt_at"]
            status["last_failure"] = None
            return copy.deepcopy(status)

    def _refresh_position(self, status, journal_length=None):
        status["pending_event_count"] = None
        try:
            cursor = self.store.load()
        except Exception:
            return
        status["last_acked_ordinal"] = cursor["last_acked_ordinal"]
        status["last_acked_event_id"] = cursor["last_acked_event_id"]
        if journal_length is not None:
            status["pending_event_count"] = journal_length - cursor["last_acked_ordinal"]
