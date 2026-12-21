import json

import pytest

from tsk import TSKError, TSKIntegrityError, TrustedSecurityKernel, _canonical


def _args(tsk):
    values = {
        "network_id": "symbiont-test-net",
        "checkpoint_id": "cp-0001",
        "checkpoint_hash": "a" * 64,
        "policy_epoch": 7,
        "policy_hash": "b" * 64,
    }
    values["owner_confirmation"] = (
        f"ENROLL CHECKPOINT {values['checkpoint_id']} HASH {values['checkpoint_hash']} "
        f"NETWORK {values['network_id']} POLICY {values['policy_epoch']}:{values['policy_hash']} "
        f"FOR SYMBIONT {tsk.node_id()}"
    )
    return values


def test_checkpoint_enrollment_requires_exact_owner_confirmation(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    args = _args(tsk)
    args["owner_confirmation"] = "yes"
    with pytest.raises(TSKError, match="Owner confirmation"):
        tsk.enroll_checkpoint_anchor(**args)
    assert tsk.get_checkpoint_enrollment() is None


def test_checkpoint_enrollment_is_signed_persisted_and_idempotent(tmp_path):
    root = tmp_path / "tsk"
    tsk = TrustedSecurityKernel(root=root)
    args = _args(tsk)
    assert tsk.enroll_checkpoint_anchor(**args)
    first = tsk.get_checkpoint_enrollment()
    assert first["status"] == "owner_confirmed"
    assert first["symbiont_id"] == tsk.node_id()
    assert tsk.enroll_checkpoint_anchor(**args)
    assert tsk.get_checkpoint_enrollment() == first

    reloaded = TrustedSecurityKernel(root=root)
    assert reloaded.verify_state()
    assert reloaded.get_checkpoint_enrollment() == first


def test_checkpoint_enrollment_cannot_be_replaced_by_second_enrollment(tmp_path):
    tsk = TrustedSecurityKernel(root=tmp_path / "tsk")
    args = _args(tsk)
    assert tsk.enroll_checkpoint_anchor(**args)
    changed = dict(args, checkpoint_id="cp-0002", checkpoint_hash="c" * 64)
    changed["owner_confirmation"] = (
        f"ENROLL CHECKPOINT {changed['checkpoint_id']} HASH {changed['checkpoint_hash']} "
        f"NETWORK {changed['network_id']} POLICY {changed['policy_epoch']}:{changed['policy_hash']} "
        f"FOR SYMBIONT {tsk.node_id()}"
    )
    with pytest.raises(TSKError, match="already enrolled"):
        tsk.enroll_checkpoint_anchor(**changed)
    assert tsk.get_checkpoint_enrollment()["checkpoint_id"] == "cp-0001"


def test_checkpoint_enrollment_survives_signed_state_export_import(tmp_path):
    source = TrustedSecurityKernel(root=tmp_path / "source")
    assert source.enroll_checkpoint_anchor(**_args(source))
    exported = source.export_state()
    target = TrustedSecurityKernel(root=tmp_path / "target", auto_create=False)
    assert target.import_state(exported)
    assert target.get_checkpoint_enrollment() == source.get_checkpoint_enrollment()


def test_malformed_signed_checkpoint_enrollment_is_rejected_on_load(tmp_path):
    root = tmp_path / "tsk"
    tsk = TrustedSecurityKernel(root=root)
    raw = json.loads(tsk.state_path.read_text(encoding="utf-8"))
    raw["checkpoint_enrollment"] = {"status": "owner_confirmed"}
    signed = {k: v for k, v in raw.items() if k not in ("signature", "private_key")}
    raw["signature"] = tsk.sign(_canonical(signed))
    tsk.state_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(TSKIntegrityError, match="checkpoint enrollment"):
        TrustedSecurityKernel(root=root)
