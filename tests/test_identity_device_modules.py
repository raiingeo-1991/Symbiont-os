import subprocess
import sys
from pathlib import Path

import pytest

import symbiont_core as core
from core import device_registry, symbiont_identity

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_symbiont_core_reexports_identity_and_device_registry():
    assert core.Identity is symbiont_identity.Identity
    assert core.IdentityError is symbiont_identity.IdentityError
    assert core.DeviceRegistry is device_registry.DeviceRegistry


@pytest.mark.parametrize("module", ["core.symbiont_identity", "core.device_registry"])
def test_modules_do_not_import_the_core(module):
    code = f"import sys; import {module}; assert 'symbiont_core' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, check=True)


def test_identity_is_created_once_and_reloaded_unchanged(tmp_path):
    path = tmp_path / "identity.json"
    first = core.Identity(path)
    assert first.id().startswith("sym-")
    assert first.public_key()
    assert first.recovery_phrase  # shown once, right after creation

    second = core.Identity(path)
    assert second.id() == first.id()
    assert second.public_key() == first.public_key()
    assert second.recovery_phrase is None


def test_identity_can_be_restored_from_its_phrase(tmp_path):
    original = core.Identity(tmp_path / "a" / "identity.json")
    phrase = original.recovery_phrase

    other = core.Identity(tmp_path / "b" / "identity.json")
    assert other.id() != original.id()
    assert other.restore_from_phrase(phrase) is True
    assert other.id() == original.id()
    assert other.restore_from_phrase("definitely not a valid recovery phrase") is False


def test_identity_signature_is_deterministic_and_depends_on_payload(tmp_path):
    identity = core.Identity(tmp_path / "identity.json")
    assert identity.sign({"a": 1}) == identity.sign({"a": 1})
    assert identity.sign({"a": 1}) != identity.sign({"a": 2})
    # an existing "signature" field is not part of what gets signed
    assert identity.sign({"a": 1, "signature": "old"}) == identity.sign({"a": 1})


def test_device_registry_persists_primary_device_and_registered_devices(tmp_path):
    path = tmp_path / "devices.json"
    registry = core.DeviceRegistry(path, "sym-test", inactive_threshold=300.0)
    device = registry.this_device()
    assert registry.is_primary() and registry.primary_device() == device

    registry.register_device("device-2", "second phone")
    reopened = core.DeviceRegistry(path, "sym-test", inactive_threshold=300.0)
    assert reopened.this_device() == device
    assert "device-2" in str(reopened.status())


def test_device_registry_owner_activity(tmp_path):
    registry = core.DeviceRegistry(tmp_path / "devices.json", "sym-test", inactive_threshold=300.0)
    registry.touch_owner()
    assert registry.idle_seconds() < 5
    assert registry.owner_inactive() is False

    strict = core.DeviceRegistry(tmp_path / "devices.json", "sym-test", inactive_threshold=0.0)
    assert strict.owner_inactive() is True


def test_identity_verify_rejects_forged_and_modified_payloads(tmp_path):
    identity = core.Identity(tmp_path / "identity.json")
    payload = {"action": "approve", "amount": 10}
    signature = identity.sign(payload)

    assert identity.verify(payload, signature, identity.public_key()) is True
    assert identity.verify({"action": "approve", "amount": 11}, signature,
                           identity.public_key()) is False
    assert identity.verify(payload, "f" * 64, identity.public_key()) is False
    assert identity.verify(payload, signature, "0" * 64) is False
    assert identity.verify(payload, "short", identity.public_key()) is False
    assert identity.verify(payload, None, identity.public_key()) is False
    assert identity.verify(None, signature, identity.public_key()) is False


def test_identity_verify_rejects_another_identity_key(tmp_path):
    first = core.Identity(tmp_path / "first" / "identity.json")
    second = core.Identity(tmp_path / "second" / "identity.json")
    payload = {"message": "hello"}
    signature = first.sign(payload)

    assert first.verify(payload, signature, first.public_key()) is True
    assert first.verify(payload, signature, second.public_key()) is False
    assert second.verify(payload, signature, second.public_key()) is False


def test_identity_secret_key_permissions_are_restricted_on_create_and_load(tmp_path):
    path = tmp_path / "identity.json"
    identity = core.Identity(path)
    secret_path = path.with_name("secret.key")

    assert secret_path.stat().st_mode & 0o777 == 0o600

    secret_path.chmod(0o644)
    reloaded = core.Identity(path)

    assert reloaded.id() == identity.id()
    assert secret_path.stat().st_mode & 0o777 == 0o600


def test_restored_identity_secret_key_permissions_are_restricted(tmp_path):
    original = core.Identity(tmp_path / "source" / "identity.json")
    restored_path = tmp_path / "restored" / "identity.json"

    assert core.Identity.restore_at_path(restored_path, original.recovery_phrase)

    secret_path = restored_path.with_name("secret.key")
    assert secret_path.stat().st_mode & 0o777 == 0o600
