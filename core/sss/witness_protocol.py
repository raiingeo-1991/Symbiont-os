"""IH-02: signed, context-bound witness attestations.

This module defines the cryptographic envelope and its verifier. TSK owns the
persistent witness registry and key lifecycle; this module does not implement
network transport, quorum policy, or witness-independence policy.
"""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

PROTOCOL_VERSION = "IH-WITNESS/1"
_ALLOWED_VERDICTS = frozenset({"ACCEPT", "REJECT"})


class WitnessProtocolError(ValueError):
    """Malformed, unauthenticated, expired, or context-mismatched evidence."""


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _is_hex_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _verify_ed25519(public_key_pem: bytes, payload: bytes, signature_b64: str) -> bool:
    try:
        signature = base64.b64decode(signature_b64, validate=True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            public_path = root / "public.pem"
            payload_path = root / "payload.bin"
            signature_path = root / "signature.bin"
            public_path.write_bytes(public_key_pem)
            payload_path.write_bytes(payload)
            signature_path.write_bytes(signature)
            result = subprocess.run(
                [
                    "openssl", "pkeyutl", "-verify", "-pubin", "-inkey",
                    str(public_path), "-rawin", "-in", str(payload_path),
                    "-sigfile", str(signature_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            return result.returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


@dataclass(frozen=True)
class WitnessKeyRecord:
    """An explicitly trusted witness key and its permitted attestation scopes."""

    witness_id: str
    network_id: str
    key_id: str
    public_key_pem: bytes
    allowed_scopes: tuple[str, ...]
    active: bool = True
    valid_from: int = 0
    valid_until: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.witness_id, str) or not self.witness_id.strip():
            raise WitnessProtocolError("witness_id is required")
        if not isinstance(self.network_id, str) or not self.network_id.strip():
            raise WitnessProtocolError("network_id is required")
        if not isinstance(self.key_id, str) or not self.key_id.strip():
            raise WitnessProtocolError("key_id is required")
        if not isinstance(self.public_key_pem, bytes) or not self.public_key_pem:
            raise WitnessProtocolError("Ed25519 public key is required")
        if not self.allowed_scopes or any(
            not isinstance(scope, str) or not scope.strip()
            for scope in self.allowed_scopes
        ):
            raise WitnessProtocolError("at least one valid witness scope is required")
        if not isinstance(self.valid_from, int) or isinstance(self.valid_from, bool) or self.valid_from < 0:
            raise WitnessProtocolError("invalid witness key valid_from")
        if self.valid_until is not None and (
            not isinstance(self.valid_until, int)
            or isinstance(self.valid_until, bool)
            or self.valid_until < self.valid_from
        ):
            raise WitnessProtocolError("invalid witness key valid_until")


@dataclass(frozen=True)
class Attestation:
    protocol_version: str
    network_id: str
    witness_id: str
    subject_symbiont_id: str
    event_id: str
    event_type: str
    evidence_digest: str
    sequence: int
    previous_hash: str
    scope: str
    verdict: str
    issued_at: int
    expires_at: int
    nonce: str
    key_id: str
    signature: str

    def signed_payload(self) -> dict:
        """Return every security-relevant field except the signature itself."""
        return {
            "protocol_version": self.protocol_version,
            "network_id": self.network_id,
            "witness_id": self.witness_id,
            "subject_symbiont_id": self.subject_symbiont_id,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "evidence_digest": self.evidence_digest,
            "sequence": self.sequence,
            "previous_hash": self.previous_hash,
            "scope": self.scope,
            "verdict": self.verdict,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "nonce": self.nonce,
            "key_id": self.key_id,
        }


def _validate_unsigned_fields(attestation: Attestation) -> None:
    if attestation.protocol_version != PROTOCOL_VERSION:
        raise WitnessProtocolError("unsupported witness protocol version")
    for name in (
        "network_id", "witness_id", "subject_symbiont_id", "event_id",
        "event_type", "scope", "nonce", "key_id",
    ):
        value = getattr(attestation, name)
        if not isinstance(value, str) or not value.strip():
            raise WitnessProtocolError(f"{name} is required")
    if not _is_hex_digest(attestation.evidence_digest):
        raise WitnessProtocolError("invalid evidence_digest")
    if not _is_hex_digest(attestation.previous_hash):
        raise WitnessProtocolError("invalid previous_hash")
    if (
        not isinstance(attestation.sequence, int)
        or isinstance(attestation.sequence, bool)
        or attestation.sequence < 1
    ):
        raise WitnessProtocolError("invalid sequence")
    if attestation.verdict not in _ALLOWED_VERDICTS:
        raise WitnessProtocolError("invalid verdict")
    for name in ("issued_at", "expires_at"):
        value = getattr(attestation, name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise WitnessProtocolError(f"invalid {name}")
    if attestation.expires_at <= attestation.issued_at:
        raise WitnessProtocolError("attestation expiry must follow issue time")
    if len(attestation.nonce) < 16:
        raise WitnessProtocolError("nonce must contain at least 16 characters")


def create_attestation(
    identity,
    *,
    network_id: str,
    subject_symbiont_id: str,
    event_id: str,
    event_type: str,
    evidence_digest: str,
    sequence: int,
    previous_hash: str,
    scope: str,
    verdict: str,
    key_id: str,
    nonce: str,
    witness_id: str | None = None,
    issued_at: int | None = None,
    expires_at: int | None = None,
) -> Attestation:
    """Sign a fully scoped statement using an existing NodeIdentity Ed25519 key."""
    issued = int(time.time()) if issued_at is None else issued_at
    expiry = issued + 300 if expires_at is None else expires_at
    unsigned = Attestation(
        PROTOCOL_VERSION, network_id, witness_id or identity.node_id, subject_symbiont_id,
        event_id, event_type, evidence_digest, sequence, previous_hash, scope,
        verdict, issued, expiry, nonce, key_id, "",
    )
    _validate_unsigned_fields(unsigned)
    signature = identity.sign(canonical(unsigned.signed_payload()))
    return Attestation(**unsigned.__dict__ | {"signature": signature})


def verify_attestation(
    attestation: Attestation,
    registry: Mapping[object, WitnessKeyRecord],
    *,
    expected_network_id: str,
    expected_subject_symbiont_id: str,
    expected_event_id: str,
    expected_evidence_digest: str,
    now: int | None = None,
    historical: bool = False,
    historical_at: int | None = None,
) -> bool:
    """Verify an attestation against its exact key version.

    Normal verification accepts only currently active keys and fresh attestations.
    Historical verification also accepts retired/revoked keys for statements issued
    before their recorded validity end, while still checking the original signature.
    """
    if not isinstance(attestation, Attestation):
        raise WitnessProtocolError("expected Attestation")
    _validate_unsigned_fields(attestation)
    record = registry.get((attestation.witness_id, attestation.key_id))
    if record is None:
        record = registry.get(f"{attestation.witness_id}:{attestation.key_id}")
    # Backward-compatible lookup for pre-rotation registries with one key per witness.
    if record is None:
        record = registry.get(attestation.witness_id)
    if record is None:
        raise WitnessProtocolError("witness key is not active or is unknown")
    if not record.active and not historical:
        raise WitnessProtocolError("witness key is not active")
    if record.witness_id != attestation.witness_id:
        raise WitnessProtocolError("witness identity mismatch")
    if record.network_id != attestation.network_id or record.network_id != expected_network_id:
        raise WitnessProtocolError("network context mismatch")
    if record.key_id != attestation.key_id:
        raise WitnessProtocolError("witness key id mismatch")
    if attestation.scope not in record.allowed_scopes:
        raise WitnessProtocolError("witness is not authorized for this scope")
    if attestation.subject_symbiont_id != expected_subject_symbiont_id:
        raise WitnessProtocolError("subject Symbiont mismatch")
    if attestation.event_id != expected_event_id:
        raise WitnessProtocolError("event id mismatch")
    if attestation.evidence_digest != expected_evidence_digest:
        raise WitnessProtocolError("evidence digest mismatch")
    if attestation.issued_at < record.valid_from:
        raise WitnessProtocolError("attestation predates witness key validity")
    if record.valid_until is not None and attestation.issued_at >= record.valid_until:
        raise WitnessProtocolError("attestation was issued after witness key retirement or revocation")
    if historical:
        # A signature's self-declared issued_at is not a trusted timestamp. A
        # historical claim needs an independently anchored checkpoint time.
        if not isinstance(historical_at, int) or isinstance(historical_at, bool):
            raise WitnessProtocolError("historical verification requires a trusted checkpoint time")
        if historical_at < attestation.issued_at:
            raise WitnessProtocolError("trusted checkpoint predates attestation issue time")
        if record.valid_until is not None and historical_at >= record.valid_until:
            raise WitnessProtocolError("trusted checkpoint is after witness key retirement or revocation")
    else:
        timestamp = int(time.time()) if now is None else now
        if not isinstance(timestamp, int) or isinstance(timestamp, bool):
            raise WitnessProtocolError("invalid verification time")
        if timestamp < attestation.issued_at or timestamp >= attestation.expires_at:
            raise WitnessProtocolError("attestation is not currently valid")
    if not _verify_ed25519(
        record.public_key_pem, canonical(attestation.signed_payload()),
        attestation.signature,
    ):
        raise WitnessProtocolError("invalid witness signature")
    return True
