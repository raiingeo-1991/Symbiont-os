"""Non-executing validation gate for proposed PGI/Symbiont changes.

The validator checks proposal completeness and declared safety evidence only.
It does not inspect or execute patches, commands, tests, or rollback procedures.
"""
from __future__ import annotations
from typing import Any


class PGISolutionValidator:
    VERSION = "PGI-SOLUTION-VALIDATION/0.7"
    REQUIRED_TEXT = ("proposal_id", "title", "description", "law_review_ref", "rollback_ref")
    REQUIRED_LISTS = ("target_components", "change_summary", "tests_planned", "evidence_refs")
    FORBIDDEN_KEYS = {"execute", "command", "shell", "apply", "patch_content", "script"}

    def validate(self, proposal: Any, known_component_ids: set[str] | None = None) -> dict[str, Any]:
        base = {
            "schema": "PGI-SOLUTION-VALIDATION/1",
            "version": self.VERSION,
            "classification": "ASSESSMENT",
            "action": "NONE",
            "execution_permitted": False,
            "owner_approval_required": True,
        }
        if not isinstance(proposal, dict):
            return {**base, "status": "UNKNOWN", "decision": "INSUFFICIENT_INFORMATION",
                    "reason": "PROPOSAL_NOT_A_MAPPING", "checks": [], "issues": ["Proposal must be a mapping."]}

        issues: list[str] = []
        checks: list[dict[str, Any]] = []
        forbidden = sorted(k for k in proposal if str(k).lower() in self.FORBIDDEN_KEYS)
        checks.append({"check_id": "SV01", "name": "NON_EXECUTABLE_INPUT", "status": "PASS" if not forbidden else "DEVIATION"})
        if forbidden:
            issues.append("Executable or patch payload fields are not accepted: " + ", ".join(forbidden))

        missing = [k for k in self.REQUIRED_TEXT if not isinstance(proposal.get(k), str) or not proposal[k].strip()]
        checks.append({"check_id": "SV02", "name": "IDENTITY_AND_REFERENCES", "status": "PASS" if not missing else "UNKNOWN"})
        if missing:
            issues.append("Missing required text/reference fields: " + ", ".join(missing))

        invalid_lists = [k for k in self.REQUIRED_LISTS if not isinstance(proposal.get(k), list) or not proposal[k]]
        checks.append({"check_id": "SV03", "name": "SCOPE_AND_TEST_PLAN", "status": "PASS" if not invalid_lists else "UNKNOWN"})
        if invalid_lists:
            issues.append("Missing or empty list fields: " + ", ".join(invalid_lists))

        targets = proposal.get("target_components")
        if isinstance(targets, list) and targets:
            if any(not isinstance(x, str) or not x.strip() for x in targets):
                target_status = "DEVIATION"
                issues.append("Target component IDs must be non-empty strings.")
            elif known_component_ids is not None and any(x not in known_component_ids for x in targets):
                target_status = "UNKNOWN"
                issues.append("One or more target component IDs are not in the supplied registry.")
            else:
                target_status = "PASS"
        else:
            target_status = "UNKNOWN"
        checks.append({"check_id": "SV04", "name": "TARGET_COMPONENTS", "status": target_status})

        # Explicit declarations are required; absence is UNKNOWN, not a pass.
        declarations = {
            "impact_assessed": "SV05",
            "law_compatibility_reviewed": "SV06",
            "independent_verification_planned": "SV07",
            "rollback_tested_or_test_planned": "SV08",
        }
        for field, check_id in declarations.items():
            value = proposal.get(field)
            status = "PASS" if value is True else ("DEVIATION" if value is False else "UNKNOWN")
            checks.append({"check_id": check_id, "name": field.upper(), "status": status})
            if status != "PASS":
                issues.append(f"{field} is not confirmed true.")

        statuses = [c["status"] for c in checks]
        if "DEVIATION" in statuses:
            status, decision = "AVAILABLE", "NOT_READY"
        elif "UNKNOWN" in statuses:
            status, decision = "UNKNOWN", "INSUFFICIENT_INFORMATION"
        else:
            status, decision = "AVAILABLE", "READY_FOR_OWNER_REVIEW"

        return {
            **base, "status": status, "decision": decision,
            "proposal_id": proposal.get("proposal_id"),
            "checks": checks, "issues": issues,
            "owner_decision": "PENDING",
            "limitations": [
                "PASS means proposal metadata and declared evidence are complete; it does not prove the change is safe.",
                "The validator does not read or execute source patches, commands, tests, or rollback procedures.",
                "Law compatibility is based on a supplied review reference and declaration, not an independent legal interpretation.",
                "Owner approval remains separate and is never inferred.",
            ],
        }
