from pgi.analytic.validation import PGISolutionValidator


def proposal(**overrides):
    data = {
        "proposal_id": "CHANGE-001",
        "title": "Example controlled change",
        "description": "A proposed change for human review.",
        "law_review_ref": "LAW-REVIEW-001",
        "rollback_ref": "ROLLBACK-PLAN-001",
        "target_components": ["PGI-C01", "PGI-C04"],
        "change_summary": ["Change one declared interface."],
        "tests_planned": ["Unit", "Integration", "Regression"],
        "evidence_refs": ["EV-001"],
        "impact_assessed": True,
        "law_compatibility_reviewed": True,
        "independent_verification_planned": True,
        "rollback_tested_or_test_planned": True,
    }
    data.update(overrides)
    return data


def test_complete_proposal_is_only_ready_for_owner_review():
    result = PGISolutionValidator().validate(proposal(), {"PGI-C01", "PGI-C04"})
    assert result["decision"] == "READY_FOR_OWNER_REVIEW"
    assert result["owner_decision"] == "PENDING"
    assert result["execution_permitted"] is False
    assert result["action"] == "NONE"


def test_missing_evidence_is_unknown_not_pass():
    result = PGISolutionValidator().validate(proposal(evidence_refs=[]))
    assert result["status"] == "UNKNOWN"
    assert result["decision"] == "INSUFFICIENT_INFORMATION"


def test_explicit_failed_safety_check_is_not_ready():
    result = PGISolutionValidator().validate(proposal(impact_assessed=False))
    assert result["decision"] == "NOT_READY"
    assert "DEVIATION" in [c["status"] for c in result["checks"]]


def test_unknown_target_component_stays_unknown():
    result = PGISolutionValidator().validate(proposal(), {"PGI-C01"})
    assert result["status"] == "UNKNOWN"
    assert result["decision"] == "INSUFFICIENT_INFORMATION"


def test_executable_payload_is_rejected():
    result = PGISolutionValidator().validate(proposal(command="rm -rf /"))
    assert result["decision"] == "NOT_READY"
    assert result["execution_permitted"] is False


def test_non_mapping_is_unknown():
    result = PGISolutionValidator().validate(None)
    assert result["status"] == "UNKNOWN"
    assert result["action"] == "NONE"
