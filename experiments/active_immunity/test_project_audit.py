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


def test_discovers_security_patterns_without_exposing_credential_values(tmp_path):
    source = tmp_path / "security_edges.py"
    secret = "do-not-print-this-secret-value"
    source.write_text(
        "import os, ssl, tempfile, requests\n"
        f"api_key = {secret!r}\n"
        "context = ssl._create_unverified_context()\n"
        "response = requests.get('https://example.invalid', verify=False)\n"
        "temporary = tempfile.mktemp()\n"
        "os.chmod(temporary, 0o777)\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    rules = {item["rule_id"] for item in result["findings"]}
    assert {
        "PY-HARDCODED-CREDENTIAL-CANDIDATE",
        "PY-TLS-CERTIFICATE-VERIFICATION-DISABLED",
        "PY-HTTP-TLS-VERIFY-DISABLED",
        "PY-INSECURE-TEMPFILE-NAME",
        "PY-WORLD_ACCESS_FILE_MODE",
    } <= rules
    credential = next(
        item for item in result["findings"]
        if item["rule_id"] == "PY-HARDCODED-CREDENTIAL-CANDIDATE"
    )
    assert credential["value_redacted"] is True
    assert secret not in repr(result)


def test_dependency_discovery_reports_only_static_local_imports(tmp_path):
    package = tmp_path / "core"
    package.mkdir()
    (package / "identity.py").write_text("class NodeIdentity: pass\n", encoding="utf-8")
    (package / "security.py").write_text(
        "from core.identity import NodeIdentity\n", encoding="utf-8"
    )
    result = scan_project(tmp_path)
    discovery = result["dependency_discovery"]
    assert discovery["runtime_observed"] is False
    assert discovery["mode"] == "static_import_graph_with_coverage_accounting"
    assert discovery["status"] == "STATIC_ONLY_NO_KNOWN_GAPS"
    assert {
        (edge["source"], edge["target"], edge["relation"])
        for edge in discovery["edges"]
    } == {("core.security", "core.identity", "imports")}
    assert discovery["edges"][0]["status"] == "candidate"


def test_component_inventory_covers_immune_and_lifecycle_subsystems(tmp_path):
    (tmp_path / "symbiont_core.py").write_text(
        "from core.lifecycle import BackgroundLifecycle\n"
        "from core.sss.immune_memory import ImmuneMemory\n"
        "from core.sss.sis_integrity import SISIntegrity\n"
        "class EventJournal: pass\n"
        "class SecurityBootstrap: pass\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    inventory = result["component_inventory_details"]
    for component in ("event_journal", "security_bootstrap", "lifecycle", "immune_memory", "sis_integrity"):
        assert inventory[component]["present"] is True


def test_security_linkage_diagnostics_report_static_patterns_only(tmp_path):
    (tmp_path / "symbiont_core.py").write_text(
        """
class PermissionGate: pass
class SecurityBootstrap: pass
class ImmuneMemory: pass
class SISIntegrity: pass
class P2PNetwork: pass
class Symbiont:
    def __init__(self):
        self.permissions = PermissionGate()
        self.security_bootstrap = SecurityBootstrap()
        self.p2p = P2PNetwork()
        self.p2p.security_startup_guard = self.security_bootstrap.authorize_p2p_start
        self.immune_memory = ImmuneMemory()
        self.sis_integrity = SISIntegrity()
        self.journal.add_listener(self._record_immune_evidence, replay_existing=True)
""",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    diagnostic = result["security_linkage_diagnostics"]
    assert diagnostic["runtime_observed"] is False
    assert diagnostic["status"] == "PATTERNS_PRESENT"
    assert all(item["status"] == "STATIC_PATTERN_FOUND" for item in diagnostic["checks"])
    assert all("does not prove runtime" in item["limitation"] for item in diagnostic["checks"])


def test_security_linkage_diagnostics_mark_missing_patterns_unconfirmed(tmp_path):
    (tmp_path / "symbiont_core.py").write_text("class Symbiont: pass\n", encoding="utf-8")
    result = scan_project(tmp_path)
    diagnostic = result["security_linkage_diagnostics"]
    assert diagnostic["status"] == "REVIEW_REQUIRED"
    assert all(item["status"] == "NOT_CONFIRMED" for item in diagnostic["checks"])



def test_known_security_invariant_catalog_detects_coarse_body_authorization(tmp_path):
    (tmp_path / "security.py").write_text(
        "class PermissionGate:\n"
        "    def authorize_body_operation(self, operation, body_id=None):\n"
        "        return self.check('body_manage')\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    checks = result["security_invariant_diagnostics"]["checks"]
    finding = next(item for item in checks
                   if item["rule_id"] == "PY-COARSE-BODY-AUTHORIZATION")
    assert finding["status"] == "REVIEW_REQUIRED"
    assert finding["runtime_observed"] is False


def test_known_security_invariant_catalog_detects_optional_p2p_guard(tmp_path):
    (tmp_path / "p2p.py").write_text(
        "class P2PNetwork:\n"
        "    def start(self):\n"
        "        guard = self.security_startup_guard\n"
        "        if callable(guard):\n"
        "            allowed, reason = guard(self)\n"
        "            if not allowed:\n"
        "                return False\n"
        "        self.running = True\n"
        "        return True\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    rules = {item["rule_id"] for item in
             result["security_invariant_diagnostics"]["checks"]}
    assert "PY-P2P-OPTIONAL-STARTUP-GUARD" in rules



def test_known_security_invariant_catalog_accepts_mandatory_fail_closed_p2p_guard(tmp_path):
    (tmp_path / "p2p.py").write_text(
        "class P2PNetwork:\n"
        "    def start(self):\n"
        "        guard = self.security_startup_guard\n"
        "        if not callable(guard):\n"
        "            return False\n"
        "        allowed, reason = guard(self)\n"
        "        if allowed is not True:\n"
        "            return False\n"
        "        self.running = True\n"
        "        return True\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    rules = {item["rule_id"] for item in
             result["security_invariant_diagnostics"]["checks"]}
    assert "PY-P2P-OPTIONAL-STARTUP-GUARD" not in rules


def test_known_security_invariant_catalog_does_not_flag_operation_aware_body_check(tmp_path):
    (tmp_path / "security.py").write_text(
        "class PermissionGate:\n"
        "    def authorize_body_operation(self, operation, body_id=None):\n"
        "        if operation == 'activate':\n"
        "            return self.check('body_manage') and body_id is not None\n"
        "        return False\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    rules = {item["rule_id"] for item in
             result["security_invariant_diagnostics"]["checks"]}
    assert "PY-COARSE-BODY-AUTHORIZATION" not in rules



def test_risk_assessment_includes_security_invariant_candidates(tmp_path):
    (tmp_path / "symbiont_core.py").write_text(
        "class P2PNetwork:\n"
        "    def start(self):\n"
        "        guard = self.security_startup_guard\n"
        "        if callable(guard):\n"
        "            guard(self)\n"
        "        self.running = True\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    assessment = result["risk_assessment"]
    assert assessment["is_probability"] is False
    assert assessment["score"] == result["risk_index"]
    assert any(item["rule_id"] == "PY-P2P-OPTIONAL-STARTUP-GUARD"
               for item in assessment["items"])
    assert assessment["counts_by_severity"]["high"] == 1


def test_test_fixture_findings_receive_explicit_context_adjustment(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_secret.py").write_text("api_key = 'fixture-value'\n", encoding="utf-8")
    result = scan_project(tmp_path)
    item = result["risk_assessment"]["items"][0]
    assert item["test_context_adjustment"] == 0.5
    assert item["points"] < item["base_points"]


def test_dependency_discovery_resolves_absolute_and_relative_imports(tmp_path):
    package = tmp_path / "core"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "identity.py").write_text("class Identity: pass\n", encoding="utf-8")
    (package / "security.py").write_text(
        "from .identity import Identity\nimport core.identity\n", encoding="utf-8"
    )
    result = scan_project(tmp_path)
    discovery = result["dependency_discovery"]
    assert discovery["edge_count"] == 2
    assert all(edge["target"] == "core.identity" for edge in discovery["edges"])
    assert discovery["unresolved_count"] == 0


def test_dependency_discovery_reports_unresolved_local_and_dynamic_imports(tmp_path):
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "module.py").write_text(
        "import core.missing_module\n"
        "import importlib\n"
        "module = importlib.import_module(target_name)\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    discovery = result["dependency_discovery"]
    assert discovery["status"] == "PARTIAL"
    assert discovery["unresolved_count"] == 1
    assert discovery["dynamic_import_count"] == 1


def test_security_invariant_catalog_detects_optional_bootstrap_import(tmp_path):
    (tmp_path / "symbiont_core.py").write_text(
        "try:\n"
        "    from core.security_bootstrap import SecurityBootstrap\n"
        "except Exception:\n"
        "    SecurityBootstrap = None\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    diagnostic = result["security_invariant_diagnostics"]
    assert diagnostic["catalog_rule_count"] >= 3
    finding = next(item for item in diagnostic["checks"]
                   if item["rule_id"] == "PY-OPTIONAL-SECURITY-BOOTSTRAP-IMPORT")
    assert len(finding["source_sha256"]) == 64
    assert diagnostic["not_observed_is_not_pass"] is True


def test_catalog_reports_candidate_lab_opt_in_guard_without_claiming_runtime_pass(tmp_path):
    (tmp_path / "experiments").mkdir()
    (tmp_path / "experiments" / "candidate_lab.py").write_text(
        "class CandidateRejected(Exception): pass\n"
        "class CandidateLab:\n"
        "    def evaluate_unified_diff(self, allow_local_execution=False):\n"
        "        if not allow_local_execution:\n"
        "            raise CandidateRejected('disabled')\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    status = result["security_invariant_diagnostics"]["catalog_status"]
    assert status["PY-CANDIDATE-EXECUTION-NOT-OPT-IN"] == "STATIC_PATTERN_PRESENT_NOT_RUNTIME_VERIFIED"


def test_catalog_flags_candidate_lab_execution_without_opt_in_guard(tmp_path):
    (tmp_path / "candidate_lab.py").write_text(
        "class CandidateLab:\n"
        "    def evaluate_unified_diff(self, allow_local_execution=True):\n"
        "        return run_tests()\n",
        encoding="utf-8",
    )
    result = scan_project(tmp_path)
    checks = result["security_invariant_diagnostics"]["checks"]
    assert any(item["rule_id"] == "PY-CANDIDATE-EXECUTION-NOT-OPT-IN" for item in checks)
