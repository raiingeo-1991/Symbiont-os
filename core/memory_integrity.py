from __future__ import annotations

import json
import hashlib
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class MemoryIntegrityError(Exception):
    """Ошибка целостности MemoryVault."""


class MemoryIntegrity:
    """
    Read-only integrity layer for MemoryVault.

    MemoryVault remains the source of truth.
    This layer stores only record fingerprints in a separate manifest.

    Owner's design (2026-12-09):

    * A stored memory is immutable. Only its weight in search may change
      (recall_count, last_recall), so those fields are not fingerprinted.
    * Memory is alive: the baseline is written once and never replaced, and
      every later record is appended to a hash-chained ledger instead.
    * Hybrid trust: records the Symbiont writes itself through its own paths
      are accepted automatically; records from outside (import, sync,
      microphone) wait for the owner's confirmation.
    * Tampering is an alarm, not a question: a changed, missing or unknown
      record makes the memory INVALID.
    """

    VERSION = "MEMORY-INTEGRITY/2"
    LEGACY_VERSIONS = ("MEMORY-INTEGRITY/1",)
    LEDGER_VERSION = "MEMORY-INTEGRITY-LEDGER/1"
    GENESIS = "0" * 64

    # Paths through which the Symbiont itself writes memories.
    TRUSTED_SOURCES = frozenset({
        "human", "owner", "symbiont", "internal", "reflection", "night_worker",
    })

    def __init__(self, vault, manifest_path):
        self.vault = vault
        self.manifest_path = Path(manifest_path)
        self.ledger_path = self.manifest_path.with_name(
            self.manifest_path.name + ".ledger.jsonl"
        )
        self._ledger_lock = threading.RLock()
        # Cache for record_new(): rebuilt from disk whenever either file changes
        # behind our back, so a write never trusts stale state.
        self._cache_key = None
        self._cache = None

    # ------------------------------------------------------------------
    # Fingerprints
    # ------------------------------------------------------------------

    @staticmethod
    def _canonical(value: Any) -> str:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    @classmethod
    def _digest(cls, value: Any) -> str:
        return hashlib.sha256(
            cls._canonical(value).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _record_payload(record) -> Dict[str, Any]:
        """
        Fields that define the actual MemoryVault record.

        recall_count and last_recall are deliberately excluded: they are the
        record's weight in search, which changes on every recall by design.
        Everything else is the memory itself and must never change.
        """
        return {
            "memory_id": record.memory_id,
            "text": record.text,
            "kind": record.kind,
            "importance": record.importance,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "source": record.source,
            "project": record.project,
            "tags": list(record.tags),
            "metadata": dict(record.metadata),
        }

    def fingerprint(self, record) -> str:
        return self._digest(self._record_payload(record))

    def snapshot(self) -> Dict[str, Any]:
        """
        Build a complete integrity manifest from current MemoryVault state.

        Does not modify MemoryVault.
        """
        records = self.vault.all_memories(limit=None)

        entries = {}
        for record in records:
            entries[record.memory_id] = self.fingerprint(record)

        return {
            "version": self.VERSION,
            "memory_count": len(entries),
            "records": dict(sorted(entries.items())),
        }

    # ------------------------------------------------------------------
    # Baseline (written once, never replaced)
    # ------------------------------------------------------------------

    def _write_new_file(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = path.open("x", encoding="utf-8")
        except FileExistsError as exc:
            raise MemoryIntegrityError(
                "Memory Integrity baseline already exists; refusing to overwrite it"
            ) from exc
        try:
            fd.write(text)
            fd.flush()
            os.fsync(fd.fileno())
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:
            fd.close()
            try:
                path.unlink()
            except OSError:
                pass
            raise
        else:
            fd.close()

    def create_baseline(self) -> Dict[str, Any]:
        """Create the first trusted baseline without ever replacing one."""
        manifest = self.snapshot()
        self._write_new_file(self.manifest_path, self._canonical(manifest))
        return manifest

    def _baseline_version(self) -> Optional[str]:
        key = self._stat_key(self.manifest_path)
        if key is None:
            return None
        cached = getattr(self, "_version_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        version = data.get("version") if isinstance(data, dict) else None
        self._version_cache = (key, version)
        return version

    def is_enrolled(self) -> bool:
        """True when a current-version baseline exists."""
        return self._baseline_version() == self.VERSION

    def upgrade_baseline(self) -> Dict[str, Any]:
        """Owner-triggered move from a legacy baseline to the current format.

        The legacy file is kept next to the new one, never deleted or
        rewritten. The owner confirms the current memory as the new baseline.
        """
        version = self._baseline_version()
        if version not in self.LEGACY_VERSIONS:
            raise MemoryIntegrityError(
                "No legacy Memory Integrity baseline to upgrade"
            )
        archive = self.manifest_path.with_name(
            self.manifest_path.name + "." + version.split("/")[-1].lower() + ".archive"
        )
        if archive.exists():
            raise MemoryIntegrityError(
                f"Legacy baseline archive already exists: {archive.name}"
            )
        os.replace(self.manifest_path, archive)
        try:
            return self.create_baseline()
        except Exception:
            os.replace(archive, self.manifest_path)
            raise

    def baseline_status(self) -> Dict[str, Any]:
        """Return a non-mutating baseline/integrity status."""
        if not self.manifest_path.is_file():
            return {
                "status": "BASELINE_MISSING",
                "valid": None,
                "baseline_created": False,
            }
        if self._baseline_version() in self.LEGACY_VERSIONS:
            return {
                "status": "BASELINE_OUTDATED",
                "valid": None,
                "baseline_created": True,
                "hint": "owner upgrade required: memory-integrity upgrade confirm",
            }
        try:
            result = self.verify()
        except Exception as exc:
            return {
                "status": "INVALID",
                "valid": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        if not result.get("valid"):
            status = "INVALID"
        elif result.get("pending"):
            status = "PENDING_CONFIRMATION"
        else:
            status = "VALID"
        return {"status": status, **result}

    def save_snapshot(self) -> Dict[str, Any]:
        manifest = self.snapshot()

        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.manifest_path.with_suffix(
            self.manifest_path.suffix + ".tmp"
        )

        temporary.write_text(
            self._canonical(manifest),
            encoding="utf-8",
        )

        temporary.replace(self.manifest_path)
        return manifest

    def load_snapshot(self) -> Dict[str, Any]:
        if not self.manifest_path.exists():
            raise MemoryIntegrityError(
                "Memory Integrity manifest отсутствует"
            )

        try:
            data = json.loads(
                self.manifest_path.read_text(encoding="utf-8")
            )
        except Exception as exc:
            raise MemoryIntegrityError(
                f"Не удалось прочитать manifest: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise MemoryIntegrityError("Memory Integrity manifest must be an object")
        if data.get("version") in self.LEGACY_VERSIONS:
            raise MemoryIntegrityError(
                "Memory Integrity baseline is outdated; owner upgrade required"
            )
        if data.get("version") != self.VERSION:
            raise MemoryIntegrityError(
                "Неподдерживаемая версия Memory Integrity manifest"
            )
        records = data.get("records")
        if not isinstance(records, dict):
            raise MemoryIntegrityError(
                "Повреждён формат Memory Integrity manifest"
            )
        if data.get("memory_count") != len(records):
            raise MemoryIntegrityError(
                "Memory Integrity manifest count does not match its records"
            )
        for memory_id, digest in records.items():
            if not isinstance(memory_id, str) or not memory_id:
                raise MemoryIntegrityError("Invalid memory ID in manifest")
            if not self._is_digest(digest):
                raise MemoryIntegrityError(
                    f"Invalid SHA-256 fingerprint for memory record {memory_id}"
                )
        return data

    @staticmethod
    def _is_digest(value: Any) -> bool:
        return (
            isinstance(value, str)
            and len(value) == 64
            and all(char in "0123456789abcdef" for char in value)
        )

    # ------------------------------------------------------------------
    # Ledger of records added after the baseline (append-only, hash-chained)
    # ------------------------------------------------------------------

    def _read_ledger(self) -> List[Dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        try:
            lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        except Exception as exc:
            raise MemoryIntegrityError(f"Не удалось прочитать ledger: {exc}") from exc
        entries = []
        previous = self.GENESIS
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                raise MemoryIntegrityError(f"Empty line in integrity ledger at {number}")
            try:
                entry = json.loads(line)
            except Exception as exc:
                raise MemoryIntegrityError(
                    f"Integrity ledger line {number} is not JSON"
                ) from exc
            if not isinstance(entry, dict):
                raise MemoryIntegrityError(f"Integrity ledger line {number} is not an object")
            body = {key: value for key, value in entry.items() if key != "hash"}
            if (
                entry.get("version") != self.LEDGER_VERSION
                or entry.get("seq") != number
                or entry.get("prev") != previous
                or entry.get("decision") not in ("accepted", "pending")
                or not isinstance(entry.get("memory_id"), str)
                or not self._is_digest(entry.get("fingerprint"))
                or entry.get("hash") != self._digest(body)
            ):
                raise MemoryIntegrityError(
                    f"Integrity ledger chain is broken at line {number}"
                )
            previous = entry["hash"]
            entries.append(entry)
        return entries

    def _ledger_state(self) -> Tuple[Dict[str, str], Dict[str, str]]:
        accepted: Dict[str, str] = {}
        pending: Dict[str, str] = {}
        for entry in self._read_ledger():
            memory_id = entry["memory_id"]
            if entry["decision"] == "accepted":
                accepted[memory_id] = entry["fingerprint"]
                pending.pop(memory_id, None)
            else:
                pending[memory_id] = entry["fingerprint"]
        return accepted, pending

    @staticmethod
    def _stat_key(path: Path):
        try:
            stat = path.stat()
        except FileNotFoundError:
            return None
        return (stat.st_size, stat.st_mtime_ns)

    def _cached_state(self) -> Dict[str, Any]:
        """Known ids and the ledger tail, re-read only when a file changed."""
        key = (self._stat_key(self.manifest_path), self._stat_key(self.ledger_path))
        if self._cache is None or key != self._cache_key:
            entries = self._read_ledger()
            accepted, pending = {}, {}
            for entry in entries:
                if entry["decision"] == "accepted":
                    accepted[entry["memory_id"]] = entry["fingerprint"]
                    pending.pop(entry["memory_id"], None)
                else:
                    pending[entry["memory_id"]] = entry["fingerprint"]
            self._cache = {
                "baseline_ids": set(self.load_snapshot()["records"]),
                "accepted": accepted,
                "pending": pending,
                "count": len(entries),
                "last_hash": entries[-1]["hash"] if entries else self.GENESIS,
            }
            self._cache_key = key
        return self._cache

    def _append_ledger(self, memory_id, fingerprint, decision, actor, source) -> Dict[str, Any]:
        with self._ledger_lock:
            state = self._cached_state()
            body = {
                "version": self.LEDGER_VERSION,
                "seq": state["count"] + 1,
                "prev": state["last_hash"],
                "memory_id": str(memory_id),
                "fingerprint": fingerprint,
                "decision": decision,
                "actor": actor,
                "source": source,
            }
            entry = dict(body, hash=self._digest(body))
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(self._canonical(entry) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(self.ledger_path, 0o600)
            except OSError:
                pass
            if decision == "accepted":
                state["accepted"][entry["memory_id"]] = fingerprint
                state["pending"].pop(entry["memory_id"], None)
            else:
                state["pending"][entry["memory_id"]] = fingerprint
            state["count"] = entry["seq"]
            state["last_hash"] = entry["hash"]
            self._cache_key = (
                self._stat_key(self.manifest_path), self._stat_key(self.ledger_path),
            )
            return entry

    def record_new(self, record, trusted: bool) -> Optional[str]:
        """Register a record committed after the baseline.

        Returns ``"accepted"``, ``"pending"`` or ``None`` when nothing was
        recorded (no current baseline yet, or the record is already known).
        """
        if not self.is_enrolled():
            return None
        with self._ledger_lock:
            state = self._cached_state()
            memory_id = record.memory_id
            if (
                memory_id in state["baseline_ids"]
                or memory_id in state["accepted"]
                or memory_id in state["pending"]
            ):
                return None
            decision = "accepted" if trusted else "pending"
            self._append_ledger(
                memory_id, self.fingerprint(record), decision, "auto", record.source,
            )
            return decision

    def pending(self) -> List[Dict[str, Any]]:
        """Records waiting for the owner's confirmation."""
        if not self.is_enrolled():
            return []
        _, pending = self._ledger_state()
        items = []
        for memory_id in sorted(pending):
            record = self.vault.get_by_id(memory_id)
            items.append({
                "memory_id": memory_id,
                "source": record.source if record else None,
                "text": record.text if record else None,
            })
        return items

    def confirm_pending(self, memory_id) -> Dict[str, Any]:
        """Owner confirms: «да, это моя память»."""
        memory_id = str(memory_id)
        with self._ledger_lock:
            _, pending = self._ledger_state()
            if memory_id not in pending:
                raise MemoryIntegrityError(
                    f"Memory {memory_id} is not waiting for confirmation"
                )
            record = self.vault.get_by_id(memory_id)
            if record is None:
                raise MemoryIntegrityError(f"Memory {memory_id} no longer exists")
            if self.fingerprint(record) != pending[memory_id]:
                raise MemoryIntegrityError(
                    f"Memory {memory_id} changed while waiting for confirmation"
                )
            self._append_ledger(
                memory_id, pending[memory_id], "accepted", "owner", record.source,
            )
        return self.baseline_status()

    # ------------------------------------------------------------------
    # Verification
    # ------------------------------------------------------------------

    def verify(self) -> Dict[str, Any]:
        """
        Compare current MemoryVault against the baseline and the ledger.

        Read-only: MemoryVault, manifest and ledger are not modified.
        """
        expected = self.load_snapshot()
        accepted, pending = self._ledger_state()
        current = self.snapshot()

        trusted_records = dict(expected["records"])
        accepted_after_baseline = 0
        for memory_id, digest in accepted.items():
            if memory_id not in trusted_records:
                trusted_records[memory_id] = digest
                accepted_after_baseline += 1
        pending_records = {
            memory_id: digest
            for memory_id, digest in pending.items()
            if memory_id not in trusted_records
        }
        current_records = current["records"]

        known = {**pending_records, **trusted_records}
        current_ids = set(current_records)
        known_ids = set(known)

        added = sorted(current_ids - known_ids)
        removed = sorted(known_ids - current_ids)
        changed = sorted(
            memory_id
            for memory_id in known_ids & current_ids
            if known[memory_id] != current_records[memory_id]
        )

        valid = not added and not removed and not changed

        return {
            "valid": valid,
            "expected_count": len(trusted_records),
            "current_count": len(current_records),
            "added": added,
            "removed": removed,
            "changed": changed,
            "pending": sorted(pending_records),
            "accepted_after_baseline": accepted_after_baseline,
            "version": self.VERSION,
        }

    def assert_valid(self) -> Dict[str, Any]:
        result = self.verify()

        if not result["valid"]:
            raise MemoryIntegrityError(
                "MemoryVault integrity check failed: "
                + json.dumps(
                    result,
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )

        return result
