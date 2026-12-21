import hashlib

import pytest

from core.node_identity import NodeIdentity
from core.sss.witness_protocol import (
    WitnessKeyRecord,
    WitnessProtocolError,
    create_attestation,
    verify_attestation,
)


NETWORK = "network-test"
SUBJECT = "symbiont-subject"
EVENT = "event-0001"
EVIDENCE = hashlib.sha256(b"verified evidence").hexdigest()
PREVIOUS = "a" * 64


def make_attestation(tmp_path):
    identity = NodeIdentity(tmp_path / "node_identity.json")
    record = WitnessKeyRecord(
        witness_id=identity.node_id,
        network_id=NETWORK,
        key_id="key-01",
        public_key_pem=identity.public_key,
        allowed_scopes=("quest.completion",),
    )
    attestation = create_attestation(
        identity,
        network_id=NETWORK,
        subject_symbiont_id=SUBJECT,
        event_id=EVENT,
        event_type="quest.completed",
        evidence_digest=EVIDENCE,
        sequence=7,
        previous_hash=PREVIOUS,
        scope="quest.completion",
        verdict="ACCEPT",
        key_id="key-01",
        nonce="0123456789abcdef",
        issued_at=100,
        expires_at=200,
    )
    return identity, record, attestation


def test_ed25519_attestation_verifies_exact_context(tmp_path):
    _, record, attestation = make_attestation(tmp_path)
    assert verify_attestation(
        attestation, {record.witness_id: record},
        expected_network_id=NETWORK,
        expected_subject_symbiont_id=SUBJECT,
        expected_event_id=EVENT,
        expected_evidence_digest=EVIDENCE,
        now=150,
    ) is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("network_id", "other-network"),
        ("subject_symbiont_id", "other-subject"),
        ("event_id", "other-event"),
        ("evidence_digest", "b" * 64),
        ("scope", "identity.modify"),
        ("key_id", "rotated-key"),
    ],
)
def test_context_or_scope_tampering_is_rejected(tmp_path, field, value):
    from dataclasses import replace

    _, record, attestation = make_attestation(tmp_path)
    changed = replace(attestation, **{field: value})
    with pytest.raises(WitnessProtocolError):
        verify_attestation(
            changed, {record.witness_id: record},
            expected_network_id=NETWORK,
            expected_subject_symbiont_id=SUBJECT,
            expected_event_id=EVENT,
            expected_evidence_digest=EVIDENCE,
            now=150,
        )


def test_expired_attestation_is_rejected(tmp_path):
    _, record, attestation = make_attestation(tmp_path)
    with pytest.raises(WitnessProtocolError, match="not currently valid"):
        verify_attestation(
            attestation, {record.witness_id: record},
            expected_network_id=NETWORK,
            expected_subject_symbiont_id=SUBJECT,
            expected_event_id=EVENT,
            expected_evidence_digest=EVIDENCE,
            now=200,
        )


def test_inactive_or_unknown_witness_is_rejected(tmp_path):
    _, record, attestation = make_attestation(tmp_path)
    inactive = WitnessKeyRecord(
        record.witness_id, record.network_id, record.key_id,
        record.public_key_pem, record.allowed_scopes, active=False,
    )
    with pytest.raises(WitnessProtocolError, match="not active"):
        verify_attestation(
            attestation, {record.witness_id: inactive},
            expected_network_id=NETWORK,
            expected_subject_symbiont_id=SUBJECT,
            expected_event_id=EVENT,
            expected_evidence_digest=EVIDENCE,
            now=150,
        )
    with pytest.raises(WitnessProtocolError, match="not active"):
        verify_attestation(
            attestation, {}, expected_network_id=NETWORK,
            expected_subject_symbiont_id=SUBJECT,
            expected_event_id=EVENT, expected_evidence_digest=EVIDENCE,
            now=150,
        )


def test_signature_cannot_be_reused_after_verdict_change(tmp_path):
    from dataclasses import replace

    _, record, attestation = make_attestation(tmp_path)
    changed = replace(attestation, verdict="REJECT")
    with pytest.raises(WitnessProtocolError, match="signature"):
        verify_attestation(
            changed, {record.witness_id: record},
            expected_network_id=NETWORK,
            expected_subject_symbiont_id=SUBJECT,
            expected_event_id=EVENT,
            expected_evidence_digest=EVIDENCE,
            now=150,
        )
