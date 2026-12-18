"""SIS-003 laboratory: SQLite hash chain with an authenticated checkpoint."""

from __future__ import annotations

from contextlib import contextmanager

import fcntl
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
import threading
from pathlib import Path


ZERO_HASH = "0" * 64
# A full chain verification at least this often, however many quick checks pass.
FULL_VERIFY_EVERY = 256


class IntegrityError(RuntimeError):
    """Stored evidence or its authenticated checkpoint cannot be trusted."""


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


@contextmanager
def _exclusive_file_lock(path: Path):
    """Serialize cooperating processes using a persistent lock file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        with os.fdopen(fd, "a+b") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    except BaseException:
        raise


class AnchorLedger:
    """
    Experimental ledger.

    The database, checkpoint and key are separate files, but may still share
    one security domain. This is not protection against full host compromise.
    """

    def __init__(
        self,
        database: str | Path,
        checkpoint: str | Path,
        key_file: str | Path,
    ):
        self.database = Path(database)
        self.checkpoint = Path(checkpoint)
        self.key_file = Path(key_file)
        self.lock = threading.RLock()
        self.lock_path = self.database.with_name(self.database.name + ".lock")
        # Last verified chain position (record_count, head_hash); see _quick_verify_unlocked.
        self._verified_tip = None
        self._quick_checks = 0

        for path in (self.database, self.checkpoint, self.key_file):
            path.parent.mkdir(parents=True, exist_ok=True)

        with self.lock, _exclusive_file_lock(self.lock_path):
            paths = (self.database, self.checkpoint, self.key_file)
            existed = tuple(p.exists() for p in paths)

            if any(existed) and not all(existed):
                raise IntegrityError(
                    "Incomplete ledger state: refusing implicit reinitialization"
                )

            if not any(existed):
                self._create_key_exclusive()

            self.key = self.key_file.read_bytes()
            if len(self.key) != 32:
                raise IntegrityError("Invalid checkpoint authentication key")

            self.db = sqlite3.connect(
                str(self.database), check_same_thread=False
            )
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA synchronous=FULL")

            try:
                if not any(existed):
                    self.db.execute("PRAGMA journal_mode=DELETE")
                    self.db.execute("""
                        CREATE TABLE evidence (
                            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                            event_id TEXT NOT NULL UNIQUE,
                            summary TEXT NOT NULL,
                            previous_hash TEXT NOT NULL,
                            record_hash TEXT NOT NULL
                        )
                    """)
                    self.db.commit()
                    self._write_checkpoint(0, ZERO_HASH)

                self._verify_or_raise_unlocked(full=True)
            except BaseException:
                self.db.close()
                raise

    def _create_key_exclusive(self) -> None:
        # Exclusive creation prevents accidental overwriting of an existing key.
        fd = os.open(
            str(self.key_file),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        with os.fdopen(fd, "wb") as stream:
            stream.write(secrets.token_bytes(32))
            stream.flush()
            os.fsync(stream.fileno())

    def _checkpoint_payload(self, sequence: int, last_hash: str) -> dict:
        return {
            "version": 1,
            "sequence": sequence,
            "last_hash": last_hash,
        }

    def _mac(self, payload: dict) -> str:
        return hmac.new(
            self.key, canonical(payload), hashlib.sha256
        ).hexdigest()

    def _write_checkpoint(self, sequence: int, last_hash: str) -> None:
        payload = self._checkpoint_payload(sequence, last_hash)
        document = {**payload, "mac": self._mac(payload)}
        self._atomic_write(self.checkpoint, canonical(document) + b"\n")

    @staticmethod
    def _atomic_write(path: Path, content: bytes) -> None:
        fd, temporary = tempfile.mkstemp(
            prefix=f".{path.name}.", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)

            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _read_checkpoint(self) -> dict:
        try:
            document = json.loads(self.checkpoint.read_text("utf-8"))
            payload = {
                "version": document["version"],
                "sequence": document["sequence"],
                "last_hash": document["last_hash"],
            }
            supplied_mac = document["mac"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise IntegrityError("Checkpoint is missing or malformed") from exc

        if payload["version"] != 1:
            raise IntegrityError("Unsupported checkpoint version")

        if not isinstance(payload["sequence"], int) or payload["sequence"] < 0:
            raise IntegrityError("Invalid checkpoint sequence")

        if not hmac.compare_digest(self._mac(payload), str(supplied_mac)):
            raise IntegrityError("Checkpoint authentication failed")

        return payload

    @staticmethod
    def _record_hash(sequence: int, event_id: str, summary: str,
                     previous_hash: str) -> str:
        return digest({
            "sequence": sequence,
            "event_id": event_id,
            "summary": summary,
            "previous_hash": previous_hash,
        })

    def _verify_unlocked(self) -> tuple[bool, int]:
        """Full verification of every record and the authenticated checkpoint."""
        self._verified_tip = None
        self._quick_checks = 0
        valid, count, head = self._full_chain_unlocked()
        if valid:
            self._verified_tip = (count, head)
        return valid, count

    def _quick_verify_unlocked(self) -> tuple[bool, int]:
        """Verify only what can have changed since the last verified tip.

        A full verify on every append made each anchoring cost O(ledger size):
        replaying a journal of N events at startup cost O(N^2) (about 50 s for
        3000 events). This check reads the HMAC-authenticated checkpoint, the row
        count, the remembered head record and every record after it. Anything
        unexpected falls back to the full verify, so a broken ledger still fails
        closed exactly as before. An edit to an older record in the middle of the
        chain is caught by the full verify: at open, by verify()/verify_or_raise(),
        by entries() (the SIS cross-check) and automatically every
        FULL_VERIFY_EVERY quick checks.
        """
        tip = self._verified_tip
        if tip is None or self._quick_checks >= FULL_VERIFY_EVERY:
            return self._verify_unlocked()
        self._quick_checks += 1
        count, head = tip
        try:
            checkpoint = self._read_checkpoint()
            total = self.db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
            if count:
                row = self.db.execute(
                    "SELECT * FROM evidence WHERE sequence = ?", (count,)
                ).fetchone()
                if row is None or not hmac.compare_digest(str(row["record_hash"]), head):
                    return self._verify_unlocked()
                recomputed = self._record_hash(
                    row["sequence"], row["event_id"], row["summary"], row["previous_hash"]
                )
                if not hmac.compare_digest(recomputed, head):
                    return self._verify_unlocked()
            newer = self.db.execute(
                "SELECT * FROM evidence WHERE sequence > ? ORDER BY sequence", (count,)
            ).fetchall()
            if total != count + len(newer):
                return self._verify_unlocked()
            previous, expected = head, count
            for row in newer:
                expected += 1
                if row["sequence"] != expected or row["previous_hash"] != previous:
                    return self._verify_unlocked()
                recomputed = self._record_hash(
                    row["sequence"], row["event_id"], row["summary"], previous
                )
                if not hmac.compare_digest(recomputed, row["record_hash"]):
                    return self._verify_unlocked()
                previous = recomputed
            if checkpoint["sequence"] != expected or checkpoint["last_hash"] != previous:
                return self._verify_unlocked()
            self._verified_tip = (expected, previous)
            return True, expected
        except (sqlite3.Error, IntegrityError, TypeError, ValueError):
            return self._verify_unlocked()

    def _full_chain_unlocked(self) -> tuple[bool, int, str]:
        try:
            checkpoint = self._read_checkpoint()
            previous = ZERO_HASH
            count = 0

            rows = self.db.execute(
                "SELECT * FROM evidence ORDER BY sequence"
            ).fetchall()

            for row in rows:
                record = dict(row)
                expected_sequence = count + 1

                if record["sequence"] != expected_sequence:
                    return False, count, previous
                if record["previous_hash"] != previous:
                    return False, count, previous

                expected_hash = self._record_hash(
                    record["sequence"],
                    record["event_id"],
                    record["summary"],
                    previous,
                )
                if not hmac.compare_digest(
                    expected_hash, record["record_hash"]
                ):
                    return False, count, previous

                previous = expected_hash
                count += 1

            if checkpoint["sequence"] != count:
                return False, count, previous
            if checkpoint["last_hash"] != previous:
                return False, count, previous

            return True, count, previous
        except (sqlite3.Error, IntegrityError, TypeError, ValueError):
            return False, 0, ZERO_HASH

    def verify(self) -> tuple[bool, int]:
        """Full verification (every record); also refreshes the quick-check tip."""
        with self.lock, _exclusive_file_lock(self.lock_path):
            return self._verify_unlocked()

    def _verify_or_raise_unlocked(self, full: bool = False) -> int:
        valid, count = self._verify_unlocked() if full else self._quick_verify_unlocked()
        if not valid:
            raise IntegrityError(
                "Ledger/checkpoint integrity verification failed"
            )
        return count

    def verify_or_raise(self) -> int:
        with self.lock, _exclusive_file_lock(self.lock_path):
            return self._verify_or_raise_unlocked(full=True)

    def head_anchor(self):
        """Return the verified chain head as a SIS Witness Anchor."""
        from core.sss.sis_witness import Anchor, ZERO_HASH as WITNESS_ZERO_HASH

        with self.lock, _exclusive_file_lock(self.lock_path):
            count = self._verify_or_raise_unlocked()
            row = self.db.execute(
                "SELECT sequence, record_hash FROM evidence "
                "ORDER BY sequence DESC LIMIT 1"
            ).fetchone()

            if row is None:
                return Anchor(0, WITNESS_ZERO_HASH)

            if row["sequence"] != count:
                raise IntegrityError("Ledger head sequence mismatch")

            return Anchor(row["sequence"], row["record_hash"])

    def append(self, event_id: str, summary: str) -> str:
        with self.lock, _exclusive_file_lock(self.lock_path):
            event_id = str(event_id).strip()
            summary = str(summary).strip()

            if not event_id or not summary:
                raise ValueError("event_id and summary are required")

            self._verify_or_raise_unlocked()

            existing = self.db.execute(
                "SELECT * FROM evidence WHERE event_id = ?", (event_id,)
            ).fetchone()
            if existing:
                if existing["summary"] != summary:
                    raise ValueError("Conflicting event redelivery")
                return existing["record_hash"]

            last = self.db.execute(
                "SELECT sequence, record_hash FROM evidence "
                "ORDER BY sequence DESC LIMIT 1"
            ).fetchone()

            sequence = (last["sequence"] + 1) if last else 1
            previous = last["record_hash"] if last else ZERO_HASH
            record_hash = self._record_hash(
                sequence, event_id, summary, previous
            )

            try:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute(
                    "INSERT INTO evidence "
                    "(sequence, event_id, summary, previous_hash, record_hash) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (sequence, event_id, summary, previous, record_hash),
                )
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

            # Fail closed if checkpoint writing fails after the DB commit.
            self._write_checkpoint(sequence, record_hash)
            self._verify_or_raise_unlocked()
            return record_hash

    def entries(self) -> list[tuple[str, str]]:
        """Verified (event_id, summary) pairs in ledger order."""
        with self.lock, _exclusive_file_lock(self.lock_path):
            # Audit path (SIS cross-check): always the full verification.
            self._verify_or_raise_unlocked(full=True)
            rows = self.db.execute(
                "SELECT event_id, summary FROM evidence ORDER BY sequence"
            ).fetchall()
        return [(row["event_id"], row["summary"]) for row in rows]

    def close(self) -> None:
        self.db.close()
