"""SSS v0.1: isolated, persistent immune evidence memory."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


EVIDENCE_KINDS = {"fact", "suspicion", "conclusion"}
SENSITIVE_KEY_PARTS = (
    "secret", "private", "password", "passwd", "token",
    "credential", "recovery", "seed", "api_key", "authorization",
)


class ImmuneMemoryIntegrityError(RuntimeError):
    """Raised when persisted immune evidence fails integrity verification."""


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _safe(value: Any) -> Any:
    """Make JSON-safe evidence and redact obviously sensitive fields."""
    if isinstance(value, dict):
        return {
            str(k): _safe(v)
            for k, v in value.items()
            if not any(part in str(k).lower() for part in SENSITIVE_KEY_PARTS)
        }
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    if isinstance(value, str):
        value = re.sub(
            r"(?i)\bBearer\s+\S+",
            "Bearer [REDACTED]",
            value,
        )
        value = re.sub(
            r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
            "[REDACTED PRIVATE KEY]",
            value,
            flags=re.DOTALL,
        )
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return f"<unsupported:{type(value).__name__}>"


# A full chain verification at least this often, however many quick checks pass.
FULL_VERIFY_EVERY = 256


class ImmuneMemory:
    """Append-only evidence store. It observes evidence; it takes no actions."""

    VERSION = "SSS-IMMUNE-MEMORY/1"

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        # Last fully verified chain position: (record_count, last_sequence, head_hash).
        # Lets an append check only what changed since, instead of the whole chain.
        self._verified_tip: Optional[tuple[int, int, str]] = None
        self._quick_checks = 0
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS immune_evidence (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    evidence_id TEXT NOT NULL UNIQUE,
                    source_event_id TEXT NOT NULL,
                    source_event_type TEXT NOT NULL,
                    source_event_hash TEXT NOT NULL,
                    evidence_kind TEXT NOT NULL
                        CHECK (evidence_kind IN ('fact','suspicion','conclusion')),
                    incident_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    record_hash TEXT NOT NULL,
                    UNIQUE(source_event_id, evidence_kind)
                )
            """)
            self.db.commit()
            self.verify_or_raise()

    @staticmethod
    def _record_hash(record: dict[str, Any]) -> str:
        # SQLite sequence is an ordering index, not part of the evidence body.
        body = {
            k: v for k, v in record.items()
            if k not in {"record_hash", "sequence"}
        }
        return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()

    def verify(self) -> tuple[bool, int]:
        """Verify record hashes and ordering; return (valid, verified_count)."""
        with self.lock:
            previous = "0" * 64
            count = 0
            last_sequence = 0
            self._verified_tip = None
            self._quick_checks = 0
            rows = self.db.execute(
                "SELECT * FROM immune_evidence ORDER BY sequence"
            ).fetchall()
            for row in rows:
                record = dict(row)
                saved_hash = record.pop("record_hash")
                if record["previous_hash"] != previous:
                    return False, count
                record["record_hash"] = saved_hash
                if self._record_hash(record) != saved_hash:
                    return False, count
                previous = saved_hash
                last_sequence = int(record["sequence"])
                count += 1
            self._verified_tip = (count, last_sequence, previous)
            return True, count

    def _verify_before_append(self) -> bool:
        """Cheap integrity check before an append; falls back to a full verify.

        A full verify on every append made each write cost O(chain length), so
        recording N items cost O(N^2). Here the chain is fully verified once
        (at open, or whenever ``verify()`` runs) and an append re-checks only:
        that no record was deleted or added behind our back (row count), that
        the remembered head record is unchanged and still hashes correctly, and
        every record written after it. Tampering with an older record in the
        middle of the chain is caught by the full ``verify()``: at startup, in
        status() and immunity scans, and automatically every FULL_VERIFY_EVERY
        appends.
        """
        tip = self._verified_tip
        if tip is None or self._quick_checks >= FULL_VERIFY_EVERY:
            return self.verify()[0]
        self._quick_checks += 1
        count, last_sequence, head_hash = tip
        total = self.db.execute("SELECT COUNT(*) FROM immune_evidence").fetchone()[0]
        if count:
            row = self.db.execute(
                "SELECT * FROM immune_evidence WHERE sequence = ?", (last_sequence,)
            ).fetchone()
            if row is None:
                return self.verify()[0]
            head = dict(row)
            if head["record_hash"] != head_hash or self._record_hash(head) != head_hash:
                return self.verify()[0]
        newer = self.db.execute(
            "SELECT * FROM immune_evidence WHERE sequence > ? ORDER BY sequence",
            (last_sequence,),
        ).fetchall()
        if total != count + len(newer):
            return self.verify()[0]
        previous = head_hash
        for row in newer:
            record = dict(row)
            if record["previous_hash"] != previous or self._record_hash(record) != record["record_hash"]:
                return self.verify()[0]
            previous = record["record_hash"]
            last_sequence = int(record["sequence"])
        self._verified_tip = (total, last_sequence, previous)
        return True

    def verify_or_raise(self) -> int:
        valid, count = self.verify()
        if not valid:
            raise ImmuneMemoryIntegrityError(
                "Immune evidence chain failed integrity verification"
            )
        return count

    def record_evidence(
        self,
        *,
        source_event_id: str,
        source_event_type: str,
        source_event_hash: str,
        evidence_kind: str,
        summary: str,
        incident_id: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> str:
        """Persist one evidence item; repeated identical delivery is idempotent."""
        source_event_id = str(source_event_id).strip()
        source_event_type = str(source_event_type).strip()
        source_event_hash = str(source_event_hash).strip()
        evidence_kind = str(evidence_kind).strip().lower()

        if not source_event_id or not source_event_type:
            raise ValueError("Source event ID and type are required")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", source_event_hash):
            raise ValueError("Source event hash must be a 64-character hex digest")
        if evidence_kind not in EVIDENCE_KINDS:
            raise ValueError(f"Unsupported evidence kind: {evidence_kind}")
        if not str(summary).strip():
            raise ValueError("Evidence summary is required")

        safe_summary = str(_safe(str(summary)))[:1000]
        safe_details = _canonical(_safe(details or {}))
        incident_id = str(incident_id or source_event_id).strip()
        if not incident_id:
            raise ValueError("Incident ID cannot be empty")

        with self.lock:
            existing = self.db.execute(
                """SELECT * FROM immune_evidence
                   WHERE source_event_id = ? AND evidence_kind = ?""",
                (source_event_id, evidence_kind),
            ).fetchone()

            if existing is not None:
                old = dict(existing)
                same = (
                    old["source_event_type"] == source_event_type
                    and old["source_event_hash"] == source_event_hash
                    and old["incident_id"] == incident_id
                    and old["summary"] == safe_summary
                    and old["details_json"] == safe_details
                )
                if not same:
                    raise ValueError(
                        "Conflicting evidence for an already recorded source event"
                    )
                return str(old["evidence_id"])

            if not self._verify_before_append():
                raise ImmuneMemoryIntegrityError(
                    "Cannot append to a corrupted evidence chain"
                )

            latest = self.db.execute(
                "SELECT record_hash FROM immune_evidence ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous = latest["record_hash"] if latest else "0" * 64

            record = {
                "evidence_id": uuid.uuid4().hex,
                "source_event_id": source_event_id,
                "source_event_type": source_event_type,
                "source_event_hash": source_event_hash.lower(),
                "evidence_kind": evidence_kind,
                "incident_id": incident_id,
                "summary": safe_summary,
                "details_json": safe_details,
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "previous_hash": previous,
            }
            record["record_hash"] = self._record_hash(record)

            try:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute(
                    """INSERT INTO immune_evidence (
                        evidence_id, source_event_id, source_event_type,
                        source_event_hash, evidence_kind, incident_id, summary,
                        details_json, observed_at, previous_hash, record_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record["evidence_id"], record["source_event_id"],
                        record["source_event_type"], record["source_event_hash"],
                        record["evidence_kind"], record["incident_id"],
                        record["summary"], record["details_json"],
                        record["observed_at"], record["previous_hash"],
                        record["record_hash"],
                    ),
                )
                sequence = self.db.execute("SELECT last_insert_rowid()").fetchone()[0]
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
            if self._verified_tip is not None:
                self._verified_tip = (
                    self._verified_tip[0] + 1, int(sequence), record["record_hash"]
                )

            return record["evidence_id"]

    def get_evidence(self, evidence_id: str) -> Optional[dict[str, Any]]:
        """One evidence record by its id (indexed lookup), or None."""
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM immune_evidence WHERE evidence_id = ?",
                (str(evidence_id),),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["details"] = json.loads(item.pop("details_json"))
        return item

    def list_evidence(
        self, incident_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        with self.lock:
            if incident_id is None:
                rows = self.db.execute(
                    "SELECT * FROM immune_evidence ORDER BY sequence"
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM immune_evidence WHERE incident_id = ? ORDER BY sequence",
                    (incident_id,),
                ).fetchall()

        result = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json"))
            result.append(item)
        return result

    def close(self) -> None:
        with self.lock:
            self.db.close()


class Suspicions:
    """Жизнь подозрения: открыто → проверено, больше не находится → вернулось.

    Записи не правятся и не удаляются (Закон, статья 5): каждый шаг — новая запись той же истории (incident_id) с
    якорем SIS. Раньше у подозрения был только первый шаг: дыру закрыли, а оно висело вечно, и вернись она, в памяти
    этого не осталось бы.

    «Больше не находится» — итог проверки, а не слово «исправлено». Писать его вправе только та проверка, которая сама
    выполнилась и искала именно это.
    """

    def __init__(self, memory, sis_integrity):
        if memory is None or sis_integrity is None:
            raise RuntimeError("ImmuneMemory and SISIntegrity are required to record suspicions")
        self.memory, self.sis = memory, sis_integrity

    def _last(self, incident_id):
        steps = [item for item in self.memory.list_evidence(incident_id=incident_id)
                 if item.get("evidence_kind") in ("suspicion", "conclusion")]
        return (steps[-1] if steps else None), sum(item["evidence_kind"] == "suspicion" for item in steps)

    def _write(self, **fields):
        evidence_id = self.memory.record_evidence(**fields)
        item = next((item for item in self.memory.list_evidence(incident_id=fields["incident_id"])
                     if item.get("evidence_id") == evidence_id), None)
        if item is None:
            raise RuntimeError("Recorded evidence could not be retrieved")
        self.sis.anchor_evidence(item)

    def found(self, incident_id, *, source_id, event_type, source_hash, summary, details) -> str:
        """Проверка это нашла. Ответ: "new" — впервые, "back" — вернулось, "same" — и так открыто."""
        last, times = self._last(incident_id)
        if last is not None and last["evidence_kind"] == "suspicion":
            self.sis.anchor_evidence(last)          # в прошлый раз якорь мог не записаться
            return "same"
        self._write(source_event_id=f"{source_id}-{times + 1}" if times else source_id, source_event_type=event_type,
                    source_event_hash=source_hash, evidence_kind="suspicion",
                    summary=f"Вернулось. {summary}" if times else summary, incident_id=incident_id, details=details)
        return "back" if times else "new"

    def gone(self, incident_id, checked_by) -> bool:
        """Та же проверка выполнилась и этого больше не находит."""
        last, _ = self._last(incident_id)
        if last is None or last["evidence_kind"] != "suspicion":
            return False
        self._write(source_event_id=last["source_event_id"], source_event_type=last["source_event_type"],
                    source_event_hash=last["source_event_hash"], evidence_kind="conclusion",
                    summary=f"Проверено, больше не находится. {last['summary']}", incident_id=incident_id,
                    details={"status": "not_found", "checked_by": checked_by, "closes": last["evidence_id"]})
        return True

    def open(self, event_type="") -> dict[str, dict[str, Any]]:
        """Открытые подозрения этого вида: {incident_id: запись}."""
        last = {}
        for item in self.memory.list_evidence():
            if item.get("evidence_kind") in ("suspicion", "conclusion"):
                last[item["incident_id"]] = item
        return {incident: item for incident, item in last.items() if item["evidence_kind"] == "suspicion"
                and str(item.get("source_event_type", "")).startswith(event_type)}
