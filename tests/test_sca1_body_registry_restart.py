import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from symbiont_core import Symbiont
from core.body_registry import this_device
from core.continuity.body import BodyIdentity


class TestSCA1BodyRegistryRestart(unittest.TestCase):


    def test_shadow_initialization_failure_does_not_abort_core(self):
        old_env = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch(
                    "symbiont_core.ContinuityShadow",
                    side_effect=RuntimeError("simulated replay failure"),
                ):
                    sym = Symbiont(Path(tmp))
                try:
                    self.assertIsNone(sym.continuity_shadow)
                    self.assertIn(
                        "simulated replay failure",
                        sym.continuity_shadow_error,
                    )
                    self.assertIsNotNone(sym.memory)
                finally:
                    sym.close()
        finally:
            if old_env is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old_env

    def test_body_registry_and_authorization_survive_restart(self):
        old_env = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"

        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)

                # T0
                sym = Symbiont(root)

                try:
                    shadow = sym.continuity_shadow
                    self.assertIsNotNone(shadow)
                    self.assertEqual(shadow.identity.algorithm, "Ed25519")
                    self.assertEqual(
                        shadow.identity.symbiont_id,
                        sym.scp_identity.identity()["node_id"],
                    )

                    body_a = BodyIdentity.create(
                        body_type="smartphone",
                        bridge_version="Android-Bridge-1",
                        capabilities={"screen": True},
                        body_id="RESTART-BODY-A",
                    )

                    body_b = BodyIdentity.create(
                        body_type="smart-glasses",
                        bridge_version="Android-Bridge-1",
                        capabilities={"camera": True},
                        body_id="RESTART-BODY-B",
                    )

                    sym.permissions.allow("body_manage")
                    manager = shadow.body_manager

                    manager.register(body_a)
                    manager.register(body_b)
                    manager.attach(body_a.body_id)
                    manager.handoff(
                        body_a.body_id,
                        body_b.body_id,
                    )

                    self.assertEqual(
                        manager.state.active_body,
                        body_b.body_id,
                    )
                    self.assertTrue(
                        manager.authorize(body_b.body_id)
                    )

                finally:
                    # T0 process ends normally here.
                    sym.close()

                # Simulate loss of the derived state file: the latest
                # BODY_* Ledger snapshot must be sufficient for recovery.
                (root / "continuity" / "state.json").unlink()

                # T1
                sym = Symbiont(root)

                try:
                    shadow = sym.continuity_shadow

                    manager = shadow.body_manager

                    self.assertEqual(
                        set(manager.bodies),
                        {
                            this_device(),
                            body_a.body_id,
                            body_b.body_id,
                        },
                    )

                    self.assertEqual(
                        manager.state.active_body,
                        body_b.body_id,
                    )

                    self.assertTrue(
                        manager.authorize(body_b.body_id)
                    )

                    self.assertTrue(
                        shadow.ledger.verify()
                    )

                finally:
                    sym.close()

        finally:
            if old_env is None:
                os.environ.pop(
                    "SYMBIONT_SCA1_SHADOW",
                    None,
                )
            else:
                os.environ[
                    "SYMBIONT_SCA1_SHADOW"
                ] = old_env



    def test_core_sca1_active_mismatch_fails_closed_without_silent_winner(self):
        import json
        old_env = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sym = Symbiont(root)
                try:
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("conflict-a", "smartphone")
                    sym.bodies.register("conflict-b", "smart-glasses")
                    self.assertTrue(sym.bodies.set_active("conflict-b"))
                finally:
                    sym.close()

                # Simulate Core storage lagging behind the durable SCA-1 handoff.
                body_path = root / "bodies.json"
                data = json.loads(body_path.read_text(encoding="utf-8"))
                data["active"] = "conflict-a"
                data["bodies"]["conflict-a"]["status"] = "ACTIVE"
                data["bodies"]["conflict-b"]["status"] = "MONITORED"
                body_path.write_text(json.dumps(data), encoding="utf-8")

                recovered = Symbiont(root)
                try:
                    self.assertIsNotNone(recovered.continuity_shadow)
                    self.assertEqual(recovered.bodies.active(), "conflict-a")
                    self.assertEqual(
                        recovered.continuity_shadow.body_manager.state.active_body,
                        "conflict-b",
                    )
                    self.assertIn("mismatch", recovered.continuity_shadow_error.lower())
                    self.assertIsNone(recovered.bodies._continuity_activate)
                    self.assertTrue(recovered.continuity_shadow.ledger.verify())
                finally:
                    recovered.close()
        finally:
            if old_env is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old_env

if __name__ == "__main__":
    unittest.main()

class TestExplicitBodyRegistryReconciliation(unittest.TestCase):
    def test_reconciliation_requires_confirmation_and_records_core_choice(self):
        old_env = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sym = Symbiont(root)
                try:
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("reconcile-a", "smartphone")
                    sym.bodies.register("reconcile-b", "smart-glasses")
                    sym.bodies.set_active("reconcile-b")
                    manager = sym.continuity_shadow.body_manager
                    with self.assertRaisesRegex(ValueError, "confirmation"):
                        sym.reconcile_body_registry("core")
                    # Simulate a Core/SCA-1 mismatch and fail-closed bridge.
                    sym.bodies.set_continuity_bridge()
                    with sym.bodies.lock:
                        sym.bodies.data["active"] = "reconcile-a"
                        for key, value in sym.bodies.data["bodies"].items():
                            value["status"] = "ACTIVE" if key == "reconcile-a" else "MONITORED"
                        sym.bodies.save()
                    result = sym.reconcile_body_registry("core", confirm=True)
                    self.assertTrue(result["ok"])
                    self.assertEqual(result["active_body"], "reconcile-a")
                    self.assertEqual(manager.state.active_body, "reconcile-a")
                    self.assertEqual(sym.bodies.active(), "reconcile-a")
                    self.assertTrue(result["ledger_valid"])
                    self.assertTrue(any(event.event_type == "BODY_RECONCILED" for event in manager.ledger.events()))
                finally:
                    sym.close()
        finally:
            if old_env is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old_env

    def test_sca1_authority_updates_core_from_ledger_state(self):
        old_env = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sym = Symbiont(Path(tmp))
                try:
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("sca-phone", "smartphone")
                    sym.bodies.register("sca-glasses", "smart-glasses")
                    sym.bodies.set_active("sca-glasses")
                    manager = sym.continuity_shadow.body_manager
                    sym.bodies.set_continuity_bridge()
                    with sym.bodies.lock:
                        sym.bodies.data["active"] = "sca-phone"
                        sym.bodies.save()
                    result = sym.reconcile_body_registry("sca1", confirm=True)
                    self.assertEqual(result["active_body"], "sca-glasses")
                    self.assertEqual(sym.bodies.active(), "sca-glasses")
                    self.assertEqual(manager.state.active_body, "sca-glasses")
                    self.assertTrue(result["ledger_valid"])
                finally:
                    sym.close()
        finally:
            if old_env is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old_env
