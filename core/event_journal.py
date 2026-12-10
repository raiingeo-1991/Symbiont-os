"""Append-only hash-chained event journal (extracted from symbiont_core.py)."""

from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from core.utils import atomic_write, canonical_json, digest, now_iso


class JournalIntegrityError(ValueError):
    """The journal's verified history is broken, cut or rolled back.

    A protective refusal: nothing is appended over a damaged history. Subclass
    of ValueError so existing callers keep working.
    """


class EventJournal:
    """Append-only hash-chained journal that fails closed on corruption.

    The hash chain detects accidental/tamper changes only when the attacker
    cannot rewrite the complete chain. It is not a signature or trust anchor.
    """

    GENESIS_HASH = "0" * 64

    HIGH_WATER_VERSION = 1

    def __init__(self, path: Path):
        self.path = Path(path)
        # Remembers how long the verified history was. A journal that is later
        # missing, emptied or cut back at a line boundary is a rollback, not a
        # fresh start (Law, article 17: the history of events is continuous).
        self.high_water_path = self.path.with_name(self.path.name + ".highwater")
        self.high_water_created = False
        self.lock = threading.RLock()
        self._listeners = []
        self._listener_error_count = 0
        self._last_listener_error = None
        self._integrity_error = None
        self._verified_stat = None
        self._event_count = 0
        self._last_event_hash = self._last_hash()

    def add_listener(self, listener, replay_existing=False):
        """Register an observer, optionally replaying verified history."""
        with self.lock:
            if replay_existing:
                valid, _ = self.verify()
                if not valid:
                    raise JournalIntegrityError(
                        "Core EventJournal integrity check failed; refusing replay"
                    )
                for event in self.all_events():
                    listener(event)

            if listener not in self._listeners:
                self._listeners.append(listener)
            return listener

    def remove_listener(self, listener):
        """Unregister an observer; return whether it was registered."""
        with self.lock:
            try:
                self._listeners.remove(listener)
            except ValueError:
                return False
            return True

    def _read_verified_events(self):
        events = []
        previous = self.GENESIS_HASH
        if not self.path.exists():
            self._check_high_water(events)
            return events
        with self.path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise JournalIntegrityError(
                        f"Malformed EventJournal line {line_number}"
                    ) from exc
                if not isinstance(event, dict):
                    raise JournalIntegrityError(f"Invalid EventJournal record at line {line_number}")
                if event.get("previous") != previous:
                    raise JournalIntegrityError(f"EventJournal chain break at line {line_number}")
                saved_hash = event.get("hash")
                unsigned = dict(event)
                unsigned.pop("hash", None)
                if not isinstance(saved_hash, str) or digest(unsigned) != saved_hash:
                    raise JournalIntegrityError(f"EventJournal hash mismatch at line {line_number}")
                previous = saved_hash
                events.append(event)
        self._check_high_water(events)
        return events

    def _read_high_water(self):
        if not self.high_water_path.exists():
            return None
        try:
            data = json.loads(self.high_water_path.read_text(encoding="utf-8"))
            count = int(data["count"])
            last_hash = str(data["last_hash"])
        except Exception as exc:
            raise JournalIntegrityError("EventJournal high-water anchor is invalid") from exc
        if count < 0 or (count > 0 and len(last_hash) != 64):
            raise JournalIntegrityError("EventJournal high-water anchor is invalid")
        return count, last_hash

    def _check_high_water(self, events):
        mark = self._read_high_water()
        if mark is None:
            return
        count, last_hash = mark
        if len(events) < count:
            raise JournalIntegrityError(
                f"EventJournal holds {len(events)} events but {count} were recorded: "
                "history was deleted or rolled back"
            )
        if count and events[count - 1].get("hash") != last_hash:
            raise JournalIntegrityError("EventJournal history differs from its high-water anchor")

    def _write_high_water(self, count, last_hash):
        atomic_write(self.high_water_path, json.dumps(
            {"version": self.HIGH_WATER_VERSION, "count": count, "last_hash": last_hash},
            sort_keys=True,
        ))

    def _last_hash(self):
        try:
            # Read and stat under the shared process lock. Without it another
            # process can append between the read and the stat, so this
            # journal would remember the newer file state with an older last
            # hash, skip its re-read on append and fork the chain.
            with self._process_lock(exclusive=False):
                events = self._read_verified_events()
                self._event_count = len(events)
                self._verified_stat = self._stat_signature()
        except (OSError, ValueError) as exc:
            self._integrity_error = f"{type(exc).__name__}: {exc}"
            return self.GENESIS_HASH
        if events and not self.high_water_path.exists():
            # Existing journal from before the anchor existed: anchor what is
            # verified now (first use), so later rollbacks become visible.
            try:
                with self._process_lock(exclusive=True):
                    if not self.high_water_path.exists():
                        self._write_high_water(len(events), events[-1]["hash"])
                        self.high_water_created = True
            except OSError:
                pass
        return events[-1].get("hash", self.GENESIS_HASH) if events else self.GENESIS_HASH

    def _stat_signature(self):
        try:
            stat = self.path.stat()
            # Detect ordinary in-place rewrites even when size and mtime are restored.
            return (
                stat.st_dev,
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                getattr(stat, "st_ctime_ns", int(stat.st_ctime * 1_000_000_000)),
            )
        except FileNotFoundError:
            return (0, 0)

    def _process_lock(self, exclusive=True):
        """Return an OS-level lock context for cooperating processes."""
        class _Lock:
            def __init__(self, path, exclusive):
                self.path = path
                self.exclusive = exclusive
                self.stream = None
            def __enter__(self):
                if fcntl is not None:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self.stream = self.path.open("a+")
                    mode = fcntl.LOCK_EX if self.exclusive else fcntl.LOCK_SH
                    fcntl.flock(self.stream.fileno(), mode)
                return self
            def __exit__(self, exc_type, exc, tb):
                if self.stream is not None:
                    try:
                        fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
                    finally:
                        self.stream.close()
        return _Lock(self.path.with_suffix(self.path.suffix + ".lock"), exclusive)

    def append(self, event_type, payload):
        with self.lock, self._process_lock(exclusive=True):
            # Refresh from disk while holding the process lock. This prevents
            # two independent Core processes from appending the same predecessor.
            current_stat = self._stat_signature()
            if self._integrity_error is not None or self._verified_stat != current_stat:
                try:
                    events = self._read_verified_events()
                    self._last_event_hash = events[-1]["hash"] if events else self.GENESIS_HASH
                    self._event_count = len(events)
                    self._verified_stat = self._stat_signature()
                    self._integrity_error = None
                except (OSError, ValueError) as exc:
                    self._integrity_error = f"{type(exc).__name__}: {exc}"
                    raise JournalIntegrityError(
                        "EventJournal is corrupt; append disabled: " + self._integrity_error
                    ) from exc
            event = {
                "event_id": uuid.uuid4().hex,
                "time": now_iso(),
                "type": event_type,
                "payload": payload,
                "previous": self._last_event_hash,
            }
            event["hash"] = digest(event)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(canonical_json(event) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

            self._last_event_hash = event["hash"]
            self._event_count += 1
            self._verified_stat = self._stat_signature()
            # The line is durable first; a crash before this leaves the anchor
            # one event behind, which is accepted (journal longer than anchor).
            self._write_high_water(self._event_count, event["hash"])
            for listener in tuple(self._listeners):
                try:
                    listener(event)
                except Exception as exc:
                    self._listener_error_count += 1
                    self._last_listener_error = {
                        "listener": getattr(listener, "__qualname__", type(listener).__name__),
                        "event_id": event.get("event_id"),
                        "event_type": event.get("type"),
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    }
            return event

    def verify(self):
        with self.lock, self._process_lock(exclusive=False):
            current_stat = self._stat_signature()
            if (
                self._integrity_error is None
                and self._verified_stat == current_stat
            ):
                return True, self._event_count
            try:
                events = self._read_verified_events()
            except (OSError, ValueError) as exc:
                self._integrity_error = f"{type(exc).__name__}: {exc}"
                return False, 0
            self._integrity_error = None
            self._event_count = len(events)
            self._last_event_hash = events[-1]["hash"] if events else self.GENESIS_HASH
            self._verified_stat = self._stat_signature()
            return True, self._event_count

    def all_events(self):
        with self.lock, self._process_lock(exclusive=False):
            try:
                events = self._read_verified_events()
            except (OSError, ValueError) as exc:
                self._integrity_error = f"{type(exc).__name__}: {exc}"
                raise JournalIntegrityError(
                    "EventJournal integrity check failed; refusing partial history"
                ) from exc
            self._integrity_error = None
            self._event_count = len(events)
            self._last_event_hash = events[-1]["hash"] if events else self.GENESIS_HASH
            self._verified_stat = self._stat_signature()
            return events
