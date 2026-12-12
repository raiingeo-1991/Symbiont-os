"""Перенос симбионта на новое устройство («устройство — не симбионт»).

Выгрузка (на старом устройстве, внутри работающего симбионта):
    вся папка данных → архив → шифрование паролем владельца → один файл .symtr
    Старое устройство помечается «передан»: дальше команды на нём отключены,
    чтобы не появилось два живых симбионта с одной личностью (развилка).

Загрузка (на новом устройстве, ДО первого запуска):
    python symbiont_core.py --import-transfer <файл>
    проверка пароля и целостности → распаковка в пустую папку данных →
    новое устройство становится главным, старое записано как переданное.

Шифрование — только стандартная библиотека Python (на телефоне и ноутбуке
нет общих криптобиблиотек):
    ключи      PBKDF2-HMAC-SHA256(пароль, соль), 300 000 итераций → 64 байта
    шифр       поток HMAC-SHA512(ключ, nonce || номер блока) XOR данные
    целостность HMAC-SHA256 по заголовку и шифртексту (encrypt-then-MAC)
Неверный пароль и любая порча файла дают одну и ту же ошибку до распаковки.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import secrets
import shutil
import sqlite3
import tarfile
import tempfile
import uuid
from pathlib import Path, PurePosixPath

from core.utils import atomic_write, now_iso

MAGIC = b"SYMTR1\n"
FORMAT_VERSION = 1
PBKDF2_ITERATIONS = 300_000
MIN_PASSPHRASE = 8
MARKER_OUT = "transfer_out.json"
MARKER_IN = "transfer_in.json"
MANIFEST = "TRANSFER_MANIFEST.json"
MAX_ARCHIVE_BYTES = 2_000_000_000
# Не переносятся: блокировки, временные файлы, старые выгрузки, сами маркеры.
SKIP_SUFFIXES = (".lock", ".tmp")
SKIP_NAMES = {MARKER_OUT, MARKER_IN, "sync_export.json"}


class TransferError(RuntimeError):
    """Перенос невозможен — понятная причина в тексте."""


# ------------------------------------------------------------------ crypto

def _keys(passphrase: str, salt: bytes, iterations: int):
    raw = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=64)
    return raw[:32], raw[32:]


def _keystream_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    block = 64
    view = memoryview(data)
    for counter, start in enumerate(range(0, len(data), block)):
        ks = hmac.digest(key, nonce + counter.to_bytes(8, "big"), "sha512")
        chunk = view[start:start + block]
        n = len(chunk)
        out[start:start + n] = (int.from_bytes(chunk, "big") ^ int.from_bytes(ks[:n], "big")).to_bytes(n, "big")
    return bytes(out)


def encrypt(plaintext: bytes, passphrase: str, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    check_passphrase(passphrase)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(16)
    enc_key, mac_key = _keys(passphrase, salt, iterations)
    header = json.dumps({"v": FORMAT_VERSION, "kdf": "pbkdf2-sha256", "it": iterations,
                         "salt": salt.hex(), "nonce": nonce.hex()}, sort_keys=True).encode() + b"\n"
    body = _keystream_xor(enc_key, nonce, plaintext)
    tag = hmac.digest(mac_key, MAGIC + header + body, "sha256")
    return MAGIC + header + body + tag


def decrypt(blob: bytes, passphrase: str) -> bytes:
    bad = TransferError("Неверный пароль или файл переноса повреждён")
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 40:
        raise TransferError("Это не файл переноса симбионта")
    rest = blob[len(MAGIC):]
    nl = rest.find(b"\n")
    if nl < 0 or nl > 1000:
        raise bad
    header_raw = rest[:nl + 1]
    try:
        header = json.loads(header_raw)
        salt, nonce = bytes.fromhex(header["salt"]), bytes.fromhex(header["nonce"])
        iterations = int(header["it"])
    except Exception:
        raise bad
    if header.get("v") != FORMAT_VERSION or not 100_000 <= iterations <= 5_000_000:
        raise TransferError("Неизвестная версия файла переноса")
    body, tag = rest[nl + 1:-32], rest[-32:]
    enc_key, mac_key = _keys(passphrase, salt, iterations)
    if not hmac.compare_digest(tag, hmac.digest(mac_key, MAGIC + header_raw + body, "sha256")):
        raise bad
    return _keystream_xor(enc_key, nonce, body)


def check_passphrase(passphrase):
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE:
        raise TransferError(f"Пароль переноса — не короче {MIN_PASSPHRASE} символов")


# ------------------------------------------------------------------ export

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_sqlite(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _snapshot_dir(root: Path, staging: Path):
    """Копия папки данных. SQLite копируется через backup API — это безопасно
    даже пока симбионт держит базу открытой."""
    files = []
    for src in sorted(root.rglob("*")):
        rel = src.relative_to(root)
        if src.is_symlink():
            raise TransferError(f"В папке данных ссылка {rel} — перенос остановлен")
        if src.is_dir() or src.name in SKIP_NAMES or src.name.endswith(SKIP_SUFFIXES):
            continue
        if src.name.endswith(("-wal", "-shm", "-journal")):
            continue  # содержимое уже попадёт в копию через backup API
        dst = staging / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if _is_sqlite(src):
            source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)
            target = sqlite3.connect(dst)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
        else:
            shutil.copy2(src, dst)
        files.append({"path": rel.as_posix(), "sha256": _sha256_file(dst), "bytes": dst.stat().st_size})
    return files


def export_symbiont(root, out_path, passphrase, *, symbiont_id="", device_id=""):
    """Выгрузить папку данных в зашифрованный файл. Возвращает манифест."""
    check_passphrase(passphrase)
    root, out_path = Path(root), Path(out_path)
    if not root.is_dir():
        raise TransferError(f"Нет папки данных {root}")
    if (root / MARKER_OUT).exists():
        raise TransferError("Этот симбионт уже передан. Новая выгрузка — только после «перенос отменить»")
    if out_path.exists():
        raise TransferError(f"Файл {out_path} уже есть — выбери другое имя")
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "data"
        staging.mkdir()
        files = _snapshot_dir(root, staging)
        manifest = {
            "format": FORMAT_VERSION, "symbiont_id": symbiont_id, "source_device": device_id,
            "created_at": now_iso(), "files": files,
        }
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
            for item in files:
                tar.add(staging / item["path"], arcname="data/" + item["path"], recursive=False)
        blob = encrypt(buf.getvalue(), passphrase)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp_out.write_bytes(blob)
    os.replace(tmp_out, out_path)
    manifest["archive_sha256"] = hashlib.sha256(blob).hexdigest()
    manifest["archive"] = str(out_path)
    return manifest


def mark_transferred(root, manifest):
    """Старое устройство: дальше только чтение, пока перенос не отменён."""
    atomic_write(Path(root) / MARKER_OUT, json.dumps({
        "at": now_iso(), "archive_sha256": manifest["archive_sha256"],
        "archive": manifest.get("archive", ""), "files": len(manifest["files"]),
    }, ensure_ascii=False, indent=2))


def transferred_out(root):
    path = Path(root) / MARKER_OUT
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"at": "?", "broken_marker": True}


def cancel_transfer(root):
    path = Path(root) / MARKER_OUT
    if not path.exists():
        return False
    path.unlink()
    return True


# ------------------------------------------------------------------ import

def _safe_member(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise TransferError(f"Опасный путь в архиве: {name}")
    return p


def _root_is_empty(root: Path) -> bool:
    return not root.exists() or not any(root.iterdir())


def import_symbiont(archive, root, passphrase):
    """Распаковать перенос в ПУСТУЮ папку данных. Возвращает манифест."""
    archive, root = Path(archive), Path(root)
    if not archive.is_file():
        raise TransferError(f"Файл переноса не найден: {archive}")
    if archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise TransferError("Файл переноса слишком большой")
    if not _root_is_empty(root):
        raise TransferError(
            f"Папка данных {root} не пустая — здесь уже есть симбионт. "
            f"Переименуй её (например, в {root.name}_old) и повтори.")
    plain = decrypt(archive.read_bytes(), passphrase)

    with tempfile.TemporaryDirectory(dir=str(root.parent if root.parent.exists() else ".")) as tmp:
        staging = Path(tmp) / "data"
        staging.mkdir()
        try:
            tar = tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz")
        except tarfile.TarError as exc:
            raise TransferError("Архив внутри файла повреждён") from exc
        with tar:
            manifest = None
            for member in tar.getmembers():
                path = _safe_member(member.name)
                if not (member.isfile() or member.isdir()):
                    raise TransferError(f"В архиве недопустимый объект: {member.name}")
                if member.name == MANIFEST:
                    manifest = json.loads(tar.extractfile(member).read().decode("utf-8"))
                    continue
                if path.parts[0] != "data" or member.isdir():
                    continue
                dst = staging.joinpath(*path.parts[1:])
                dst.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, dst.open("wb") as out:
                    shutil.copyfileobj(src, out)
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_VERSION:
            raise TransferError("В архиве нет описания переноса")
        expected = {f["path"]: f for f in manifest.get("files", [])}
        found = {p.relative_to(staging).as_posix() for p in staging.rglob("*") if p.is_file()}
        if found != set(expected):
            raise TransferError("Состав архива не совпадает с описанием — перенос остановлен")
        for rel, item in expected.items():
            if _sha256_file(staging / rel) != item["sha256"]:
                raise TransferError(f"Файл {rel} повреждён — перенос остановлен")

        _take_over_primary(staging, manifest)
        atomic_write(staging / MARKER_IN, json.dumps({
            "at": now_iso(), "from_device": manifest.get("source_device", ""),
            "exported_at": manifest.get("created_at", ""), "files": len(expected),
            "journaled": False,
        }, ensure_ascii=False, indent=2))
        if root.exists():
            root.rmdir()
        shutil.move(str(staging), str(root))
    return manifest


def _take_over_primary(staging: Path, manifest):
    """Новое устройство получает свой id и становится главным."""
    path = staging / "devices.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        data = {}
    old = data.get("this_device_id") or manifest.get("source_device") or "?"
    new = uuid.uuid4().hex[:10]
    devices = data.setdefault("devices", {})
    if old in devices:
        devices[old]["label"] = f"{devices[old].get('label', old)} (передан)"
        devices[old]["transferred_at"] = now_iso()
    devices[new] = {"label": "получен переносом", "first_seen": now_iso(), "last_seen": now_iso()}
    data["this_device_id"] = new
    data["primary_device_id"] = new
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
