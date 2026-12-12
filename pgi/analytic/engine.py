"""PGI v0.2 facade: observation, registry, static graph, and hypotheses."""
from __future__ import annotations
from pathlib import Path
from .observer import PGIObserver
from .registry import PGIRegistry
from .dependency import discover_dependencies
from .scenarios import PGIScenarioEngine
from .predictive import PGIPredictiveModel
from .prevention import PGIPreventionAdvisor
from .validation import PGISolutionValidator
from .learning import PGIPredictiveLearning


class PGIEngine:
    VERSION = "PGI/0.8"

    def __init__(self, core=None, project_root=None, learning_ledger=None):
        self.observer = PGIObserver(core)
        self.registry = PGIRegistry()
        self.scenarios = PGIScenarioEngine()
        self.predictive = PGIPredictiveModel()
        self.prevention = PGIPreventionAdvisor()
        self.solution_validator = PGISolutionValidator()
        self.learning = PGIPredictiveLearning(learning_ledger)
        self.project_root = Path(project_root).resolve() if project_root else None
        self._last_graph = None

    def observe(self):
        snapshot = self.observer.observe()
        snapshot["registry"] = self.registry.inventory(self.observer.core)
        snapshot["scenarios"] = self.scenarios.evaluate(snapshot)
        return snapshot

    def predict(self, gradient_result, horizon_seconds):
        """Build conditional read-only scenarios from a valid gradient result."""
        return self.predictive.predict(gradient_result, horizon_seconds)

    def advise_prevention(self, potential_result, gradient_result, prediction_result=None):
        """Return a non-executable human-review advisory; never applies changes."""
        return self.prevention.evaluate(potential_result, gradient_result, prediction_result)

    def record_prediction(self, prediction):
        return self.learning.record_prediction(prediction)

    def record_outcome(self, outcome):
        return self.learning.record_outcome(outcome)

    def learning_summary(self, boundary_id=None, unit=None):
        return self.learning.summary(boundary_id, unit)

    def validate_solution(self, proposal, known_component_ids=None):
        """Assess proposal completeness without applying or executing it."""
        return self.solution_validator.validate(proposal, known_component_ids)

    def discover(self, project_root=None):
        root = Path(project_root).resolve() if project_root else self.project_root
        if root is None:
            return {"status": "UNKNOWN", "reason": "project_root_not_configured"}
        self._last_graph = discover_dependencies(root)
        return self._last_graph

    def status(self):
        return {"version": self.VERSION, "mode": "READ_ONLY", "observer": self.observer.status(),
                "dependency_graph_status": (self._last_graph or {}).get("status", "NOT_RUN"),
                "learning": self.learning.status()}

    def detach(self):
        return self.observer.detach()
