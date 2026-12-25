import base64
import hashlib
import hmac
import json
import os
import subprocess
import tempfile
import uuid
from pathlib import Path

from core.utils import same_secret


class NodeIdentity:
    """Ed25519 node identity with an authenticated recovery capsule.

    By default the live private key remains in node_identity.json for legacy
    callers. Core can enable ``encrypt_at_rest`` to keep only the public key
    in that file and load the private key from the authenticated recovery
    capsule. The secret is
    expected to be the 32-byte hex Core Identity secret derived from the
    owner's recovery phrase.

    Existing NodeIdentity keys are preserved: this code never re-keys an
    existing node merely to enable recovery.
    """

    RECOVERY_VERSION = 1
    RECOVERY_ITERATIONS = 200_000
    KEYPAIR_CHALLENGE = b"SYMBIONT-NODE-IDENTITY-KEYPAIR-CHECK-v1"

    def __init__(
        self, path="symbiont_data/node_identity.json", recovery_secret=None,
        *, encrypt_at_rest=False,
    ):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.recovery_path = self.path.with_name(
            self.path.stem + ".recovery.json"
        )
        self.anchor_path = self.path.with_name(
            self.path.stem + ".anchor.json"
        )
        self.recovery_secret = recovery_secret
        self.encrypt_at_rest = bool(encrypt_at_rest)
        if self.encrypt_at_rest and recovery_secret is None:
            raise ValueError("encrypt_at_rest requires a Core recovery secret")

        self.private_key = None
        self.public_key = None
        self.node_id = None
        self.recovered_from_capsule = False
        self.recovery_capsule_created = False

        if recovery_secret is not None:
            self._validate_recovery_secret(recovery_secret)

        self._load_or_create()

    @staticmethod
    def _canonical(data):
        return json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")

    @staticmethod
    def _validate_recovery_secret(secret):
        if not isinstance(secret, str) or len(secret) != 64:
            raise ValueError("Core recovery secret must be 64 hexadecimal characters")
        try:
            bytes.fromhex(secret)
        except ValueError as exc:
            raise ValueError("Core recovery secret is not valid hexadecimal") from exc

    def _recovery_keys(self):
        if self.recovery_secret is None:
            raise RuntimeError("Core recovery secret is required for NodeIdentity recovery")
        master = bytes.fromhex(self.recovery_secret)
        enc = hmac.new(
            master, b"Symbiont/NodeIdentity/recovery/encryption/v1", hashlib.sha256
        ).hexdigest().encode("ascii")
        mac = hmac.new(
            master, b"Symbiont/NodeIdentity/recovery/authentication/v1", hashlib.sha256
        ).digest()
        return enc, mac

    def _openssl(self, *args, input_data=None):
        return subprocess.run(
            ["openssl", *args],
            input=input_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )

    @staticmethod
    def _atomic_write(path, data):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(str(tmp), str(path))
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            try:
                dir_fd = os.open(str(path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass

    def _generate(self):
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "key.pem"
            pub_path = Path(tmp) / "pub.pem"
            self._openssl(
                "genpkey", "-algorithm", "ED25519", "-out", str(key_path)
            )
            self._openssl(
                "pkey", "-in", str(key_path), "-pubout", "-out", str(pub_path)
            )
            self.private_key = key_path.read_bytes()
            self.public_key = pub_path.read_bytes()

    def _public_from_private(self, private_key):
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "key.pem"
            pub_path = Path(tmp) / "pub.pem"
            key_path.write_bytes(private_key)
            self._openssl(
                "pkey", "-in", str(key_path), "-pubout", "-out", str(pub_path)
            )
            return pub_path.read_bytes()

    @staticmethod
    def _node_id_for_public(public_key):
        digest = hashlib.sha256(public_key).hexdigest()
        return "SYM-" + digest[:32]

    def _derive_node_id(self):
        return self._node_id_for_public(self.public_key)

    def _validate_keypair(self, private_key, public_key):
        derived_public = self._public_from_private(private_key)
        if not same_secret(derived_public, public_key):
            raise RuntimeError("NodeIdentity private/public key mismatch")
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "key.pem"
            data_path = Path(tmp) / "challenge"
            sig_path = Path(tmp) / "signature"
            pub_path = Path(tmp) / "pub.pem"
            key_path.write_bytes(private_key)
            pub_path.write_bytes(public_key)
            data_path.write_bytes(self.KEYPAIR_CHALLENGE)
            signature = self._openssl(
                "pkeyutl", "-sign", "-inkey", str(key_path),
                "-rawin", "-in", str(data_path)
            ).stdout
            sig_path.write_bytes(signature)
            result = subprocess.run(
                ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey",
                 str(pub_path), "-rawin", "-in", str(data_path),
                 "-sigfile", str(sig_path)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            if result.returncode != 0:
                raise RuntimeError("NodeIdentity keypair challenge failed")

    def _identity_dict(self):
        data = {
            "version": "1",
            "node_id": self.node_id,
            "public_key": base64.b64encode(self.public_key).decode("ascii"),
            "algorithm": "Ed25519",
        }
        if not self.encrypt_at_rest:
            data["private_key"] = base64.b64encode(self.private_key).decode("ascii")
        return data

    def _save(self):
        self._atomic_write(
            self.path,
            json.dumps(self._identity_dict(), indent=2).encode("utf-8"),
        )

    def _encrypt_private_key(self, private_key):
        enc_pass, _ = self._recovery_keys()
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "private.pem"
            pass_path = Path(tmp) / "passphrase"
            encrypted_path = Path(tmp) / "private.enc"
            key_path.write_bytes(private_key)
            pass_path.write_bytes(enc_pass)
            os.chmod(pass_path, 0o600)
            self._openssl(
                "enc", "-aes-256-cbc", "-salt", "-pbkdf2",
                "-iter", str(self.RECOVERY_ITERATIONS), "-md", "sha256",
                "-pass", "file:" + str(pass_path),
                "-in", str(key_path), "-out", str(encrypted_path),
            )
            return encrypted_path.read_bytes()

    def _decrypt_private_key(self, encrypted):
        enc_pass, _ = self._recovery_keys()
        with tempfile.TemporaryDirectory() as tmp:
            encrypted_path = Path(tmp) / "private.enc"
            pass_path = Path(tmp) / "passphrase"
            key_path = Path(tmp) / "private.pem"
            encrypted_path.write_bytes(encrypted)
            pass_path.write_bytes(enc_pass)
            os.chmod(pass_path, 0o600)
            self._openssl(
                "enc", "-d", "-aes-256-cbc", "-pbkdf2",
                "-iter", str(self.RECOVERY_ITERATIONS), "-md", "sha256",
                "-pass", "file:" + str(pass_path),
                "-in", str(encrypted_path), "-out", str(key_path),
            )
            return key_path.read_bytes()

    def _capsule_payload(self, encrypted):
        public_b64 = base64.b64encode(self.public_key).decode("ascii")
        return {
            "version": self.RECOVERY_VERSION,
            "algorithm": "Ed25519",
            "cipher": "AES-256-CBC+HMAC-SHA256-ETM",
            "kdf": "OpenSSL-PBKDF2-HMAC-SHA256",
            "iterations": self.RECOVERY_ITERATIONS,
            "node_id": self.node_id,
            "public_key": public_b64,
            "public_key_sha256": hashlib.sha256(self.public_key).hexdigest(),
            "encrypted_private_key": base64.b64encode(encrypted).decode("ascii"),
        }

    def _write_recovery_capsule(self):
        if self.recovery_secret is None:
            return
        _, mac_key = self._recovery_keys()
        encrypted = self._encrypt_private_key(self.private_key)
        payload = self._capsule_payload(encrypted)
        payload["mac"] = hmac.new(
            mac_key, self._canonical(payload), hashlib.sha256
        ).hexdigest()
        self._atomic_write(
            self.recovery_path,
            json.dumps(payload, indent=2).encode("utf-8"),
        )
        self.recovery_capsule_created = True

    def _read_recovery_capsule(self):
        if self.recovery_secret is None:
            raise RuntimeError("Core recovery secret is required to open NodeIdentity capsule")
        try:
            capsule = json.loads(self.recovery_path.read_text(encoding="utf-8"))
            supplied_mac = str(capsule.pop("mac"))
            _, mac_key = self._recovery_keys()
            expected_mac = hmac.new(
                mac_key, self._canonical(capsule), hashlib.sha256
            ).hexdigest()
            if not same_secret(supplied_mac, expected_mac):
                raise RuntimeError("NodeIdentity recovery capsule authentication failed")
            if capsule.get("version") != self.RECOVERY_VERSION:
                raise RuntimeError("Unsupported NodeIdentity recovery capsule version")
            if capsule.get("algorithm") != "Ed25519":
                raise RuntimeError("Unsupported NodeIdentity recovery algorithm")
            if capsule.get("cipher") != "AES-256-CBC+HMAC-SHA256-ETM":
                raise RuntimeError("Unsupported NodeIdentity recovery cipher")
            if capsule.get("kdf") != "OpenSSL-PBKDF2-HMAC-SHA256":
                raise RuntimeError("Unsupported NodeIdentity recovery KDF")
            if capsule.get("iterations") != self.RECOVERY_ITERATIONS:
                raise RuntimeError("Unsupported NodeIdentity recovery KDF parameters")
            public_key = base64.b64decode(capsule["public_key"], validate=True)
            encrypted = base64.b64decode(
                capsule["encrypted_private_key"], validate=True
            )
            fingerprint = hashlib.sha256(public_key).hexdigest()
            if not same_secret(
                fingerprint, str(capsule.get("public_key_sha256", ""))
            ):
                raise RuntimeError("NodeIdentity recovery public-key fingerprint mismatch")
            node_id = self._node_id_for_public(public_key)
            if node_id != capsule.get("node_id"):
                raise RuntimeError("NodeIdentity recovery node_id mismatch")
            private_key = self._decrypt_private_key(encrypted)
            self._validate_keypair(private_key, public_key)
            return private_key, public_key, node_id
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError("Cannot validate NodeIdentity recovery capsule") from exc

    def _anchor_payload(self):
        return {
            "version": 1,
            "algorithm": "Ed25519",
            "node_id": self.node_id,
            "public_key_sha256": hashlib.sha256(self.public_key).hexdigest(),
        }

    def _validate_or_write_anchor(self, *, allow_write):
        expected = self._anchor_payload()
        if self.anchor_path.exists():
            try:
                actual = json.loads(self.anchor_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise RuntimeError("NodeIdentity recovery anchor is unreadable") from exc
            if actual != expected:
                raise RuntimeError("NodeIdentity recovery anchor does not match keypair")
        elif allow_write:
            self._atomic_write(
                self.anchor_path,
                json.dumps(expected, indent=2).encode("utf-8"),
            )

    def _has_continuity_history(self):
        ledger = self.path.parent / "continuity" / "ledger.jsonl"
        return ledger.exists() and ledger.stat().st_size > 0

    @staticmethod
    def _restrict_private_file_permissions(path):
        """Restrict an existing identity artifact to owner-only access where supported."""
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            raise RuntimeError(
                f"Cannot restrict NodeIdentity file permissions: {path}"
            ) from exc

    def _load_existing_identity(self):
        try:
            self._restrict_private_file_permissions(self.path)
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("algorithm") != "Ed25519":
                raise RuntimeError("Unsupported NodeIdentity algorithm")
            self.public_key = base64.b64decode(data["public_key"], validate=True)
            calculated = self._node_id_for_public(self.public_key)
            if data.get("node_id") != calculated:
                raise RuntimeError("Node identity integrity check failed")
            self.node_id = calculated
            if "private_key" in data:
                self.private_key = base64.b64decode(data["private_key"], validate=True)
            else:
                if self.recovery_secret is None or not self.recovery_path.exists():
                    raise RuntimeError(
                        "NodeIdentity private key is absent and no recovery capsule is available"
                    )
                private, public, node_id = self._read_recovery_capsule()
                if public != self.public_key or node_id != self.node_id:
                    raise RuntimeError("NodeIdentity recovery capsule does not match public identity")
                self.private_key = private
            self._validate_keypair(self.private_key, self.public_key)
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError("Cannot load existing NodeIdentity; refusing replacement") from exc

    def _load_or_create(self):
        if self.path.exists():
            self._load_existing_identity()
            if self.recovery_secret is not None:
                if self.recovery_path.exists():
                    private, public, node_id = self._read_recovery_capsule()
                    if (
                        private != self.private_key
                        or public != self.public_key
                        or node_id != self.node_id
                    ):
                        raise RuntimeError("NodeIdentity recovery capsule does not match live key")
                else:
                    # One-time non-destructive migration of a legacy random key.
                    self._write_recovery_capsule()
                self._validate_or_write_anchor(allow_write=True)
                if self.encrypt_at_rest and "private_key" in json.loads(
                    self.path.read_text(encoding="utf-8")
                ):
                    # Capsule and anchor are durable before removing the plaintext copy.
                    self._save()
            else:
                self._validate_or_write_anchor(allow_write=False)
            return

        if self.recovery_path.exists():
            private, public, node_id = self._read_recovery_capsule()
            self.private_key, self.public_key, self.node_id = private, public, node_id
            self._validate_or_write_anchor(allow_write=True)
            self._save()
            self.recovered_from_capsule = True
            return

        if self.anchor_path.exists() or self._has_continuity_history():
            raise RuntimeError(
                "NodeIdentity is missing but recovery evidence exists; refusing to generate a new identity"
            )

        self._generate()
        self.node_id = self._derive_node_id()
        if self.recovery_secret is not None:
            # Write capsule and anchor before the live file so an interrupted
            # first save can be resumed without changing the generated key.
            self._write_recovery_capsule()
            self._validate_or_write_anchor(allow_write=True)
        self._save()

    def sign(self, payload):
        if not isinstance(payload, bytes):
            payload = str(payload).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            key_path = Path(tmp) / "key.pem"
            data_path = Path(tmp) / "data"
            key_path.write_bytes(self.private_key)
            data_path.write_bytes(payload)
            result = self._openssl(
                "pkeyutl", "-sign", "-inkey", str(key_path),
                "-rawin", "-in", str(data_path),
            )
            return base64.b64encode(result.stdout).decode("ascii")

    def verify(self, payload, signature):
        if not isinstance(payload, bytes):
            payload = str(payload).encode("utf-8")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                pub_path = Path(tmp) / "pub.pem"
                data_path = Path(tmp) / "data"
                sig_path = Path(tmp) / "sig"
                pub_path.write_bytes(self.public_key)
                data_path.write_bytes(payload)
                sig_path.write_bytes(base64.b64decode(signature, validate=True))
                result = subprocess.run(
                    ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey",
                     str(pub_path), "-rawin", "-in", str(data_path),
                     "-sigfile", str(sig_path)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                return result.returncode == 0
        except Exception:
            return False

    def public_key_b64(self):
        return base64.b64encode(self.public_key).decode("ascii")

    def identity(self):
        return {
            "node_id": self.node_id,
            "public_key": self.public_key_b64(),
            "algorithm": "Ed25519",
            "version": "1",
        }


def get_node_identity():
    return NodeIdentity()
