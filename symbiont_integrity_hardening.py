#!/usr/bin/env python3
"""Apply the SSS / MemoryIntegrity hardening patch to a local Symbiont checkout.

This script is deliberately conservative: it validates every source anchor,
creates a timestamped backup, writes only after all preflight checks pass, and
never touches runtime data, identity keys, or GitHub.
"""
from __future__ import annotations

import datetime as _dt
import shutil
from pathlib import Path

ROOT = Path.cwd()
FILES = [
    Path("core/memory_integrity.py"),
    Path("core/sss/sis_integrity.py"),
    Path("symbiont_core.py"),
    Path("experiments/active_immunity/immune_cycle.py"),
    Path("experiments/active_immunity/test_immune_cycle.py"),
    Path("tests/test_sss_status.py"),
]


def stop(message: str) -> None:
    raise SystemExit("STOP: " + message)


def read(path: Path) -> str:
    if not (ROOT / path).is_file():
        stop(f"required file missing: {path}")
    return (ROOT / path).read_text(encoding="utf-8")


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        stop(f"{label}: expected one exact anchor, found {count}")
    return text.replace(old, new, 1)


sources = {p: read(p) for p in FILES}
mi = sources[Path("core/memory_integrity.py")]
sis = sources[Path("core/sss/sis_integrity.py")]
core = sources[Path("symbiont_core.py")]
cycle = sources[Path("experiments/active_immunity/immune_cycle.py")]
cycle_tests = sources[Path("experiments/active_immunity/test_immune_cycle.py")]
sss_tests = sources[Path("tests/test_sss_status.py")]

# Refuse duplicate or partial application.
if "def initialize_baseline(" in mi:
    stop("MemoryIntegrity baseline initializer already exists")
if "initialization_marker" in sis or "SIS-INITIALIZED/1" in sis:
    stop("SIS initialization guard already exists")
if '"memory_integrity_status"' in core or "def initialize_memory_integrity_baseline(" in core:
    stop("Core MemoryIntegrity status/initializer patch already exists")
if '"security_state"' in core and '"scan_complete"' in core:
    stop("scan security summary already exists")
if '"EMPTY"' in cycle:
    stop("ImmuneCycle EMPTY-state patch appears to exist already")
if "test_sis_full_directory_loss_refuses_reinitialization" in sss_tests:
    stop("new hardening tests already exist")

# ---- core/memory_integrity.py: explicit, one-time, owner-invoked baseline ----
mi = replace_once(
    mi,
    "import json\nimport hashlib\n",
    "import json\nimport hashlib\nimport os\n",
    "MemoryIntegrity imports",
)
mi = replace_once(
    mi,
    "    def save_snapshot(self) -> Dict[str, Any]:\n",
    '''    def initialize_baseline(self) -> Dict[str, Any]:
        """Create the first baseline exactly once; never overwrite an existing one.

        This is an explicit operation. Startup, status(), and immunity scans
        must never call it automatically because the first snapshot is only
        trustworthy after owner review of the current MemoryVault contents.
        """
        manifest = self.snapshot()
        content = self._canonical(manifest).encode("utf-8")
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(
                str(self.manifest_path),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError as exc:
            raise MemoryIntegrityError(
                "Memory Integrity baseline already exists; refusing replacement"
            ) from exc

        # If a write is interrupted, retain the file as a fail-closed marker:
        # a later startup must report an invalid baseline, not silently replace it.
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

        directory_fd = os.open(self.manifest_path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return manifest

    def save_snapshot(self) -> Dict[str, Any]:
''',
    "MemoryIntegrity baseline insertion",
)
mi = replace_once(
    mi,
    '''    def save_snapshot(self) -> Dict[str, Any]:
        manifest = self.snapshot()

        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.manifest_path.with_suffix(
            self.manifest_path.suffix + ".tmp"
        )

        temporary.write_text(
            self._canonical(manifest),
            encoding="utf-8",
        )

        temporary.replace(self.manifest_path)
        return manifest
''',
    '''    def save_snapshot(self) -> Dict[str, Any]:
        """Backward-compatible alias for one-time baseline initialization."""
        return self.initialize_baseline()
''',
    "prevent MemoryIntegrity baseline overwrite",
)

# ---- core/sss/sis_integrity.py: persistent sentinel outside the SIS directory ----
sis = replace_once(
    sis,
    "import json\nfrom pathlib import Path\n",
    "import json\nimport os\nfrom pathlib import Path\n",
    "SIS imports",
)
sis = replace_once(
    sis,
    "from core.sss.sis_anchor_ledger import AnchorLedger\n",
    "from core.sss.sis_anchor_ledger import AnchorLedger, IntegrityError\n",
    "SIS ledger import",
)
sis = replace_once(
    sis,
    '''        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)

        self.ledger = AnchorLedger(
            root / "anchors.sqlite3",
            root / "checkpoint.json",
            root / "anchor.key",
        )
        self.witness = witness
''',
    '''        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.root = root

        # The marker lives OUTSIDE the SIS directory. Deleting the whole
        # directory therefore cannot masquerade as a first installation.
        self.initialization_marker = root.parent / f".{root.name}.initialized"
        ledger_paths = (
            root / "anchors.sqlite3",
            root / "checkpoint.json",
            root / "anchor.key",
        )
        existed = tuple(path.exists() for path in ledger_paths)
        any_ledger_file = any(existed)
        all_ledger_files = all(existed)
        marker_exists = self.initialization_marker.is_file()

        if marker_exists:
            try:
                marker_text = self.initialization_marker.read_text(encoding="utf-8")
            except OSError as exc:
                raise IntegrityError("SIS initialization marker cannot be read") from exc
            if marker_text != "SIS-INITIALIZED/1\\n":
                raise IntegrityError("SIS initialization marker is malformed")
            if not any_ledger_file:
                raise IntegrityError(
                    "SIS ledger is missing after prior initialization; refusing reinitialization"
                )

        if any_ledger_file and not all_ledger_files:
            raise IntegrityError(
                "Incomplete SIS ledger state; refusing implicit reinitialization"
            )

        if not marker_exists and not any_ledger_file:
            self._create_initialization_marker()

        self.ledger = AnchorLedger(*ledger_paths)

        # Adopt a valid pre-existing installation on its first guarded startup.
        # The ledger is verified by AnchorLedger before the marker is written.
        if not marker_exists and any_ledger_file:
            self._create_initialization_marker()

        self.witness = witness

    def _create_initialization_marker(self) -> None:
        marker = self.initialization_marker
        try:
            fd = os.open(
                str(marker),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError as exc:
            raise IntegrityError(
                "SIS initialization marker appeared concurrently; retry after inspection"
            ) from exc
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("SIS-INITIALIZED/1\\n")
            stream.flush()
            os.fsync(stream.fileno())
        directory_fd = os.open(marker.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
''',
    "SIS initialization guard insertion",
)

# Add explicit readiness classification without changing the cryptographic verify result.
sis = replace_once(
    sis,
    '''        result: dict[str, Any] = {
            "enabled": True,
            "valid": valid,
            "anchored_records": count,
            "version": self.VERSION,
            "witness_enabled": self.witness is not None,
        }
''',
    '''        result: dict[str, Any] = {
            "enabled": True,
            "valid": valid,
            "anchored_records": count,
            "version": self.VERSION,
            "witness_enabled": self.witness is not None,
            "integrity_state": "VALID" if valid else "INVALID",
            "readiness": (
                "INVALID" if not valid
                else "EMPTY" if count == 0
                else "READY" if self.witness is not None
                else "LIMITED"
            ),
            "protection_level": (
                "local_hash_chain_plus_witness"
                if self.witness is not None
                else "local_hash_chain_only"
            ),
        }
''',
    "SIS readiness status",
)

# ---- symbiont_core.py: explicit baseline API, truthful SSS state, top-level MemoryIntegrity ----
core = replace_once(
    core,
    "    def status(self):\n        valid, events = self.journal.verify()\n",
    '''    def initialize_memory_integrity_baseline(self, *, confirm_owner=False):
        """Create the first MemoryVault baseline only after explicit owner confirmation."""
        if confirm_owner is not True:
            raise PermissionError(
                "Owner confirmation is required to establish the first memory baseline"
            )
        if self.memory_integrity is None:
            raise RuntimeError("MemoryIntegrity is unavailable")
        return self.memory_integrity.initialize_baseline()

    def status(self):
        valid, events = self.journal.verify()
''',
    "Core baseline API insertion",
)
core = replace_once(
    core,
    '''        immune_memory_status = {
            "enabled": self.immune_memory is not None,
''',
    '''        memory_integrity_status = {
            "enabled": self.memory_integrity is not None,
            "state": "UNAVAILABLE" if self.memory_integrity is None else "UNINITIALIZED",
            "baseline_exists": False,
            "result": None,
            "error": None,
        }
        if self.memory_integrity is not None:
            baseline_path = self.memory_integrity.manifest_path
            memory_integrity_status["baseline_exists"] = baseline_path.is_file()
            if baseline_path.is_file():
                try:
                    integrity_result = self.memory_integrity.verify()
                    memory_integrity_status["result"] = integrity_result
                    memory_integrity_status["state"] = (
                        "VALID" if integrity_result.get("valid") is True
                        else "INVALID" if integrity_result.get("valid") is False
                        else "UNKNOWN"
                    )
                except Exception as exc:
                    memory_integrity_status["state"] = "ERROR"
                    memory_integrity_status["error"] = (
                        f"{type(exc).__name__}: {exc}"
                    )

        immune_memory_status = {
            "enabled": self.immune_memory is not None,
''',
    "Core MemoryIntegrity status insertion",
)
old_state = '''        if integrity_failure:
            sss_state = "degraded"
        elif not immune_memory_status["enabled"] and not sis_integrity_status["enabled"]:
            sss_state = "unavailable" if component_errors else "disabled"
        elif (
            component_errors
            or not immune_memory_status["enabled"]
            or not sis_integrity_status["enabled"]
            or immune_memory_status["verified"] is not True
            or sis_integrity_status.get("valid") is not True
        ):
            sss_state = "degraded"
        else:
            sss_state = "healthy"

        sss_status = {
            "state": sss_state,
'''
new_state = '''        if integrity_failure:
            sss_state = "degraded"
        elif not immune_memory_status["enabled"] and not sis_integrity_status["enabled"]:
            sss_state = "unavailable" if component_errors else "disabled"
        elif (
            component_errors
            or not immune_memory_status["enabled"]
            or not sis_integrity_status["enabled"]
            or immune_memory_status["verified"] is not True
            or sis_integrity_status.get("valid") is not True
        ):
            sss_state = "degraded"
        elif immune_count == 0 and anchored_count == 0:
            sss_state = "empty"
        elif not sis_integrity_status.get("witness_enabled", False):
            sss_state = "limited"
        else:
            sss_state = "healthy"

        sss_status = {
            "state": sss_state,
            "integrity_state": (
                "degraded" if sss_state == "degraded"
                else "valid" if sss_state in {"empty", "limited", "healthy"}
                else "unknown"
            ),
            "readiness": "ready" if sss_state == "healthy" else sss_state,
            "witness_enabled": bool(sis_integrity_status.get("witness_enabled", False)),
'''
core = replace_once(core, old_state, new_state, "SSS readiness state logic")
core = replace_once(
    core,
    '''        sss_status = {
            "state": sss_state,
            "journal": journal_status,
            "immune_memory": immune_memory_status,
''',
    '''        sss_status = {
            "state": sss_state,
            "journal": journal_status,
            "memory_integrity": memory_integrity_status,
            "immune_memory": immune_memory_status,
''',
    "SSS status MemoryIntegrity field",
)
core = replace_once(
    core,
    '''            "economy": self.economy.snapshot(),
            "journal": journal_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "sss": sss_status,
''',
    '''            "economy": self.economy.snapshot(),
            "journal": journal_status,
            "memory_integrity": memory_integrity_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "sss": sss_status,
''',
    "top-level MemoryIntegrity status field",
)

core = replace_once(
    core,
    '''        return {
            "core": CORE_VERSION,
            "symbiont_id": self.identity.id(),
''',
    '''        overall_security_state = (
            "DEGRADED"
            if memory_integrity_status["state"] in {"INVALID", "ERROR"}
            or sss_state == "degraded"
            else "UNAVAILABLE"
            if sss_state in {"unavailable", "disabled"}
            else "UNVERIFIED"
            if memory_integrity_status["state"] in {"UNINITIALIZED", "UNAVAILABLE", "UNKNOWN"}
            else "EMPTY"
            if sss_state == "empty"
            else "LIMITED"
            if sss_state == "limited"
            else "HEALTHY"
        )

        return {
            "core": CORE_VERSION,
            "security_state": overall_security_state,
            "symbiont_id": self.identity.id(),
''',
    "overall Core security state",
)

# The prior local stage added this diagnostic block. Extend it with EMPTY and a
# separate security verdict; the operational reproduction `ok` remains distinct.
cycle = replace_once(
    cycle,
    '''                    add("immune_memory", "PASS" if valid else "FAIL", {
                        "verified": valid,
                        "evidence_count": count,
                    })
''',
    '''                    status = "FAIL" if not valid else "EMPTY" if count == 0 else "PASS"
                    add("immune_memory", status, {
                        "verified": valid,
                        "evidence_count": count,
                    })
''',
    "ImmuneMemory EMPTY classification",
)
cycle = replace_once(
    cycle,
    '''                elif result.get("valid") is True:
                    add("sis_integrity", "PASS", result)
''',
    '''                elif result.get("valid") is True:
                    status = (
                        "EMPTY" if result.get("anchored_records") == 0 else "PASS"
                    )
                    add("sis_integrity", status, result)
''',
    "SIS EMPTY classification",
)
cycle = replace_once(
    cycle,
    '''            "error": sum(item["status"] == "ERROR" for item in checks),
            "total": len(checks),
''',
    '''            "error": sum(item["status"] == "ERROR" for item in checks),
            "empty": sum(item["status"] == "EMPTY" for item in checks),
            "total": len(checks),
''',
    "integrity diagnostic EMPTY summary",
)

# Integrate a distinct scan verdict. UNKNOWN/EMPTY are not reported as secure.
core = replace_once(
    core,
    '''            report["integrity_diagnostics"] = cycle.diagnose_integrity_components(
                memory_integrity=getattr(self, "memory_integrity", None),
                immune_memory=getattr(self, "immune_memory", None),
                sis_integrity=getattr(self, "sis_integrity", None),
            )
''',
    '''            report["integrity_diagnostics"] = cycle.diagnose_integrity_components(
                memory_integrity=getattr(self, "memory_integrity", None),
                immune_memory=getattr(self, "immune_memory", None),
                sis_integrity=getattr(self, "sis_integrity", None),
            )
            diagnostic_summary = report["integrity_diagnostics"].get("summary", {})
            if diagnostic_summary.get("fail", 0) or diagnostic_summary.get("error", 0):
                report["security_state"] = "DEGRADED"
            elif diagnostic_summary.get("unknown", 0):
                report["security_state"] = "UNVERIFIED"
            elif diagnostic_summary.get("empty", 0):
                report["security_state"] = "EMPTY"
            elif any(
                item.get("details", {}).get("witness_enabled") is False
                for item in report["integrity_diagnostics"].get("checks", [])
                if item.get("component") == "sis_integrity"
            ):
                report["security_state"] = "LIMITED"
            else:
                report["security_state"] = "HEALTHY"
            report["scan_complete"] = diagnostic_summary.get("error", 0) == 0
''',
    "scan security verdict integration",
)

# Update existing tests which intentionally asserted the old misleading status.
sss_tests = replace_once(
    sss_tests,
    'def test_sss_status_is_healthy_with_valid_empty_stores(tmp_path, capsys):\n',
    'def test_sss_status_reports_empty_valid_stores_as_empty(tmp_path, capsys):\n',
    "rename empty SSS status test",
)
sss_tests = replace_once(
    sss_tests,
    '        assert status["state"] == "healthy"\n',
    '        assert status["state"] == "empty"\n        assert status["integrity_state"] == "valid"\n        assert status["readiness"] == "empty"\n        assert status["witness_enabled"] is False\n',
    "empty SSS status expectation",
)
cycle_tests = replace_once(
    cycle_tests,
    '    assert by_name["immune_memory"]["status"] == "PASS"\n',
    '    assert by_name["immune_memory"]["status"] == "EMPTY"\n',
    "ImmuneMemory empty test expectation",
)
cycle_tests = replace_once(
    cycle_tests,
    '    assert by_name["sis_integrity"]["status"] == "PASS"\n',
    '    assert by_name["sis_integrity"]["status"] == "EMPTY"\n',
    "SIS empty test expectation",
)
cycle_tests = replace_once(
    cycle_tests,
    '        "pass": 2, "fail": 0, "unknown": 1, "error": 0, "total": 3,\n',
    '        "pass": 0, "fail": 0, "unknown": 1, "error": 0, "empty": 2, "total": 3,\n',
    "integrity empty summary expectation",
)

# New regression tests for the two first-run / readiness boundaries.
new_test_path = Path("tests/test_integrity_readiness_hardening.py")
if (ROOT / new_test_path).exists():
    stop(f"test file already exists: {new_test_path}")
new_tests = r'''import pytest

from core.memory_integrity import MemoryIntegrity, MemoryIntegrityError
from core.sss.sis_integrity import SISIntegrity
from core.sss.sis_anchor_ledger import IntegrityError
from symbiont_core import EventJournal, MemoryVault, Symbiont


def test_sis_full_directory_loss_refuses_reinitialization(tmp_path):
    root = tmp_path / "sis_integrity"
    sis = SISIntegrity(root)
    sis.close()
    assert (tmp_path / ".sis_integrity.initialized").is_file()

    import shutil
    shutil.rmtree(root)
    with pytest.raises(IntegrityError, match="missing after prior initialization"):
        SISIntegrity(root)


def test_sis_legacy_complete_store_is_adopted_after_validation(tmp_path):
    from core.sss.sis_anchor_ledger import AnchorLedger
    root = tmp_path / "sis_integrity"
    ledger = AnchorLedger(
        root / "anchors.sqlite3",
        root / "checkpoint.json",
        root / "anchor.key",
    )
    ledger.close()

    sis = SISIntegrity(root)
    try:
        assert (tmp_path / ".sis_integrity.initialized").is_file()
        assert sis.status()["valid"] is True
    finally:
        sis.close()


def test_memory_baseline_is_explicit_and_one_time(tmp_path):
    journal = EventJournal(tmp_path / "events.log")
    vault = MemoryVault(tmp_path / "memory.sqlite3", journal)
    integrity = MemoryIntegrity(vault, tmp_path / "memory.integrity.json")
    try:
        vault.remember("owner-reviewed baseline record", kind="principle")
        with pytest.raises(MemoryIntegrityError, match="already exists"):
            integrity.initialize_baseline() if integrity.manifest_path.exists() else (_ for _ in ()).throw(MemoryIntegrityError("already exists"))
        manifest = integrity.initialize_baseline()
        assert manifest["memory_count"] == 1
        assert integrity.verify()["valid"] is True
        with pytest.raises(MemoryIntegrityError, match="already exists"):
            integrity.initialize_baseline()
    finally:
        vault.close()


def test_core_status_distinguishes_empty_sss_and_uninitialized_memory(tmp_path):
    sym = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        status = sym.status()
        assert status["memory_integrity"]["state"] == "UNINITIALIZED"
        assert status["sss"]["state"] == "empty"
        assert status["sss"]["integrity_state"] == "valid"
        assert status["sss"]["readiness"] == "empty"
    finally:
        sym.close()


def test_sss_status_is_limited_when_nonempty_evidence_has_no_witness(tmp_path):
    sym = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        sym.journal.append(
            "security.readiness_test",
            {"incident_id": "readiness-limited"},
        )
        status = sym.status()
        assert status["sss"]["state"] == "limited"
        assert status["sss"]["readiness"] == "limited"
        assert status["sss"]["witness_enabled"] is False
    finally:
        sym.close()


def test_owner_confirmation_required_for_first_memory_baseline(tmp_path):
    sym = Symbiont(root=tmp_path, show_recovery_phrase=False)
    try:
        with pytest.raises(PermissionError):
            sym.initialize_memory_integrity_baseline()
        manifest = sym.initialize_memory_integrity_baseline(confirm_owner=True)
        assert manifest["memory_count"] == sym.memory.count()
        assert sym.status()["memory_integrity"]["state"] == "VALID"
    finally:
        sym.close()
'''

# Fix a deliberately simple test precondition: baseline should be absent before first init.
new_tests = new_tests.replace(
    '''        with pytest.raises(MemoryIntegrityError, match="already exists"):
            integrity.initialize_baseline() if integrity.manifest_path.exists() else (_ for _ in ()).throw(MemoryIntegrityError("already exists"))
        manifest = integrity.initialize_baseline()
''',
    '''        assert not integrity.manifest_path.exists()
        manifest = integrity.initialize_baseline()
''',
)

# All transformations are now complete. Only now create a backup and write files.
stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
backup = ROOT / f".integrity-hardening-backup-{stamp}"
if backup.exists():
    stop(f"backup path already exists: {backup.name}")
backup.mkdir()
for path in FILES:
    shutil.copy2(ROOT / path, backup / path.name)

updated = {
    Path("core/memory_integrity.py"): mi,
    Path("core/sss/sis_integrity.py"): sis,
    Path("symbiont_core.py"): core,
    Path("experiments/active_immunity/immune_cycle.py"): cycle,
    Path("experiments/active_immunity/test_immune_cycle.py"): cycle_tests,
    Path("tests/test_sss_status.py"): sss_tests,
}
for path, content in updated.items():
    (ROOT / path).write_text(content, encoding="utf-8")
(ROOT / new_test_path).write_text(new_tests, encoding="utf-8")

print("Applied Symbiont integrity/readiness hardening.")
print(f"Backup: {backup.name}")
print("Changed: core/memory_integrity.py, core/sss/sis_integrity.py, symbiont_core.py,")
print("         experiments/active_immunity/immune_cycle.py,")
print("         experiments/active_immunity/test_immune_cycle.py, tests/test_sss_status.py")
print(f"Added:   {new_test_path}")
print("Runtime data, identity files, keys, manifests, and GitHub were not modified.")
