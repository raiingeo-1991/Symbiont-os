"""Deterministic what-if projections for PGI (v0.5).

These are conditional hypotheses, not probabilities or facts. No action is taken.
"""
from __future__ import annotations

from math import isfinite
from typing import Any


class PGIPredictiveModel:
    VERSION = "PGI-PREDICTIVE/0.5"
    MAX_HORIZON_SECONDS = 30 * 24 * 60 * 60

    def predict(self, gradient: dict[str, Any], horizon_seconds: float) -> dict[str, Any]:
        base = {
            "schema": "PGI-PREDICTIVE-SCENARIOS/1",
            "version": self.VERSION,
            "classification": "HYPOTHESIS",
            "action": "NONE",
            "probabilities": None,
        }
        if not isinstance(gradient, dict) or gradient.get("status") != "AVAILABLE":
            return {**base, "status": "UNKNOWN", "reason": "GRADIENT_UNAVAILABLE", "scenarios": []}
        try:
            horizon = float(horizon_seconds)
            gap = float(gradient["latest_gap"])
            rate = float(gradient["rate"])
            acceleration = gradient.get("acceleration")
            acceleration = None if acceleration is None else float(acceleration)
        except (KeyError, TypeError, ValueError):
            return {**base, "status": "UNKNOWN", "reason": "MISSING_OR_INVALID_GRADIENT_FIELDS", "scenarios": []}
        values = [horizon, gap, rate] + ([] if acceleration is None else [acceleration])
        if not all(isfinite(v) for v in values) or horizon <= 0 or horizon > self.MAX_HORIZON_SECONDS:
            return {**base, "status": "UNKNOWN", "reason": "INVALID_HORIZON_OR_NONFINITE_INPUT", "scenarios": []}

        unit = gradient.get("unit")
        if not isinstance(unit, str) or not unit:
            return {**base, "status": "UNKNOWN", "reason": "UNIT_NOT_DECLARED", "scenarios": []}

        def project(sid: str, title: str, projected_rate: float, assumption: str):
            projected = gap + projected_rate * horizon
            return {
                "scenario_id": sid,
                "title": title,
                "assumption": assumption,
                "projected_gap": projected,
                "change_from_current": projected - gap,
                "unit": unit,
                "classification": "HYPOTHESIS",
                "confidence": "NOT_ESTIMATED",
            }

        scenarios = [
            project("PGI-P01", "Сохранение текущего темпа", rate,
                    "Текущая скорость изменения остаётся постоянной; ускорение не учитывается."),
            project("PGI-P02", "Стабилизация", 0.0,
                    "После текущего наблюдения скорость изменения становится нулевой."),
            project("PGI-P03", "Обратное изменение", -abs(rate),
                    "Скорость меняет знак и имеет ту же абсолютную величину; это условный сценарий, не прогноз восстановления."),
        ]
        if acceleration is not None:
            projected = gap + rate * horizon + 0.5 * acceleration * horizon * horizon
            scenarios.append({
                "scenario_id": "PGI-P04", "title": "Продолжение текущего ускорения",
                "assumption": "Текущие скорость и ускорение сохраняются на всём горизонте.",
                "projected_gap": projected, "change_from_current": projected - gap,
                "unit": unit, "classification": "HYPOTHESIS", "confidence": "NOT_ESTIMATED",
            })
        return {
            **base, "status": "AVAILABLE", "reason": "CONDITIONAL_DETERMINISTIC_WHAT_IF",
            "boundary_id": gradient.get("boundary_id"),
            "horizon_seconds": horizon,
            "scenario_count": len(scenarios),
            "scenarios": scenarios,
            "uncertainty": {
                "status": "NOT_QUANTIFIED",
                "limitations": [
                    "Сценарии не имеют вероятностей.",
                    "Не моделируются внешние воздействия и смена режима системы.",
                    "Экстраполяция действительна только как условное what-if на заданном горизонте.",
                ],
            },
        }
