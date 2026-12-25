"""TSK — корень доверия: включение владельцем, PIN из проверенного журнала, статус.

Вынесено из class Symbiont (symbiont_core.py) без изменения поведения.
Symbiont наследует TSKMixin, поэтому self здесь — это сам Symbiont.
"""
from __future__ import annotations


from core import provenance
from core.symbiont import _core


class TSKMixin:
    TSK_PIN_EVENT = "tsk.enabled"
    TSK_SEAL_FILE = "tsk_state.seal.json"
    TSK_SEAL_EVENT = "tsk.seal_created"
    TSK_SEAL_PURPOSE = "tsk-state-seal/1"

    # ---------- SIS seal over tsk_state.json ----------
    #
    # tsk_state.json is signed with the private key stored in the same file, so
    # its signature proves consistency, not origin: whoever can write the file
    # can add a trusted node and sign again. The seal is an HMAC over the whole
    # file with a key derived from the SIS anchor key (as for the memory seal),
    # refreshed by the Core after every TSK save. Once created, its existence is
    # recorded in the journal, so deleting the seal is a failure, not a reset.
    # Same security domain caveat as SIS: this is not protection against an
    # attacker who reads the SIS key too.

    def _tsk_seal_key(self):
        sis = getattr(self, "sis_integrity", None)
        if sis is None:
            return None
        try:
            return sis.derive_key(self.TSK_SEAL_PURPOSE)
        except Exception:
            return None

    @staticmethod
    def _tsk_seal_mac(key, state_bytes):
        digest = _core.hashlib.sha256(state_bytes).digest()
        return _core.hmac.new(key, b"TSK-STATE-SEAL/1:" + digest, _core.hashlib.sha256).hexdigest()

    def _write_tsk_seal(self, state_path=None):
        key = self._tsk_seal_key()
        if key is None:
            self.tsk_seal_state = "unavailable"
            return False
        state_path = state_path or (self.root / "tsk_state.json")
        try:
            from core.utils import atomic_write
            mac = self._tsk_seal_mac(key, state_path.read_bytes())
            atomic_write(self.root / self.TSK_SEAL_FILE,
                         _core.json.dumps({"version": "TSK-SEAL/1", "mac": mac}))
            self.tsk_seal_state = "valid"
            return True
        except Exception as exc:
            self.tsk_seal_state = "write_failed"
            try:
                self.journal.append("tsk.seal_write_failed", {"error_type": type(exc).__name__})
            except Exception:
                pass
            return False

    def _tsk_seal_was_created(self):
        return any(e.get("type") == self.TSK_SEAL_EVENT for e in self.journal.all_events())

    def _check_tsk_seal(self):
        """Raise TSKPinError if tsk_state.json does not match its seal."""
        key = self._tsk_seal_key()
        if key is None:
            self.tsk_seal_state = "unavailable"
            return "unavailable"
        seal_path = self.root / self.TSK_SEAL_FILE
        if not seal_path.exists():
            if self._tsk_seal_was_created():
                self.tsk_seal_state = "missing"
                raise _core.TSKPinError("TSK seal is missing although it was created")
            # First start with a seal-aware Core: seal what the pin already verified.
            self._seal_tsk_first_time()
            return "created"
        try:
            doc = _core.json.loads(seal_path.read_text(encoding="utf-8"))
            expected = self._tsk_seal_mac(key, (self.root / "tsk_state.json").read_bytes())
            ok = isinstance(doc, dict) and _core.hmac.compare_digest(str(doc.get("mac", "")), expected)
        except Exception:
            ok = False
        if not ok:
            self.tsk_seal_state = "mismatch"
            raise _core.TSKPinError("TSK state does not match its SIS seal")
        self.tsk_seal_state = "valid"
        return "valid"

    def _seal_tsk_first_time(self):
        if self._write_tsk_seal() and not self._tsk_seal_was_created():
            self.journal.append(self.TSK_SEAL_EVENT, {"purpose": self.TSK_SEAL_PURPOSE})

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
        provenance.guard("tsk.enable")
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
        self._seal_tsk_first_time()
        tsk.state_observer = self._write_tsk_seal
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
            "seal": getattr(self, "tsk_seal_state", None),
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
