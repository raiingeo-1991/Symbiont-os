"""Unified read-only PGI core orchestration (v0.9).

Composes the six PGI mechanisms without adding autonomous execution. It accepts
explicitly supplied, provenance-bearing observations and declared contracts.
It never mutates Symbiont state or infers physical electrical quantities.
"""
from __future__ import annotations

from typing import Any, Iterable

from .gradient import GradientPolicy, PGIGradientAnalyzer
from .potential import PGIPotentialAnalyzer, PotentialBoundary
from .predictive import PGIPredictiveModel
from .prevention import PGIPreventionAdvisor
from .validation import PGISolutionValidator


class PGICore:
    VERSION = "PGI-CORE/0.9"

    def __init__(self, boundaries: Iterable[PotentialBoundary] = (),
                 gradient_policy: GradientPolicy | None = None):
        self.boundaries = tuple(boundaries)
        ids = [item.boundary_id for item in self.boundaries]
        if len(ids) != len(set(ids)):
            raise ValueError("boundary_id values must be unique")
        self.potential = PGIPotentialAnalyzer(self.boundaries)
        self.gradient_policy = gradient_policy or GradientPolicy()
        self.predictive = PGIPredictiveModel()
        self.prevention = PGIPreventionAdvisor()
        self.solution_validator = PGISolutionValidator()

    def analyze_boundary(self, boundary_id: str, history: Iterable[dict[str, Any]],
                         horizon_seconds: float | None = None) -> dict[str, Any]:
        """Run the ordered analysis pipeline for one declared boundary.

        The result preserves each mechanism's status separately. A later stage
        is UNKNOWN when its prerequisites are unavailable; no UNKNOWN is
        silently converted into PASS.
        """
        boundary = next((b for b in self.boundaries if b.boundary_id == boundary_id), None)
        if boundary is None:
            return self._unknown("BOUNDARY_NOT_REGISTERED", boundary_id=boundary_id)
        snapshots = list(history)
        if not snapshots:
            return self._unknown("NO_OBSERVATIONS", boundary_id=boundary_id)

        current = snapshots[-1]
        previous = snapshots[-2] if len(snapshots) >= 2 else None
        potential_result = self.potential.analyze(current, previous)
        gradient_result = PGIGradientAnalyzer(boundary, self.gradient_policy).analyze(snapshots)

        if horizon_seconds is None:
            prediction_result = {"status": "UNKNOWN", "reason": "HORIZON_NOT_SUPPLIED",
                                 "classification": "HYPOTHESIS", "scenarios": [], "action": "NONE"}
        else:
            prediction_result = self.predictive.predict(gradient_result, horizon_seconds)

        prevention_result = self.prevention.evaluate(
            potential_result, gradient_result, prediction_result
        )
        return {
            "schema": "PGI-CORE-ANALYSIS/1",
            "version": self.VERSION,
            "status": self._overall_status(potential_result, gradient_result),
            "boundary_id": boundary_id,
            "observation_count": len(snapshots),
            "mechanisms": {
                "step_potential": potential_result,
                "gradient": gradient_result,
                "scenario_prediction": prediction_result,
                "predictive_prevention": prevention_result,
            },
            "classification_rules": {
                "observations": "SOURCE_DERIVED",
                "potential_and_gradient": "ANALYSIS",
                "scenarios": "HYPOTHESIS",
                "prevention": "ADVISORY_ONLY",
            },
            "action": "NONE",
            "execution_permitted": False,
            "owner_approval_required": True,
            "limitations": [
                "Only explicitly declared same-unit metrics are compared.",
                "Static dependencies are not treated as runtime interactions.",
                "Scenario projections have no assigned probabilities.",
                "No code, memory, permission, trust root, or policy is modified.",
            ],
        }

    def validate_proposal(self, proposal: Any) -> dict[str, Any]:
        known = {component_id for component_id in (
            "PGI-C01", "PGI-C02", "PGI-C03", "PGI-C04", "PGI-C05", "PGI-C06", "PGI-C07"
        )}
        return self.solution_validator.validate(proposal, known_component_ids=known)

    def status(self) -> dict[str, Any]:
        return {
            "version": self.VERSION,
            "mode": "READ_ONLY",
            "registered_boundary_count": len(self.boundaries),
            "mechanisms": [
                "STEP_POTENTIAL_ANALYSIS", "GRADIENT_ANALYSIS",
                "MULTI_SCENARIO_PREDICTIVE_MODELING", "PREDICTIVE_PREVENTION",
                "SOLUTION_VALIDATION", "PREDICTIVE_LEARNING",
            ],
            "automatic_execution": False,
            "automatic_model_updates": False,
            "automatic_threshold_updates": False,
            "action": "NONE",
        }

    @staticmethod
    def _overall_status(potential: dict, gradient: dict) -> str:
        if potential.get("status") == "UNKNOWN" and gradient.get("status") == "UNKNOWN":
            return "UNKNOWN"
        return "AVAILABLE"

    @staticmethod
    def _unknown(reason: str, **fields: Any) -> dict[str, Any]:
        return {"schema": "PGI-CORE-ANALYSIS/1", "version": PGICore.VERSION,
                "status": "UNKNOWN", "reason": reason, "action": "NONE",
                "execution_permitted": False, **fields}
