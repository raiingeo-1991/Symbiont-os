from experiments.active_immunity.project_audit import scan_project


def test_detects_source_and_test_findings_separately(tmp_path):
    (tmp_path / "source.py").write_text("import os\nos.system('echo x')\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_sample.py").write_text("eval(user_input)\n", encoding="utf-8")
    result = scan_project(tmp_path)
    assert result["scan_complete"] is True
    assert result["coverage"]["source_files_scanned"] == 1
    assert result["coverage"]["test_files_scanned"] == 1
    assert result["coverage"]["source_findings"] == 1
    assert result["coverage"]["test_findings"] == 1


def test_does_not_execute_scanned_source(tmp_path):
    marker = tmp_path / "executed.txt"
    (tmp_path / "sample.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('bad')\n", encoding="utf-8"
    )
    scan_project(tmp_path)
    assert not marker.exists()


def test_parse_error_makes_scan_incomplete(tmp_path):
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    result = scan_project(tmp_path)
    assert result["scan_complete"] is False
    assert result["errors"]


def test_risk_index_is_not_probability(tmp_path):
    (tmp_path / "sample.py").write_text("eval(user_input)\n", encoding="utf-8")
    result = scan_project(tmp_path)
    assert result["risk_index_is_probability"] is False
    assert result["verdict"] == "CANDIDATES_ONLY_NOT_A_SECURITY_CERTIFICATION"


def test_excludes_local_backup_and_prepatch_directories(tmp_path):
    active = tmp_path / "active"
    active.mkdir()
    (active / "module.py").write_text("VALUE = 1\n", encoding="utf-8")

    backup_names = [
        ".stage5-prepatch-20261125",
        ".identity-p0-prepatch-20261127-193723",
        ".immune-stage1-backup-20261128",
        ".stage1a-backup",
        ".stage1b-backup",
    ]
    for name in backup_names:
        directory = tmp_path / name
        directory.mkdir()
        (directory / "old_copy.py").write_text("eval('not scanned')\n", encoding="utf-8")

    result = scan_project(tmp_path)
    assert result["scan_complete"] is True
    assert result["coverage"]["source_files_scanned"] == 1
    assert result["finding_count"] == 0
    assert result["files_skipped"] == len(backup_names)


def test_component_inventory_uses_python_declarations_not_filenames(tmp_path):
    (tmp_path / "symbiont_core.py").write_text(
        """
class PermissionGate: pass
class Economy: pass
class P2PNetwork: pass
class Symbiont:
    def __init__(self):
        self.permissions = PermissionGate()
        self.economy = Economy()
        self.p2p = P2PNetwork()
""",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    assert result["component_inventory"]["permission_gate"] is True
    assert result["component_inventory"]["economy"] is True
    assert result["component_inventory"]["p2p"] is True
    details = result["component_inventory_details"]
    assert details["economy"]["declared"] == ["Economy"]
    assert "Economy" in details["economy"]["core_referenced"]
