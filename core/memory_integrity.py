from __future__ import annotations

import json
import hashlib
import hmac
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.memory_record import SHOWN
from core.utils import same_secret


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
    * The owner may forget a record (Law, art. 8). His decision is a ledger
      line written before the record leaves the vault; a record that is gone
      without such a line stays an alarm.

    Seal (2026-12-10, Law art. 6 addition: independent evidence via SIS):

    The fingerprints above are plain SHA-256, so someone who knows the format
    could change a memory and recompute its fingerprint. The seal closes that:
    with a key derived from the SIS anchor key, every baseline fingerprint and
    every ledger line gets an HMAC, and the ledger length is sealed too. Without
    the key a rewritten fingerprint, a dropped or forged ledger line, a deleted
    seal or a shortened ledger is visible. The owner turns the seal on once
    («memory-integrity seal confirm»); after that Sim keeps it current itself.
    Limits: the key lives on the same device, so an attacker who also takes the
    key, or rolls the whole data folder back, is not caught here.
    """

    VERSION = "MEMORY-INTEGRITY/2"
    LEGACY_VERSIONS = ("MEMORY-INTEGRITY/1",)
    LEDGER_VERSION = "MEMORY-INTEGRITY-LEDGER/1"
    SEAL_VERSION = "MEMORY-INTEGRITY-SEAL/1"
    HEAD_VERSION = "MEMORY-INTEGRITY-HEAD/1"
    GENESIS = "0" * 64

    # Paths through which the Symbiont itself writes memories.
    TRUSTED_SOURCES = frozenset({
        "human", "owner", "symbiont", "internal", "reflection", "night_worker", SHOWN,
    })

    def __init__(
        self,
        vault,
        manifest_path,
        seal_key: Optional[bytes] = None,
        seal_required: Optional[Callable[[], bool]] = None,
    ):
        self.vault = vault
        self.manifest_path = Path(manifest_path)
        self.ledger_path = self.manifest_path.with_name(
            self.manifest_path.name + ".ledger.jsonl"
        )
        self.seal_path = self.manifest_path.with_name(
            self.manifest_path.name + ".seal"
        )
        self.head_path = self.manifest_path.with_name(
            self.manifest_path.name + ".head"
        )
        if seal_key is not None and len(bytes(seal_key)) < 32:
            raise MemoryIntegrityError("Seal key must be at least 32 bytes")
        self._seal_key = bytes(seal_key) if seal_key is not None else None
        # Tells whether a seal was ever made (journal / SIS-anchored evidence),
        # so a deleted seal file is an alarm and not "never sealed".
        self._seal_required = seal_required
        self._ledger_lock = threading.RLock()
        # Cache for record_new(): rebuilt from disk whenever either file changes
        # behind our back, so a write never trusts stale state.
        self._cache_key = None
        self._cache = None
        self._waiting, self._waiting_key = None, None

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
        if self.seal_path.exists() or self._seal_was_made():
            raise MemoryIntegrityError(
                "Memory was sealed but its baseline is gone; refusing to enroll "
                "a new baseline over it"
            )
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
            if self.seal_path.exists() or self._seal_was_made():
                return {
                    "status": "INVALID",
                    "valid": False,
                    "baseline_created": True,
                    "added": [], "removed": [], "changed": [], "forged": [],
                    "seal": {
                        "status": "BROKEN",
                        "problems": ["эталон памяти удалён, а печать есть"],
                    },
                }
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
        elif (result.get("seal") or {}).get("status") == "UNAVAILABLE":
            status = "SEAL_UNAVAILABLE"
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
            body = {
                key: value for key, value in entry.items()
                if key not in ("hash", "mac")
            }
            if (
                entry.get("version") != self.LEDGER_VERSION
                or entry.get("seq") != number
                or entry.get("prev") != previous
                or entry.get("decision") not in ("accepted", "pending", "forgotten")
                or not isinstance(entry.get("memory_id"), str)
                or not self._is_digest(entry.get("fingerprint"))
                or entry.get("hash") != self._digest(body)
                or ("mac" in entry and not self._is_digest(entry.get("mac")))
            ):
                raise MemoryIntegrityError(
                    f"Integrity ledger chain is broken at line {number}"
                )
            previous = entry["hash"]
            entries.append(entry)
        return entries

    def _ledger_state(self) -> Tuple[Dict[str, str], Dict[str, str]]:
        return self._state_from_entries(self._read_ledger())

    @staticmethod
    def _state_from_entries(entries) -> Tuple[Dict[str, str], Dict[str, str]]:
        accepted: Dict[str, str] = {}
        pending: Dict[str, str] = {}
        for entry in entries:
            memory_id = entry["memory_id"]
            if entry["decision"] == "accepted":
                accepted[memory_id] = entry["fingerprint"]
                pending.pop(memory_id, None)
            elif entry["decision"] == "forgotten":
                accepted.pop(memory_id, None)
                pending.pop(memory_id, None)
            else:
                pending[memory_id] = entry["fingerprint"]
        return accepted, pending

    @staticmethod
    def _forgotten_in(entries) -> set:
        return {entry["memory_id"] for entry in entries if entry["decision"] == "forgotten"}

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
            accepted, pending = self._state_from_entries(entries)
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
            if self._seal_key is not None:
                entry["mac"] = self._mac(self._entry_seal_payload(entry))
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
            elif decision == "forgotten":
                state["accepted"].pop(entry["memory_id"], None)
                state["pending"].pop(entry["memory_id"], None)
            else:
                state["pending"][entry["memory_id"]] = fingerprint
            state["count"] = entry["seq"]
            state["last_hash"] = entry["hash"]
            fresh = self._waiting is not None and self._waiting_key == self._cache_key[1]
            self._cache_key = (
                self._stat_key(self.manifest_path), self._stat_key(self.ledger_path),
            )
            if fresh:       # своя строка уже учтена: перечитывать всё из-за неё не нужно
                self._waiting, self._waiting_key = frozenset(state["pending"]), self._cache_key[1]
            if self._seal_key is not None and self.seal_path.exists():
                # The line carries its own MAC already; a crash before this
                # write only leaves the sealed length one line behind.
                self._write_head(entry["seq"], entry["hash"])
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
            if self._seal_key is None and (
                self.seal_path.exists() or self._seal_was_made()
            ):
                # Sealed memory, but the key (SIS) is unavailable: a line
                # without a MAC must not count as trusted. The owner decides.
                decision = "pending"
            self._append_ledger(
                memory_id, self.fingerprint(record), decision, "auto", record.source,
            )
            return decision

    def forget(self, records) -> None:
        """The owner decided to forget these records; call before they leave the vault."""
        if not self.is_enrolled():
            return
        with self._ledger_lock:
            if self._seal_key is None and (self.seal_path.exists() or self._seal_was_made()):
                # A line without a MAC would look forged, and the owner would get
                # a false alarm instead of a deletion.
                raise MemoryIntegrityError("Memory is sealed, but the seal key is unavailable")
            known = self._forgotten_in(self._read_ledger())
            for record in records:
                if record.memory_id not in known:
                    self._append_ledger(
                        record.memory_id, self.fingerprint(record), "forgotten", "owner", record.source,
                    )

    def unfinished_forgetting(self) -> List[str]:
        """Records the owner forgot that are still stored: the power went out in between."""
        if not self.is_enrolled():
            return []
        with self._ledger_lock:
            forgotten = self._forgotten_in(self._read_ledger())
        return sorted(memory_id for memory_id in forgotten if self.vault.get_by_id(memory_id) is not None)

    def pending_ids(self) -> List[str]:
        """Return IDs awaiting owner approval, with or without a baseline."""
        pending = set(self.vault.pending_memory_ids()) if hasattr(
            self.vault, "pending_memory_ids"
        ) else set()
        if self.is_enrolled():
            with self._ledger_lock:
                pending.update(self._waiting_in_ledger())
        return sorted(pending)

    def _waiting_in_ledger(self):
        """Спрашивают на каждый поиск, поэтому журнал перечитывается, только когда изменился."""
        key = self._stat_key(self.ledger_path)
        if self._waiting is None or key != self._waiting_key:
            _, waiting = self._ledger_state()
            self._waiting, self._waiting_key = frozenset(waiting), key
        return self._waiting

    def pending(self) -> List[Dict[str, Any]]:
        """Records waiting for the owner's confirmation."""
        pending_ids = self.pending_ids()
        items = []
        for memory_id in pending_ids:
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
        record = self.vault.get_by_id(memory_id)
        if record is None:
            raise MemoryIntegrityError(f"Memory {memory_id} no longer exists")

        with self._ledger_lock:
            ledger_pending = {}
            if self.is_enrolled():
                _, ledger_pending = self._ledger_state()
            if memory_id in ledger_pending:
                if self.fingerprint(record) != ledger_pending[memory_id]:
                    raise MemoryIntegrityError(
                        f"Memory {memory_id} changed while waiting for confirmation"
                    )
                self._append_ledger(
                    memory_id, ledger_pending[memory_id], "accepted", "owner", record.source,
                )

            try:
                self.vault.confirm_pending_memory(memory_id)
            except ValueError:
                if memory_id not in ledger_pending:
                    raise MemoryIntegrityError(
                        f"Memory {memory_id} is not waiting for confirmation"
                    )
        return self.baseline_status()

    # ------------------------------------------------------------------
    # Seal: HMAC with a key derived from the SIS anchor key
    # ------------------------------------------------------------------

    def _mac(self, value: Any) -> str:
        return hmac.new(
            self._seal_key, self._canonical(value).encode("utf-8"), hashlib.sha256
        ).hexdigest()

    @staticmethod
    def _entry_seal_payload(entry: Dict[str, Any]) -> Dict[str, Any]:
        """What a ledger line's MAC covers: its content, not its chain hash,
        so a forged line is pinpointed even when the chain was recomputed."""
        return {
            "purpose": "ledger-entry",
            "seq": entry.get("seq"),
            "memory_id": entry.get("memory_id"),
            "fingerprint": entry.get("fingerprint"),
            "decision": entry.get("decision"),
            "actor": entry.get("actor"),
            "source": entry.get("source"),
        }

    @staticmethod
    def _record_seal_payload(memory_id: str, fingerprint: str) -> Dict[str, Any]:
        return {
            "purpose": "baseline-record",
            "memory_id": memory_id,
            "fingerprint": fingerprint,
        }

    def _seal_was_made(self) -> bool:
        if self._seal_required is None:
            return False
        try:
            return bool(self._seal_required())
        except Exception:
            return False

    def is_sealed(self) -> bool:
        return self.seal_path.exists()

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _write_head(self, count: int, head: str) -> None:
        payload = {
            "purpose": "head",
            "version": self.HEAD_VERSION,
            "count": count,
            "head": head,
        }
        self._atomic_write(
            self.head_path, self._canonical(dict(payload, mac=self._mac(payload)))
        )

    def _read_signed(self, path: Path, what: str) -> Dict[str, Any]:
        if not path.exists():
            raise MemoryIntegrityError(f"{what} удалён(а)")
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            supplied = document.pop("mac")
        except Exception as exc:
            raise MemoryIntegrityError(f"{what} повреждён(а)") from exc
        if not isinstance(supplied, str) or not same_secret(
            supplied, self._mac(document)
        ):
            raise MemoryIntegrityError(
                f"{what}: подпись не совпадает — файл подделан или ключ SIS сменился"
            )
        return document

    def _read_seal(self) -> Dict[str, Any]:
        seal = self._read_signed(self.seal_path, "печать памяти")
        if (
            seal.get("purpose") != "seal"
            or seal.get("version") != self.SEAL_VERSION
            or not isinstance(seal.get("records"), dict)
            or not isinstance(seal.get("ledger_macs"), dict)
            or not isinstance(seal.get("ledger_count"), int)
            or not self._is_digest(seal.get("manifest_sha256"))
        ):
            raise MemoryIntegrityError("печать памяти: неизвестный формат")
        return seal

    def _read_head(self) -> Dict[str, Any]:
        head = self._read_signed(self.head_path, "голова журнала")
        if (
            head.get("purpose") != "head"
            or head.get("version") != self.HEAD_VERSION
            or not isinstance(head.get("count"), int)
        ):
            raise MemoryIntegrityError("голова журнала: неизвестный формат")
        return head

    def _check_seal(self, expected: Dict[str, Any], entries) -> Dict[str, Any]:
        """Read-only. Returns status, problems and the ids whose stored
        fingerprints were rewritten without the key ("forged")."""
        forged = set()
        problems: List[str] = []

        if not self.seal_path.exists():
            if self._seal_was_made():
                return {
                    "status": "MISSING",
                    "problems": ["печать памяти удалена, а журнал помнит, что она была"],
                    "forged": [],
                }
            if self._seal_key is not None:
                # Not sealed yet, but lines written with the key are still checked.
                for entry in entries:
                    mac = entry.get("mac")
                    if mac is not None and not same_secret(
                        mac, self._mac(self._entry_seal_payload(entry))
                    ):
                        forged.add(entry["memory_id"])
            if forged:
                problems.append(f"подделаны отпечатки: {len(forged)}")
            return {
                "status": "BROKEN" if forged else "UNSEALED",
                "problems": problems,
                "forged": sorted(forged),
            }

        if self._seal_key is None:
            return {
                "status": "UNAVAILABLE",
                "problems": ["нет ключа печати — SIS недоступен, печать не проверена"],
                "forged": [],
            }

        try:
            seal = self._read_seal()
        except MemoryIntegrityError as exc:
            return {"status": "BROKEN", "problems": [str(exc)], "forged": []}

        try:
            manifest_sha = hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()
        except OSError:
            manifest_sha = None
        if manifest_sha != seal["manifest_sha256"]:
            problems.append("эталон переписан после запечатывания")

        sealed_records = seal["records"]
        for memory_id, fingerprint in expected["records"].items():
            mac = sealed_records.get(memory_id)
            if not isinstance(mac, str) or not same_secret(
                mac, self._mac(self._record_seal_payload(memory_id, fingerprint))
            ):
                forged.add(memory_id)
        forged.update(set(sealed_records) - set(expected["records"]))

        sealed_count = seal["ledger_count"]
        sealed_macs = seal["ledger_macs"]
        for entry in entries:
            if entry["seq"] <= sealed_count:
                mac = sealed_macs.get(str(entry["seq"]))
            else:
                mac = entry.get("mac")
            if mac is None:
                if entry["decision"] == "pending":
                    # Unsealed, but it waits for the owner anyway.
                    continue
                forged.add(entry["memory_id"])
            elif not same_secret(
                str(mac), self._mac(self._entry_seal_payload(entry))
            ):
                forged.add(entry["memory_id"])

        try:
            head = self._read_head()
        except MemoryIntegrityError as exc:
            problems.append(str(exc))
            head = None
        known_length = max(sealed_count, head["count"] if head else 0)
        if len(entries) < known_length:
            problems.append(
                f"журнал укорочен: было строк {known_length}, осталось {len(entries)}"
            )
        else:
            if sealed_count and entries[sealed_count - 1]["hash"] != seal.get("ledger_head"):
                problems.append("цепочка журнала переписана")
            if head and head["count"] and entries[head["count"] - 1]["hash"] != head.get("head"):
                problems.append("цепочка журнала переписана")
        if head and head["count"] < sealed_count:
            problems.append("голова журнала старше печати")

        if forged:
            problems.insert(0, f"подделаны отпечатки: {len(forged)}")
        return {
            "status": "BROKEN" if (forged or problems) else "SEALED",
            "problems": list(dict.fromkeys(problems)),
            "forged": sorted(forged),
            "sealed_records": len(sealed_records),
            "sealed_ledger_lines": sealed_count,
        }

    def seal(self, allow_broken: bool = False) -> Dict[str, Any]:
        """Owner: seal the current memory with the SIS-derived key.

        Refuses when the memory does not match its baseline. Resealing over a
        broken seal needs ``allow_broken`` — the owner's explicit decision,
        because it makes the forged records trusted.
        """
        if self._seal_key is None:
            raise MemoryIntegrityError("Seal key unavailable: SIS is off")
        if not self.is_enrolled():
            raise MemoryIntegrityError("No current baseline to seal")
        with self._ledger_lock:
            result = self.verify()
            if result["added"] or result["removed"] or result["changed"]:
                raise MemoryIntegrityError(
                    "Memory does not match its baseline; refusing to seal it"
                )
            seal_state = result["seal"]
            broken = bool(result["forged"]) or seal_state["status"] in ("BROKEN", "MISSING")
            if broken and not allow_broken:
                raise MemoryIntegrityError(
                    "Existing seal is broken; resealing needs the owner's explicit confirmation"
                )
            manifest_raw = self.manifest_path.read_bytes()
            manifest = self.load_snapshot()
            entries = self._read_ledger()
            payload = {
                "purpose": "seal",
                "version": self.SEAL_VERSION,
                "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
                "records": {
                    memory_id: self._mac(self._record_seal_payload(memory_id, fingerprint))
                    for memory_id, fingerprint in sorted(manifest["records"].items())
                },
                "ledger_count": len(entries),
                "ledger_head": entries[-1]["hash"] if entries else self.GENESIS,
                "ledger_macs": {
                    str(entry["seq"]): self._mac(self._entry_seal_payload(entry))
                    for entry in entries
                },
            }
            self._atomic_write(
                self.seal_path, self._canonical(dict(payload, mac=self._mac(payload)))
            )
            self._write_head(payload["ledger_count"], payload["ledger_head"])
            return {
                "sealed_records": len(payload["records"]),
                "sealed_ledger_lines": payload["ledger_count"],
                "manifest_sha256": payload["manifest_sha256"],
                "resealed_over_broken": broken,
                "resealed_forged": list(result["forged"]),
            }

    # ------------------------------------------------------------------
    # Verification
    # ------------------------------------------------------------------

    def verify(self) -> Dict[str, Any]:
        """
        Compare current MemoryVault against the baseline and the ledger.

        Read-only: MemoryVault, manifest and ledger are not modified.
        """
        expected = self.load_snapshot()
        entries = self._read_ledger()
        accepted, pending = self._state_from_entries(entries)
        current = self.snapshot()

        forgotten = self._forgotten_in(entries)
        trusted_records = {
            memory_id: digest
            for memory_id, digest in expected["records"].items()
            if memory_id not in forgotten
        }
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

        seal = self._check_seal(expected, entries)
        forged = seal.pop("forged")

        valid = not added and not removed and not changed and not forged
        if seal["status"] in ("MISSING", "BROKEN"):
            valid = False

        return {
            "valid": valid,
            "expected_count": len(trusted_records),
            "current_count": len(current_records),
            "added": added,
            "removed": removed,
            "changed": changed,
            "forged": forged,
            "pending": sorted(pending_records),
            "accepted_after_baseline": accepted_after_baseline,
            "forgotten": len(forgotten),
            "seal": seal,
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
