import json

import pytest

from core.node_identity import NodeIdentity
from tsk import TSKError, TSKIntegrityError, TrustedSecurityKernel


NETWORK = "network-alpha"
SCOPES = ["quest.completion", "evidence.review"]


def register(tsk, node, witness_tsk=None):
    witness_tsk = witness_tsk or tsk
    key_id = tsk._witness_key_id(node.public_key)
    witness_id = witness_tsk.node_id()
    return tsk.register_witness_authority(
        witness_tsk=witness_tsk,
        node_identity=node,
        network_id=NETWORK,
        allowed_scopes=SCOPES,
        owner_confirmation=(
            f"AUTHORIZE WITNESS {witness_id} FOR NETWORK {NETWORK} "
            f"KEY {key_id} SCOPES {','.join(sorted(SCOPES))}"
        ),
    )


def test_witness_authority_is_separate_from_peer_trust_and_persists(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")

    assert register(tsk, node)
    witness_id = tsk.node_id()
    key_id = tsk._witness_key_id(node.public_key)
    assert not tsk.is_trusted(node.node_id)
    registry = tsk.get_witness_registry(network_id=NETWORK)
    assert list(registry) == [(witness_id, key_id)]
    assert registry[(witness_id, key_id)].allowed_scopes == tuple(sorted(SCOPES))

    reloaded = TrustedSecurityKernel(root=tmp_path / "tsk")
    assert list(reloaded.get_witness_registry(network_id=NETWORK)) == [(witness_id, key_id)]
    assert reloaded.status()["active_witness_authorities"] == 1


def test_peer_trust_does_not_grant_witness_authority(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")

    assert tsk.register_trust(node.node_id, trust_level=1.0)
    assert tsk.is_trusted(node.node_id)
    assert tsk.get_witness_registry() == {}


def test_wrong_owner_confirmation_is_rejected_without_record(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")
    with pytest.raises(TSKError, match="Owner confirmation"):
        tsk.register_witness_authority(
            witness_tsk=tsk,
            node_identity=node,
            network_id=NETWORK,
            allowed_scopes=SCOPES,
            owner_confirmation="yes",
        )
    assert tsk.list_witness_authorities() == []


def test_registration_requires_live_node_identity(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node_path = tmp_path / "witness.json"
    NodeIdentity(node_path)
    with pytest.raises(TSKError, match="live NodeIdentity"):
        tsk.register_witness_authority(
            witness_tsk=tsk,
            node_identity=node_path,
            network_id=NETWORK,
            allowed_scopes=SCOPES,
            owner_confirmation="irrelevant",
        )


def test_duplicate_or_conflicting_registration_is_safe(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")
    assert register(tsk, node)
    assert register(tsk, node)
    assert len(tsk.list_witness_authorities()) == 1


def test_revocation_removes_protocol_authority_but_preserves_peer_trust(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")
    assert register(tsk, node)
    assert tsk.register_trust(node.node_id, trust_level=1.0)
    witness_id = tsk.node_id()

    assert tsk.revoke_witness_authority(
        witness_id=witness_id,
        network_id=NETWORK,
        reason="owner requested revocation",
        owner_confirmation=(
            f"REVOKE WITNESS {witness_id} FOR NETWORK {NETWORK}"
        ),
    )
    revoked_registry = tsk.get_witness_registry()
    assert len(revoked_registry) == 1
    assert next(iter(revoked_registry.values())).active is False
    assert tsk.is_trusted(node.node_id)
    assert tsk.status()["revoked_witness_authorities"] == 1
    assert tsk.revoke_witness_authority(
        witness_id=witness_id,
        network_id=NETWORK,
        reason="owner requested revocation",
        owner_confirmation=(
            f"REVOKE WITNESS {witness_id} FOR NETWORK {NETWORK}"
        ),
    )


def test_registry_survives_signed_state_export_import(tmp_path):
    source = TrustedSecurityKernel(root=tmp_path / "source")
    node = NodeIdentity(tmp_path / "witness.json")
    register(source, node)
    exported = source.export_state()

    target = TrustedSecurityKernel(root=tmp_path / "target", auto_create=False)
    assert target.import_state(exported)
    assert list(target.get_witness_registry(network_id=NETWORK)) == [
        (source.node_id(), source._witness_key_id(node.public_key))
    ]


def test_old_signed_state_without_registry_remains_loadable(tmp_path):
    root = tmp_path / "tsk"
    tsk = TrustedSecurityKernel(root=root)
    raw = json.loads(tsk.state_path.read_text(encoding="utf-8"))
    raw.pop("witness_authorities", None)
    unsigned = {k: v for k, v in raw.items() if k not in ("signature", "private_key")}
    raw["signature"] = tsk.sign(unsigned)
    tsk.state_path.write_text(json.dumps(raw), encoding="utf-8")

    reloaded = TrustedSecurityKernel(root=root)
    assert reloaded.list_witness_authorities() == []


def test_malformed_registry_is_rejected_before_import_mutates_identity(tmp_path):
    source = TrustedSecurityKernel(root=tmp_path / "source")
    exported = source.export_state()
    exported["witness_authorities"] = {"SYM-forged": {"status": "active"}}
    unsigned = {
        k: v for k, v in exported.items()
        if k not in ("signature", "private_key", "export_id", "exported_at")
    }
    exported["signature"] = source.sign(unsigned)

    target = TrustedSecurityKernel(root=tmp_path / "target")
    original_id = target.node_id()
    with pytest.raises(TSKIntegrityError, match="witness authority"):
        target.import_state(exported)
    assert target.node_id() == original_id


def test_witness_registry_filter_and_return_values_are_detached(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")
    register(tsk, node)
    records = tsk.list_witness_authorities()
    records[0]["allowed_scopes"].append("identity.modify")
    assert "identity.modify" not in tsk.list_witness_authorities()[0]["allowed_scopes"]
    assert tsk.get_witness_registry(network_id="other-network") == {}


def test_owner_confirmation_is_bound_to_key_and_exact_scopes(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    node = NodeIdentity(tmp_path / "witness.json")
    key_id = tsk._witness_key_id(node.public_key)
    confirmation = (
        f"AUTHORIZE WITNESS {tsk.node_id()} FOR NETWORK {NETWORK} "
        f"KEY {key_id} SCOPES quest.completion,evidence.review"
    )
    with pytest.raises(TSKError, match="Owner confirmation"):
        tsk.register_witness_authority(
            witness_tsk=tsk,
            node_identity=node,
            network_id=NETWORK,
            allowed_scopes=["identity.modify"],
            owner_confirmation=confirmation,
        )
    assert tsk.list_witness_authorities() == []


def test_routine_rotation_preserves_stable_witness_id_and_historical_signatures(tmp_path):
    import hashlib
    from core.sss.witness_protocol import create_attestation, verify_attestation, WitnessProtocolError

    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    old_node = NodeIdentity(tmp_path / "old-node.json")
    register(tsk, old_node)
    witness_id = tsk.node_id()
    old_key_id = tsk._witness_key_id(old_node.public_key)
    digest = hashlib.sha256(b"evidence").hexdigest()
    old_valid_from = tsk.get_witness_registry(network_id=NETWORK)[(witness_id, old_key_id)].valid_from
    old_attestation = create_attestation(
        old_node, network_id=NETWORK, witness_id=witness_id,
        subject_symbiont_id="subject", event_id="event-1", event_type="quest.completed",
        evidence_digest=digest, sequence=1, previous_hash="a" * 64,
        scope=SCOPES[0], verdict="ACCEPT", key_id=old_key_id,
        nonce="0123456789abcdef", issued_at=old_valid_from, expires_at=old_valid_from + 300,
    )

    new_node = NodeIdentity(tmp_path / "new-node.json")
    new_key_id = tsk._witness_key_id(new_node.public_key)
    confirmation = (
        f"ROTATE WITNESS {witness_id} FOR NETWORK {NETWORK} "
        f"FROM KEY {old_key_id} TO KEY {new_key_id}"
    )
    assert tsk.rotate_witness_key(
        witness_tsk=tsk, old_node_identity=old_node, new_node_identity=new_node,
        network_id=NETWORK, owner_confirmation=confirmation,
    ) == new_key_id

    registry = tsk.get_witness_registry(network_id=NETWORK)
    assert set(registry) == {(witness_id, old_key_id), (witness_id, new_key_id)}
    assert registry[(witness_id, old_key_id)].active is False
    assert registry[(witness_id, new_key_id)].active is True
    with pytest.raises(WitnessProtocolError, match="not active"):
        verify_attestation(
            old_attestation, registry, expected_network_id=NETWORK,
            expected_subject_symbiont_id="subject", expected_event_id="event-1",
            expected_evidence_digest=digest, now=old_valid_from + 1,
        )
    with pytest.raises(WitnessProtocolError, match="trusted checkpoint time"):
        verify_attestation(
            old_attestation, registry, expected_network_id=NETWORK,
            expected_subject_symbiont_id="subject", expected_event_id="event-1",
            expected_evidence_digest=digest, historical=True,
        )
    assert verify_attestation(
        old_attestation, registry, expected_network_id=NETWORK,
        expected_subject_symbiont_id="subject", expected_event_id="event-1",
        expected_evidence_digest=digest, historical=True,
        historical_at=old_valid_from,
    )
    new_valid_from = registry[(witness_id, new_key_id)].valid_from
    new_attestation = create_attestation(
        new_node, network_id=NETWORK, witness_id=witness_id,
        subject_symbiont_id="subject", event_id="event-2", event_type="quest.completed",
        evidence_digest=digest, sequence=2, previous_hash="b" * 64,
        scope=SCOPES[0], verdict="ACCEPT", key_id=new_key_id,
        nonce="fedcba9876543210", issued_at=new_valid_from, expires_at=new_valid_from + 300,
    )
    assert verify_attestation(
        new_attestation, registry, expected_network_id=NETWORK,
        expected_subject_symbiont_id="subject", expected_event_id="event-2",
        expected_evidence_digest=digest, now=new_valid_from + 1,
    )
    reloaded = TrustedSecurityKernel(root=tmp_path / "tsk")
    assert len(reloaded.list_witness_authorities()) == 2
    assert reloaded.node_id() == witness_id


def test_compromise_rotation_does_not_require_old_key_and_revokes_it(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    old_node = NodeIdentity(tmp_path / "old-node.json")
    register(tsk, old_node)
    witness_id = tsk.node_id()
    old_key_id = tsk._witness_key_id(old_node.public_key)
    new_node = NodeIdentity(tmp_path / "new-node.json")
    new_key_id = tsk._witness_key_id(new_node.public_key)
    confirmation = (
        f"ROTATE WITNESS {witness_id} FOR NETWORK {NETWORK} "
        f"FROM KEY {old_key_id} TO KEY {new_key_id}"
    )
    assert tsk.rotate_witness_key(
        witness_tsk=tsk, old_node_identity=None, new_node_identity=new_node,
        network_id=NETWORK, owner_confirmation=confirmation,
        compromised=True, reason="suspected key compromise",
    ) == new_key_id
    registry = tsk.get_witness_registry(network_id=NETWORK)
    assert registry[(witness_id, old_key_id)].active is False
    assert registry[(witness_id, new_key_id)].active is True
    old_record = next(r for r in tsk.list_witness_authorities() if r["key_id"] == old_key_id)
    assert old_record["status"] == "revoked"


def test_remote_witness_identity_is_the_remote_tsk_root(tmp_path):
    local_registry = TrustedSecurityKernel(root=tmp_path / "local-registry")
    remote_tsk = TrustedSecurityKernel(root=tmp_path / "remote-witness-tsk")
    remote_node = NodeIdentity(tmp_path / "remote-node.json")
    assert register(local_registry, remote_node, witness_tsk=remote_tsk)
    record = local_registry.list_witness_authorities()[0]
    assert record["witness_id"] == remote_tsk.node_id()
    assert record["witness_id"] != remote_node.node_id
    assert record["witness_id"] != local_registry.node_id()


def test_import_rejects_witness_key_record_with_forged_root_binding(tmp_path):
    source = TrustedSecurityKernel(root=tmp_path / "source")
    node = NodeIdentity(tmp_path / "node.json")
    register(source, node)
    exported = source.export_state()
    record = next(iter(exported["witness_authorities"].values()))
    record["root_binding_signature"] = "AA=="
    unsigned = {k: v for k, v in exported.items()
                if k not in ("signature", "private_key", "export_id", "exported_at")}
    exported["signature"] = source.sign(unsigned)
    target = TrustedSecurityKernel(root=tmp_path / "target")
    with pytest.raises(TSKIntegrityError, match="root binding signature"):
        target.import_state(exported)
