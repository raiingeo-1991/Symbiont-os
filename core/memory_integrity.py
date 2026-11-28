from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any, Dict, Optional


class MemoryIntegrityError(Exception):
    """Ошибка целостности MemoryVault."""


class MemoryIntegrity:
    """
    Read-only integrity layer for MemoryVault.

    MemoryVault remains the source of truth.
    This layer stores only record fingerprints in a separate manifest.
    """

    VERSION = "MEMORY-INTEGRITY/1"

    def __init__(self, vault, manifest_path):
        self.vault = vault
        self.manifest_path = Path(manifest_path)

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

        recall_count and last_recall are included intentionally:
        changing them is still a mutation of the stored record.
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
            "recall_count": int(record.recall_count),
            "last_recall": record.last_recall,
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

    def create_baseline(self) -> Dict[str, Any]:
        """Create the first trusted baseline without ever replacing one."""
        manifest = self.snapshot()
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        payload = self._canonical(manifest).encode("utf-8")
        try:
            fd = self.manifest_path.open("x", encoding="utf-8")
        except FileExistsError as exc:
            raise MemoryIntegrityError(
                "Memory Integrity baseline already exists; refusing to overwrite it"
            ) from exc
        try:
            fd.write(payload.decode("utf-8"))
            fd.flush()
            import os
            os.fsync(fd.fileno())
            try:
                os.chmod(self.manifest_path, 0o600)
            except OSError:
                pass
        except Exception:
            fd.close()
            try:
                self.manifest_path.unlink()
            except OSError:
                pass
            raise
        else:
            fd.close()
        return manifest

    def baseline_status(self) -> Dict[str, Any]:
        """Return a non-mutating baseline/integrity status."""
        if not self.manifest_path.is_file():
            return {
                "status": "BASELINE_MISSING",
                "valid": None,
                "baseline_created": False,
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
        return {
            "status": "VALID" if result.get("valid") else "INVALID",
            **result,
        }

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
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest.lower())
            ):
                raise MemoryIntegrityError(
                    f"Invalid SHA-256 fingerprint for memory record {memory_id}"
                )
        return data

    def verify(self) -> Dict[str, Any]:
        """
        Compare current MemoryVault against the persisted manifest.

        Read-only: MemoryVault and manifest are not modified.
        """
        expected = self.load_snapshot()
        current = self.snapshot()

        expected_records = expected["records"]
        current_records = current["records"]

        expected_ids = set(expected_records)
        current_ids = set(current_records)

        added = sorted(current_ids - expected_ids)
        removed = sorted(expected_ids - current_ids)

        changed = sorted(
            memory_id
            for memory_id in expected_ids & current_ids
            if expected_records[memory_id] != current_records[memory_id]
        )

        valid = not added and not removed and not changed

        return {
            "valid": valid,
            "expected_count": len(expected_records),
            "current_count": len(current_records),
            "added": added,
            "removed": removed,
            "changed": changed,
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
