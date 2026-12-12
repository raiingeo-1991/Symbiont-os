"""Explicit backup and restore helpers for PersistentShadowHistory."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile

from .persistent import PersistentShadowHistory


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_exclusive(source: Path, destination: Path) -> None:
    """Create destination exclusively; never overwrite an existing path."""
    fd = os.open(
        destination,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        with os.fdopen(fd, "wb") as target, source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
    except BaseException:
        try:
            destination.unlink()
        except FileNotFoundError:
            pass
        raise


def _copy_staged(source: Path, directory: Path, prefix: str) -> str:
    fd, name = tempfile.mkstemp(
        prefix=prefix, suffix=".tmp", dir=str(directory)
    )
    try:
        with os.fdopen(fd, "wb") as target, source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        return name
    except BaseException:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def create_backup(
    history: PersistentShadowHistory,
    destination: str | os.PathLike,
) -> dict:
    """Create and verify a backup without replacing an existing file."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    with history._locked():
        records = history._read_unlocked()
        verification = history._verify_records(records)
        if not verification["valid"]:
            raise ValueError(
                f"Source history is invalid: {verification['reason']}"
            )

        _copy_exclusive(history.path, destination)

    try:
        check = PersistentShadowHistory(
            destination, history.source_version
        ).verify()
        if not check["valid"]:
            raise ValueError("Backup verification failed")
    except BaseException:
        try:
            destination.unlink()
        except FileNotFoundError:
            pass
        raise

    return {
        "created": True,
        "path": str(destination),
        "sha256": _sha256_file(destination),
        "records": check["count"],
        "verified": True,
    }


def restore_backup(
    backup_path: str | os.PathLike,
    destination: str | os.PathLike,
    *,
    overwrite: bool = False,
) -> dict:
    """Restore a verified backup; overwrite requires explicit permission."""
    backup_path = Path(backup_path)
    destination = Path(destination)

    if not backup_path.is_file():
        raise FileNotFoundError(str(backup_path))

    verification = PersistentShadowHistory(backup_path).verify()
    if not verification["valid"]:
        raise ValueError(
            f"Backup history is invalid: {verification['reason']}"
        )

    destination.parent.mkdir(parents=True, exist_ok=True)

    if not overwrite:
        _copy_exclusive(backup_path, destination)
        try:
            staged = PersistentShadowHistory(destination).verify()
            if not staged["valid"]:
                raise ValueError("Restored file failed integrity verification")
        except BaseException:
            try:
                destination.unlink()
            except FileNotFoundError:
                pass
            raise
    else:
        temp_name = _copy_staged(
            backup_path, destination.parent, destination.name + "."
        )
        try:
            staged = PersistentShadowHistory(temp_name).verify()
            if not staged["valid"]:
                raise ValueError("Staged restore failed integrity verification")
            os.replace(temp_name, destination)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    return {
        "restored": True,
        "path": str(destination),
        "sha256": _sha256_file(destination),
        "records": verification["count"],
        "verified": True,
    }
