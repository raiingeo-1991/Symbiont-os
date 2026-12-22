import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from symbiont_core import Bodies, Shell, Symbiont
from core.continuity.body import BodyIdentity
from core.body_registry import this_device

HERE = this_device()        # тело нового Сима: «phone» в Termux, «computer» на компьютере


class TestBodyPermissionGate(unittest.TestCase):
    def test_gate_is_default_deny_and_blocks_all_lifecycle_mutations(self):
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sym = Symbiont(Path(tmp))
                try:
                    self.assertFalse(sym.permissions.check("body_manage"))
                    before = sym.bodies.list()
                    with self.assertRaises(PermissionError):
                        sym.bodies.register("denied-register")
                    self.assertEqual(sym.bodies.list(), before)
                    for operation in (
                        lambda: sym.bodies.set_active(HERE),
                        lambda: sym.bodies.detach(HERE),
                        lambda: sym.bodies.revoke(HERE),
                    ):
                        with self.assertRaises(PermissionError):
                            operation()
                    manager = sym.continuity_shadow.body_manager
                    self.assertNotIn("denied-register", manager.bodies)
                    self.assertEqual(manager.state.active_body, HERE)
                    with self.assertRaises(PermissionError):
                        manager.register(BodyIdentity.create(
                            body_type="phone", bridge_version="test", body_id="direct-bypass"
                        ))
                    with self.assertRaises(PermissionError):
                        manager.attach(HERE, activate=True)
                    with self.assertRaises(PermissionError):
                        manager.detach(HERE)
                    with self.assertRaises(PermissionError):
                        manager.revoke(HERE)
                    self.assertNotIn("direct-bypass", manager.bodies)
                finally:
                    self.assertTrue(sym.close())
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old

    def test_granted_capability_authorizes_body_lifecycle_and_sca1_bridge(self):
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sym = Symbiont(Path(tmp))
                try:
                    sym.permissions.allow("body_manage")
                    sym.bodies.register("allowed-a", "smartphone")
                    sym.bodies.register("allowed-b", "smart-glasses")
                    self.assertTrue(sym.bodies.set_active("allowed-a"))
                    self.assertTrue(sym.bodies.detach("allowed-a"))
                    self.assertTrue(sym.bodies.set_active("allowed-b"))
                    self.assertTrue(sym.bodies.revoke("allowed-a"))
                    manager = sym.continuity_shadow.body_manager
                    self.assertEqual(manager.bodies["allowed-a"].status.value, "REVOKED")
                    self.assertEqual(manager.state.active_body, "allowed-b")
                finally:
                    self.assertTrue(sym.close())
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old

    def test_explicit_registry_reconciliation_uses_same_gate(self):
        old = os.environ.get("SYMBIONT_SCA1_SHADOW")
        os.environ["SYMBIONT_SCA1_SHADOW"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sym = Symbiont(Path(tmp))
                try:
                    with self.assertRaises(PermissionError):
                        sym.reconcile_body_registry("core", confirm=True)
                finally:
                    self.assertTrue(sym.close())
        finally:
            if old is None:
                os.environ.pop("SYMBIONT_SCA1_SHADOW", None)
            else:
                os.environ["SYMBIONT_SCA1_SHADOW"] = old

    def test_permission_denial_happens_before_sca1_callback(self):
        with tempfile.TemporaryDirectory() as tmp:
            bodies = Bodies(Path(tmp) / "bodies.json")
            calls = []
            bodies.set_lifecycle_authorizer(lambda *_: False)
            bodies.set_continuity_bridge(
                register_callback=lambda *args: calls.append(("register", args)),
                activate_callback=lambda *args: calls.append(("activate", args)),
                detach_callback=lambda *args: calls.append(("detach", args)),
                revoke_callback=lambda *args: calls.append(("revoke", args)),
            )
            for operation in (
                lambda: bodies.register("blocked"),
                lambda: bodies.set_active("phone"),
                lambda: bodies.detach("phone"),
                lambda: bodies.revoke("phone"),
            ):
                with self.assertRaises(PermissionError):
                    operation()
            self.assertEqual(calls, [])
            self.assertNotIn("blocked", bodies.list())

    def test_shell_reports_denied_body_mutations_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            sym = Symbiont(Path(tmp))
            try:
                shell = Shell(sym)
                with patch("builtins.print") as printer:
                    self.assertTrue(shell.execute("body register shell-denied"))
                    self.assertTrue(shell.execute("body phone"))
                output = " ".join(str(call) for call in printer.call_args_list)
                self.assertIn("DENIED", output)
                self.assertNotIn("shell-denied", sym.bodies.list())
            finally:
                self.assertTrue(sym.close())


if __name__ == "__main__":
    unittest.main()
