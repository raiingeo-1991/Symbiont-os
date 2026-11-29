import os
import tempfile
import unittest
from pathlib import Path

from symbiont_core import Symbiont


class TestCoreBodiesSCA1Bridge(unittest.TestCase):
    def test_register_and_activate_are_mirrored_without_permission_grant(self):
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sym = Symbiont(Path(tmp))
                try:
                    self.assertIsNotNone(sym.continuity_shadow)
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("bridge-phone", "smartphone")
                    sym.bodies.register("bridge-glasses", "smart-glasses")
                    manager = sym.continuity_shadow.body_manager
                    self.assertEqual(
                        manager.bodies["bridge-phone"].body_type,
                        "smartphone",
                    )
                    self.assertEqual(
                        manager.bodies["bridge-glasses"].body_type,
                        "smart-glasses",
                    )

                    self.assertTrue(sym.bodies.set_active("bridge-phone"))
                    self.assertEqual(manager.state.active_body, "bridge-phone")
                    self.assertTrue(manager.authorize("bridge-phone"))

                    self.assertTrue(sym.bodies.set_active("bridge-glasses"))
                    self.assertEqual(manager.state.active_body, "bridge-glasses")
                    self.assertFalse(manager.authorize("bridge-phone"))
                    self.assertTrue(manager.authorize("bridge-glasses"))
                    self.assertTrue(sym.continuity_shadow.ledger.verify())

                    # Lifecycle mirroring must not grant physical capabilities.
                    self.assertFalse(sym.permissions.check("sensor_read"))
                finally:
                    self.assertTrue(sym.close())
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old

    def test_sca1_failure_does_not_publish_core_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            from symbiont_core import Bodies
            bodies = Bodies(Path(tmp) / "bodies.json")
            bodies.register("body-a")
            bodies.register("body-b")
            bodies.set_continuity_bridge(
                register_callback=lambda *_: None,
                activate_callback=lambda _body_id: (_ for _ in ()).throw(
                    RuntimeError("continuity unavailable")
                ),
            )
            with self.assertRaisesRegex(RuntimeError, "continuity unavailable"):
                bodies.set_active("body-b")
            self.assertEqual(bodies.active(), "phone")
            self.assertEqual(bodies.list()["body-b"]["status"], "MONITORED")


if __name__ == "__main__":
    unittest.main()

    def test_legacy_core_registry_is_migrated_on_startup(self):
        import json
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "bodies.json").write_text(json.dumps({
                    "active": "legacy-phone",
                    "battery": 87.0,
                    "bodies": {
                        "legacy-phone": {"type": "smartphone", "status": "ACTIVE"},
                        "legacy-glasses": {"type": "smart-glasses", "status": "MONITORED"},
                    },
                }), encoding="utf-8")
                sym = Symbiont(root)
                try:
                    manager = sym.continuity_shadow.body_manager
                    self.assertEqual(
                        set(manager.bodies), {"legacy-phone", "legacy-glasses"}
                    )
                    self.assertEqual(manager.state.active_body, "legacy-phone")
                    self.assertTrue(manager.authorize("legacy-phone"))
                    self.assertTrue(sym.continuity_shadow.ledger.verify())
                    self.assertEqual(sym.bodies.active(), "legacy-phone")
                    self.assertEqual(sym.bodies.battery(), 87.0)
                finally:
                    sym.close()
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old


class TestCoreBodiesSCA1DetachRevoke(unittest.TestCase):
    def test_detach_and_revoke_are_mirrored_and_survive_restart(self):
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sym = Symbiont(root)
                try:
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("lifecycle-a", "smartphone")
                    sym.bodies.register("lifecycle-b", "smart-glasses")
                    self.assertTrue(sym.bodies.set_active("lifecycle-a"))
                    self.assertTrue(sym.bodies.detach("lifecycle-a"))
                    self.assertIsNone(sym.bodies.active())
                    manager = sym.continuity_shadow.body_manager
                    self.assertEqual(manager.bodies["lifecycle-a"].status.value, "DETACHED")
                    self.assertEqual(sym.bodies.list()["lifecycle-a"]["status"], "DETACHED")

                    self.assertTrue(sym.bodies.set_active("lifecycle-b"))
                    self.assertTrue(sym.bodies.revoke("lifecycle-a"))
                    self.assertEqual(manager.bodies["lifecycle-a"].status.value, "REVOKED")
                    self.assertEqual(sym.bodies.list()["lifecycle-a"]["status"], "REVOKED")
                    self.assertFalse(sym.bodies.set_active("lifecycle-a"))
                    self.assertTrue(sym.continuity_shadow.ledger.verify())
                finally:
                    self.assertTrue(sym.close())

                restarted = Symbiont(root)
                try:
                    manager = restarted.continuity_shadow.body_manager
                    self.assertEqual(manager.bodies["lifecycle-a"].status.value, "REVOKED")
                    self.assertEqual(manager.bodies["lifecycle-b"].status.value, "ACTIVE")
                    self.assertFalse(manager.authorize("lifecycle-a"))
                    self.assertTrue(manager.authorize("lifecycle-b"))
                finally:
                    self.assertTrue(restarted.close())
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old

    def test_active_body_cannot_be_revoked(self):
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sym = Symbiont(Path(tmp))
                try:
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("active-revoke", "smartphone")
                    self.assertTrue(sym.bodies.set_active("active-revoke"))
                    with self.assertRaisesRegex(ValueError, "active body"):
                        sym.bodies.revoke("active-revoke")
                    self.assertTrue(sym.continuity_shadow.body_manager.authorize("active-revoke"))
                finally:
                    sym.close()
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old

    def test_sca1_detach_failure_does_not_publish_core_detach(self):
        from symbiont_core import Bodies
        with tempfile.TemporaryDirectory() as tmp:
            bodies = Bodies(Path(tmp) / "bodies.json")
            bodies.register("body-a")
            bodies.set_continuity_bridge(
                detach_callback=lambda _body_id: (_ for _ in ()).throw(RuntimeError("ledger unavailable"))
            )
            with self.assertRaisesRegex(RuntimeError, "ledger unavailable"):
                bodies.detach("body-a")
            self.assertEqual(bodies.list()["body-a"]["status"], "MONITORED")

    def test_sca1_revoke_failure_does_not_publish_core_revocation(self):
        from symbiont_core import Bodies
        with tempfile.TemporaryDirectory() as tmp:
            bodies = Bodies(Path(tmp) / "bodies.json")
            bodies.register("body-a")
            bodies.set_continuity_bridge(
                revoke_callback=lambda _body_id: (_ for _ in ()).throw(RuntimeError("ledger unavailable"))
            )
            with self.assertRaisesRegex(RuntimeError, "ledger unavailable"):
                bodies.revoke("body-a")
            self.assertEqual(bodies.list()["body-a"]["status"], "MONITORED")
