import json

import pytest

from core.node_identity import NodeIdentity


SECRET = "a1" * 32
WRONG_SECRET = "b2" * 32


def test_recovery_restores_exact_node_key_and_old_sca1_signatures(tmp_path):
    root = tmp_path / "symbiont"
    identity_path = root / "node_identity.json"
    original = NodeIdentity(identity_path, recovery_secret=SECRET)
    original_node_id = original.node_id
    original_public_key = original.public_key

    signed_payload = b"SCA1-existing-ledger-event-signing-bytes"
    old_signature = original.sign(signed_payload)
    assert original.verify(signed_payload, old_signature)

    identity_path.unlink()
    restored = NodeIdentity(identity_path, recovery_secret=SECRET)

    assert restored.recovered_from_capsule is True
    assert restored.node_id == original_node_id
    assert restored.public_key == original_public_key
    assert restored.verify(signed_payload, old_signature)


def test_legacy_identity_is_migrated_without_rekeying(tmp_path):
    path = tmp_path / "node_identity.json"
    legacy = NodeIdentity(path)
    node_id = legacy.node_id
    public_key = legacy.public_key

    migrated = NodeIdentity(path, recovery_secret=SECRET)

    assert migrated.node_id == node_id
    assert migrated.public_key == public_key
    assert migrated.recovery_capsule_created is True
    assert migrated.recovery_path.exists()
    assert migrated.anchor_path.exists()


def test_wrong_core_secret_cannot_restore_node_identity(tmp_path):
    path = tmp_path / "node_identity.json"
    original = NodeIdentity(path, recovery_secret=SECRET)
    original_id = original.node_id
    path.unlink()

    with pytest.raises(RuntimeError, match="authentication failed"):
        NodeIdentity(path, recovery_secret=WRONG_SECRET)

    assert not path.exists()
    assert original.recovery_path.exists()
    assert original_id


def test_tampered_recovery_capsule_is_rejected(tmp_path):
    path = tmp_path / "node_identity.json"
    identity = NodeIdentity(path, recovery_secret=SECRET)
    capsule = json.loads(identity.recovery_path.read_text(encoding="utf-8"))
    capsule["node_id"] = "SYM-forged"
    identity.recovery_path.write_text(json.dumps(capsule), encoding="utf-8")
    path.unlink()

    with pytest.raises(RuntimeError, match="authentication failed"):
        NodeIdentity(path, recovery_secret=SECRET)


def test_missing_identity_and_capsule_with_anchor_fails_closed(tmp_path):
    path = tmp_path / "node_identity.json"
    identity = NodeIdentity(path, recovery_secret=SECRET)
    path.unlink()
    identity.recovery_path.unlink()

    with pytest.raises(RuntimeError, match="refusing to generate"):
        NodeIdentity(path, recovery_secret=SECRET)


def test_missing_identity_and_capsule_with_sca1_history_fails_closed(tmp_path):
    root = tmp_path / "symbiont"
    path = root / "node_identity.json"
    identity = NodeIdentity(path, recovery_secret=SECRET)
    (root / "continuity").mkdir(parents=True, exist_ok=True)
    (root / "continuity" / "ledger.jsonl").write_text("historical-ledger-event\n", encoding="utf-8")
    path.unlink()
    identity.recovery_path.unlink()
    identity.anchor_path.unlink()

    with pytest.raises(RuntimeError, match="refusing to generate"):
        NodeIdentity(path, recovery_secret=SECRET)


def test_capsule_files_are_private(tmp_path):
    path = tmp_path / "node_identity.json"
    identity = NodeIdentity(path, recovery_secret=SECRET)

    assert identity.path.stat().st_mode & 0o777 == 0o600
    assert identity.recovery_path.stat().st_mode & 0o777 == 0o600
    assert identity.anchor_path.stat().st_mode & 0o777 == 0o600


def test_legacy_api_without_recovery_secret_remains_compatible(tmp_path):
    path = tmp_path / "node_identity.json"
    first = NodeIdentity(path)
    second = NodeIdentity(path)

    assert second.node_id == first.node_id
    assert second.verify(b"payload", second.sign(b"payload"))


def test_existing_legacy_identity_permissions_are_restricted_on_load(tmp_path):
    path = tmp_path / "node_identity.json"
    first = NodeIdentity(path)
    path.chmod(0o644)

    loaded = NodeIdentity(path)

    assert loaded.node_id == first.node_id
    assert path.stat().st_mode & 0o777 == 0o600


def test_encrypted_at_rest_keeps_private_key_out_of_live_identity_file(tmp_path):
    path = tmp_path / "node_identity.json"
    identity = NodeIdentity(path, recovery_secret=SECRET, encrypt_at_rest=True)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert "private_key" not in data
    assert identity.recovery_path.exists()
    assert identity.verify(b"scp1-compatible", identity.sign(b"scp1-compatible"))

    loaded = NodeIdentity(path, recovery_secret=SECRET, encrypt_at_rest=True)
    assert loaded.node_id == identity.node_id
    assert loaded.verify(b"same-key", identity.sign(b"same-key"))


def test_encrypted_at_rest_migrates_legacy_identity_without_rekeying(tmp_path):
    path = tmp_path / "node_identity.json"
    legacy = NodeIdentity(path)
    old_signature = legacy.sign(b"legacy-scp1-payload")
    old_node_id = legacy.node_id

    migrated = NodeIdentity(path, recovery_secret=SECRET, encrypt_at_rest=True)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert "private_key" not in data
    assert migrated.node_id == old_node_id
    assert migrated.verify(b"legacy-scp1-payload", old_signature)


def test_encrypted_at_rest_fails_closed_without_recovery_capsule(tmp_path):
    path = tmp_path / "node_identity.json"
    identity = NodeIdentity(path, recovery_secret=SECRET, encrypt_at_rest=True)
    identity.recovery_path.unlink()

    with pytest.raises(RuntimeError, match="private key is absent"):
        NodeIdentity(path, recovery_secret=SECRET, encrypt_at_rest=True)


def test_encrypted_at_rest_requires_recovery_secret(tmp_path):
    with pytest.raises(ValueError, match="requires a Core recovery secret"):
        NodeIdentity(tmp_path / "node_identity.json", encrypt_at_rest=True)
