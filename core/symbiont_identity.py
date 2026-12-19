"""Symbiont identity derived from the recovery phrase (extracted from symbiont_core.py)."""

from __future__ import annotations

from pathlib import Path
import hashlib
import hmac
import json
import os
import threading

from core.recovery_phrase import derive_identity, derive_master_seed, generate_recovery_phrase, validate_recovery_phrase
from core.utils import atomic_write, canonical_json, now_iso


class IdentityError(RuntimeError):
    """Identity is damaged or cannot be safely loaded."""

class Identity:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.data = None
        self.recovery_phrase = None
        self._load_or_create()

    @staticmethod
    def _validate_data(data):
        if not isinstance(data, dict) or data.get("version") != 1:
            raise IdentityError("Unsupported or invalid identity format")
        for key in ("symbiont_id", "public_key", "created_at"):
            value = data.get(key)
            if not isinstance(value, str) or not value.strip():
                raise IdentityError(f"Missing or invalid identity field: {key}")
        if not data["symbiont_id"].startswith("sym-"):
            raise IdentityError("Invalid symbiont_id")
        public_key = data["public_key"]
        if (len(public_key) != 64 or
                any(c not in "0123456789abcdefABCDEF" for c in public_key)):
            raise IdentityError("Invalid identity public_key")

    def _load_or_create(self):
        with self.lock:
            marker = self.path.with_name(self.path.name + ".restore.pending")
            if marker.exists():
                raise IdentityError(
                    "Interrupted Identity recovery detected; "
                    "run explicit recovery with --restore"
                )

            secret_path = self.path.with_name("secret.key")
            if self.path.exists():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._validate_data(data)
                    secret = secret_path.read_text(encoding="utf-8").strip()
                    if (len(secret) != 64 or
                            any(c not in "0123456789abcdefABCDEF" for c in secret)):
                        raise ValueError("Invalid secret.key format")
                except Exception as exc:
                    raise IdentityError(
                        "Existing Identity is damaged or incomplete; "
                        f"refusing to create a replacement: {exc}"
                    ) from exc
                self._restrict_secret_permissions(secret_path)
                self.data = data
                return

            if secret_path.exists():
                raise IdentityError(
                    "secret.key exists without identity.json; "
                    "refusing to overwrite possible identity data"
                )
            self._create()

    @staticmethod
    def _restrict_secret_permissions(path):
        """Keep the local HMAC secret private on POSIX filesystems."""
        try:
            os.chmod(path, 0o600)
        except OSError:
            # Some filesystems do not expose POSIX permission semantics.
            pass

    @staticmethod
    def _commit_recovery(path, data, secret_key):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        secret_path = path.with_name("secret.key")
        marker = path.with_name(path.name + ".restore.pending")
        identity_tmp = path.with_name(path.name + ".restore.tmp")
        secret_tmp = secret_path.with_name("secret.key.restore.tmp")

        def stage(target, content):
            with target.open("w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())

        stage(identity_tmp, json.dumps(data, ensure_ascii=False, indent=2))
        stage(secret_tmp, secret_key)
        atomic_write(marker, json.dumps({
            "operation": "identity_recovery",
            "status": "in_progress",
        }))

        # If either replacement fails, the marker keeps normal startup closed.
        os.replace(secret_tmp, secret_path)
        Identity._restrict_secret_permissions(secret_path)
        os.replace(identity_tmp, path)
        marker.unlink()

        try:
            directory_fd = os.open(
                str(path.parent),
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass

    @classmethod
    def restore_at_path(cls, path, phrase):
        if not validate_recovery_phrase(phrase):
            return False
        ids = derive_identity(derive_master_seed(phrase))
        data = {
            "version": 1,
            "symbiont_id": ids["symbiont_id"],
            "public_key": ids["public_key"],
            "created_at": now_iso(),
            "restored_at": now_iso(),
        }
        cls._validate_data(data)
        cls._commit_recovery(Path(path), data, ids["secret_key"])
        return True

    def _create(self):
        phrase = generate_recovery_phrase(12)
        ids = derive_identity(derive_master_seed(phrase))
        self.data = {
            "version": 1,
            "symbiont_id": ids["symbiont_id"],
            "public_key": ids["public_key"],
            "created_at": now_iso(),
        }
        self.recovery_phrase = phrase
        self._save()
        secret_path = self.path.with_name("secret.key")
        atomic_write(secret_path, ids["secret_key"])
        self._restrict_secret_permissions(secret_path)

    def _save(self):
        atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def restore_from_phrase(self, phrase):
        with self.lock:
            if not self.restore_at_path(self.path, phrase):
                return False
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            self.recovery_phrase = None
            return True

    def secret_key(self):
        """Return the local HMAC secret after validating its stored encoding."""
        p = self.path.with_name("secret.key")
        if not p.exists():
            raise IdentityError("Identity secret is missing")
        secret = p.read_text(encoding="utf-8").strip()
        if (len(secret) != 64 or
                any(c not in "0123456789abcdefABCDEF" for c in secret)):
            raise IdentityError("Identity secret has an invalid format")
        return secret

    def id(self): return self.data["symbiont_id"]
    def public_key(self): return self.data.get("public_key", "")

    def sign(self, payload):
        """Create a local HMAC-SHA256 authenticator for a JSON payload.

        This is a shared-secret MAC, not a publicly verifiable digital signature.
        """
        if not isinstance(payload, dict):
            raise TypeError("identity payload must be a dictionary")
        clean = {k: v for k, v in payload.items() if k != "signature"}
        raw = canonical_json(clean).encode("utf-8")
        return hmac.new(
            self.secret_key().encode("utf-8"), raw, hashlib.sha256
        ).hexdigest()

    def verify(self, payload, signature, public_key):
        """Verify a payload signed by this local identity.

        ``public_key`` is an identity-binding check only. The current identity
        format derives it separately from the HMAC secret, so this method
        cannot verify signatures from other nodes using a public key.
        """
        if not isinstance(payload, dict):
            return False
        if not isinstance(signature, str) or len(signature) != 64:
            return False
        if any(c not in "0123456789abcdefABCDEF" for c in signature):
            return False
        if not isinstance(public_key, str):
            return False
        if not hmac.compare_digest(public_key, self.public_key()):
            return False
        try:
            expected = self.sign(payload)
        except (IdentityError, TypeError, ValueError):
            return False
        return hmac.compare_digest(expected, signature.lower())
