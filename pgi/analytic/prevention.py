"""Advisory-only predictive prevention for PGI v0.6.

This module classifies when human review may be warranted and emits
non-executable review proposals. It never applies mitigations or changes state.
"""
from __future__ import annotations
from typing import Any


class PGIPreventionAdvisor:
    VERSION = "PGI-PREVENTION/0.6"

    def evaluate(
        self,
        potential_result: dict[str, Any] | None,
        gradient_result: dict[str, Any] | None,
        prediction_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        base = {
            "schema": "PGI-PREVENTION-ADVISORY/1",
            "version": self.VERSION,
            "classification": "ADVISORY",
            "action": "NONE",
            "execution_permitted": False,
            "owner_approval_required": True,
        }
        if not isinstance(potential_result, dict) or not isinstance(gradient_result, dict):
            return {**base, "status": "UNKNOWN", "reason": "REQUIRED_ANALYSIS_MISSING",
                    "review_required": False, "proposals": []}

        findings = potential_result.get("findings")
        if not isinstance(findings, list) or not findings:
            return {**base, "status": "UNKNOWN", "reason": "POTENTIAL_FINDINGS_UNAVAILABLE",
                    "review_required": False, "proposals": []}

        known = [item for item in findings if isinstance(item, dict)
                 and item.get("classification") in {"PASS", "DEVIATION"}]
        if not known:
            return {**base, "status": "UNKNOWN", "reason": "NO_KNOWN_BOUNDARY_FINDINGS",
                    "review_required": False, "proposals": []}

        deviations = [item for item in known if item.get("classification") == "DEVIATION"]
        g_status = gradient_result.get("status")
        trend = gradient_result.get("trend") if g_status == "AVAILABLE" else "UNKNOWN"
        policy_events = gradient_result.get("policy_events", []) if g_status == "AVAILABLE" else []
        if not isinstance(policy_events, list):
            policy_events = []

        # A predictive output can add context, but never independently establish a fact.
        prediction_known = (isinstance(prediction_result, dict)
                            and prediction_result.get("status") == "AVAILABLE"
                            and prediction_result.get("classification") == "HYPOTHESIS")
        worsening = trend == "WORSENING"
        review_required = bool(deviations or policy_events or worsening)
        if not review_required:
            return {**base, "status": "AVAILABLE", "reason": "NO_REVIEW_TRIGGER_DETECTED",
                    "review_required": False, "signals": [], "proposals": []}

        signals = []
        if deviations:
            signals.append("BOUNDARY_DEVIATION")
        if worsening:
            signals.append("WORSENING_GRADIENT")
        signals.extend(str(event) for event in policy_events)
        if prediction_known:
            signals.append("CONDITIONAL_SCENARIOS_AVAILABLE")

        proposals = [{
            "proposal_id": "PGI-PR06-REVIEW-01",
            "title": "Проверить источник и динамику отклонения",
            "intent": "HUMAN_REVIEW",
            "suggested_checks": [
                "Проверить свежесть и происхождение исходных наблюдений.",
                "Сверить контракт и единицы измерения обеих сторон границы.",
                "Проверить последние изменения компонентов и подтверждённые взаимодействия.",
                "При необходимости подготовить отдельный план снижения риска и проверить его тестами до утверждения.",
            ],
            "not_an_instruction": True,
            "executable": False,
        }]
        return {**base, "status": "AVAILABLE", "reason": "HUMAN_REVIEW_ADVISED",
                "review_required": True, "signals": signals,
                "prediction_context": "HYPOTHESIS_ONLY" if prediction_known else "NOT_AVAILABLE",
                "proposals": proposals,
                "limitations": [
                    "Advisor не выбирает и не выполняет исправление.",
                    "Наличие DEVIATION не доказывает ущерб или причинность.",
                    "UNKNOWN не трактуется как PASS.",
                    "Прогноз не повышается до факта.",
                ]}
