"""TSK — корень доверия: включение владельцем, PIN из проверенного журнала, статус.

Вынесено из class Symbiont (symbiont_core.py) без изменения поведения.
Symbiont наследует TSKMixin, поэтому self здесь — это сам Symbiont.
"""
from __future__ import annotations


from core.symbiont import _core


class TSKMixin:
    TSK_PIN_EVENT = "tsk.enabled"

    def _tsk_pin_from_journal(self):
        """Latest TSK pin from the verified journal, or None. Raises if journal is corrupt."""
        pin = None
        for event in self.journal.all_events():
            if event.get("type") == self.TSK_PIN_EVENT and isinstance(event.get("payload"), dict):
                pin = event["payload"]
        return pin

    def _verify_tsk_pin(self, tsk):
        pin = self._tsk_pin_from_journal()
        if pin is None:
            raise _core.TSKPinError("TSK state has no pin in EventJournal")
        if (
            pin.get("node_id") != tsk.node_id()
            or not _core.hmac.compare_digest(
                str(pin.get("public_key_fingerprint", "")), tsk.public_key_fingerprint()
            )
        ):
            raise _core.TSKPinError("TSK state does not match the pinned fingerprint")
        return pin

    def _attach_tsk(self, tsk):
        tsk.record_identity_observation(
            identity_type="CoreIdentity",
            identity_id=self.identity.id(),
            public_key_fingerprint=_core.hashlib.sha256(
                str(self.identity.public_key()).encode("utf-8")
            ).hexdigest(),
            source="identity.json",
            reason=(
                "legacy_core_identity_requires_explicit_"
                "cryptographic_binding"
            ),
        )
        if self.scp_identity is not None:
            # Pass the live identity interface: encrypted-at-rest
            # NodeIdentity intentionally never exports its private key.
            tsk.adopt_node_identity(self.scp_identity)
        self.tsk = tsk
        self.tsk_initialization_error = None

    def enable_tsk(self, phrase=None):
        """Owner action: create a TSK root bound to the Core secret and pin it.

        With a phrase: the phrase must reproduce this Core identity exactly.
        Without a phrase: the existing secret.key is used. Both paths give the
        same TSK root, because secret.key is derived from the phrase. Neither
        the phrase nor the secret is stored in TSK or written to the journal.
        """
        if _core.TrustedSecurityKernel is None:
            raise _core.TSKError("TSK module is unavailable")
        core_secret = self.identity.secret_key()
        if phrase is not None:
            normalized = " ".join((phrase or "").strip().lower().split())
            if not _core.validate_recovery_phrase(normalized):
                raise _core.TSKError("Recovery phrase checksum is invalid")
            ids = _core.derive_identity(_core.derive_master_seed(normalized))
            if not (
                _core.hmac.compare_digest(ids["symbiont_id"], self.identity.id())
                and _core.hmac.compare_digest(ids["public_key"], str(self.identity.public_key()))
                and _core.hmac.compare_digest(ids["secret_key"], core_secret)
            ):
                raise _core.TSKError("Recovery phrase does not belong to this Symbiont")
            method = "core_secret_confirmed_by_phrase"
        else:
            method = "core_secret"
        if not core_secret:
            raise _core.TSKError("Core secret is missing")

        expected = _core.TrustedSecurityKernel.expected_root_from_core_secret(core_secret)
        state_path = self.root / "tsk_state.json"
        if self.tsk is not None:
            raise _core.TSKError("TSK state already exists; enabling twice is refused")
        if state_path.exists():
            pin = self._tsk_pin_from_journal()
            if (
                pin is None
                or pin.get("node_id") != expected["node_id"]
                or pin.get("public_key_fingerprint") != expected["public_key_fingerprint"]
            ):
                raise _core.TSKError("TSK state already exists; enabling twice is refused")
            # A state for the pinned key that cannot be loaded (damaged, cut,
            # or replaced by a foreign one) is set aside and rebuilt from the
            # same secret: the key comes out identical and matches the pin.
            moved = [_core.quarantine_file(state_path).name]
            marker_path = self.root / "tsk_recovery_marker.json"
            if marker_path.exists():
                try:
                    marker_ok = _core.json.loads(marker_path.read_text(encoding="utf-8")).get(
                        "node_id") == expected["node_id"]
                except Exception:
                    marker_ok = False
                if not marker_ok:
                    moved.append(_core.quarantine_file(marker_path).name)
            self.journal.append("tsk.state_repaired", {
                "node_id": expected["node_id"], "set_aside": moved, "actor": "owner_shell",
            })
        # Pin first: if creation is interrupted, retrying derives the same key.
        pin = self._tsk_pin_from_journal()
        if pin is None or pin.get("node_id") != expected["node_id"]:
            self.journal.append(self.TSK_PIN_EVENT, {
                "node_id": expected["node_id"],
                "public_key_fingerprint": expected["public_key_fingerprint"],
                "core_id": self.identity.id(),
                "method": method,
                "actor": "owner_shell",
            })
        tsk = _core.TrustedSecurityKernel.from_core_secret(core_secret, root=self.root)
        self._verify_tsk_pin(tsk)
        self._attach_tsk(tsk)
        return self.tsk_status()

    def enable_tsk_from_phrase(self, phrase):
        return self.enable_tsk(phrase)

    def _tsk_marker_method(self):
        try:
            return _core.json.loads(
                (self.root / "tsk_recovery_marker.json").read_text(encoding="utf-8")
            ).get("method")
        except Exception:
            return None

    def tsk_status(self):
        """Read-only TSK status for the owner."""
        state_exists = (self.root / "tsk_state.json").exists()
        result = {
            "enabled": self.tsk is not None,
            "state_file": state_exists,
            "initialization_error": self.tsk_initialization_error,
        }
        try:
            pin = self._tsk_pin_from_journal()
        except Exception as exc:
            pin = None
            result["pin_error"] = type(exc).__name__
        result["pinned"] = pin is not None
        if pin is not None:
            result["pinned_node_id"] = pin.get("node_id")
        tsk = self.tsk
        if tsk is not None:
            result.update({
                "node_id": tsk.node_id(),
                "public_key_fingerprint": tsk.public_key_fingerprint(),
                "pin_matches": bool(pin) and pin.get("node_id") == tsk.node_id()
                and pin.get("public_key_fingerprint") == tsk.public_key_fingerprint(),
                "state_integrity": tsk.get_integrity_status().get("status"),
                "recovery_bound": (self.root / "tsk_recovery_marker.json").exists(),
                "derivation": (pin or {}).get("method") or self._tsk_marker_method(),
                "trusted_peers": len(tsk.list_trusted(1.0)),
                "identity_bindings": len(tsk.list_identity_bindings()),
            })
        return result
