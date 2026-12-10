import hashlib

import pytest

from core.node_identity import NodeIdentity
from tsk import TSKError, TrustedSecurityKernel


def test_owner_confirmed_binding_survives_restart(tmp_path):
    root = tmp_path / "tsk"
    node_path = tmp_path / "node_identity.json"
    node = NodeIdentity(node_path)
    tsk = TrustedSecurityKernel(root=root)

    core_id = "core-test-01"
    core_fp = hashlib.sha256(b"test-core-public-key").hexdigest()
    confirmation = f"BIND {core_id} TO NODE {node.node_id}"

    assert tsk.confirm_core_node_binding(
        core_id=core_id,
        core_public_key_fingerprint=core_fp,
        node_identity_path=node_path,
        owner_confirmation=confirmation,
    )

    reloaded = TrustedSecurityKernel(root=root)
    matches = [
        item for item in reloaded.list_identity_bindings()
        if item.get("identity_type") == "CoreNodeBinding"
        and item.get("core_id") == core_id
        and item.get("node_id") == node.node_id
        and item.get("status") == "owner_confirmed"
    ]
    assert len(matches) == 1
    assert matches[0]["core_public_key_fingerprint"] == core_fp


def test_binding_rejects_wrong_owner_confirmation(tmp_path):
    node_path = tmp_path / "node_identity.json"
    node = NodeIdentity(node_path)
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    core_id = "core-test-02"
    core_fp = hashlib.sha256(b"another-core-key").hexdigest()

    with pytest.raises(TSKError):
        tsk.confirm_core_node_binding(
            core_id=core_id,
            core_public_key_fingerprint=core_fp,
            node_identity_path=node_path,
            owner_confirmation=f"BIND {core_id} TO NODE WRONG-ID",
        )

    assert not any(
        item.get("identity_type") == "CoreNodeBinding"
        for item in tsk.list_identity_bindings()
    )


def test_encrypted_node_identity_can_be_adopted_without_private_key_export(tmp_path):
    core_secret = "11" * 32
    node = NodeIdentity(
        tmp_path / "node_identity.json",
        recovery_secret=core_secret,
        encrypt_at_rest=True,
    )
    data = (tmp_path / "node_identity.json").read_text(encoding="utf-8")
    assert '"private_key"' not in data

    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    assert tsk.adopt_node_identity(node)
    record = next(
        item for item in tsk.list_identity_bindings()
        if item.get("identity_type") == "NodeIdentity"
    )
    assert record["identity_id"] == node.node_id
    assert record["status"] == "unverified"


def test_encrypted_node_identity_supports_owner_confirmed_binding(tmp_path):
    node = NodeIdentity(
        tmp_path / "node_identity.json",
        recovery_secret="22" * 32,
        encrypt_at_rest=True,
    )
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    core_id = "core-encrypted-test"
    core_fp = hashlib.sha256(b"core-public-key").hexdigest()

    assert tsk.confirm_core_node_binding(
        core_id=core_id,
        core_public_key_fingerprint=core_fp,
        node_identity_path=node,
        owner_confirmation=f"BIND {core_id} TO NODE {node.node_id}",
    )
    assert any(
        item.get("identity_type") == "CoreNodeBinding"
        and item.get("status") == "owner_confirmed"
        and item.get("node_id") == node.node_id
        for item in tsk.list_identity_bindings()
    )


def test_encrypted_node_identity_path_is_rejected_without_private_key_leak(tmp_path):
    from tsk import TSKError

    node = NodeIdentity(
        tmp_path / "node_identity.json",
        recovery_secret="33" * 32,
        encrypt_at_rest=True,
    )
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    with pytest.raises(TSKError, match="live NodeIdentity object"):
        tsk.adopt_node_identity(tmp_path / "node_identity.json")


def test_symbiont_core_loads_tsk_with_encrypted_node_identity(tmp_path):
    from symbiont_core import Symbiont

    root = tmp_path / "runtime"

    first = Symbiont(root=root, show_recovery_phrase=False)
    try:
        # TSK is enabled only by the owner, from the Core recovery phrase,
        # and pinned in the journal; a planted state file is never loaded.
        assert first.tsk is None
        first.enable_tsk_from_phrase(first.identity.recovery_phrase)
        assert first.tsk is not None
        assert first.tsk_initialization_error is None
        assert first.scp_identity is not None

        node_data = (root / "node_identity.json").read_text(encoding="utf-8")
        assert '"private_key"' not in node_data

        records = [
            item for item in first.tsk.list_identity_bindings()
            if item.get("identity_type") == "NodeIdentity"
        ]
        assert len(records) == 1
        assert records[0]["identity_id"] == first.scp_identity.node_id
        assert records[0]["status"] == "unverified"
        node_id = records[0]["identity_id"]
    finally:
        assert first.close()

    second = Symbiont(root=root, show_recovery_phrase=False)
    try:
        assert second.tsk is not None
        assert second.tsk_initialization_error is None
        records = [
            item for item in second.tsk.list_identity_bindings()
            if item.get("identity_type") == "NodeIdentity"
        ]
        assert len(records) == 1
        assert records[0]["identity_id"] == node_id
        assert records[0]["status"] == "unverified"
    finally:
        assert second.close()
