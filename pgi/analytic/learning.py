"""PGI v0.8 predictive learning ledger.

Learns by evaluating prior hypotheses against later observed outcomes. It does
not train a model, assign probabilities, or modify thresholds/policies.
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any


class PGIPredictiveLearning:
    VERSION = "PGI-LEARNING/0.8"
    SCHEMA = "PGI-LEARNING-LEDGER/1"

    def __init__(self, ledger_path: str | Path | None = None):
        self.ledger_path = Path(ledger_path) if ledger_path is not None else None
        self._lock = threading.RLock()
        self._predictions: dict[str, dict[str, Any]] = {}
        self._outcomes: dict[str, dict[str, Any]] = {}
        self._load_error: str | None = None
        if self.ledger_path is not None and self.ledger_path.exists():
            self._load()

    @staticmethod
    def _finite_number(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))

    @staticmethod
    def _refs(value: Any) -> bool:
        return isinstance(value, list) and bool(value) and all(isinstance(x, str) and x.strip() for x in value)

    def _append(self, event: dict[str, Any]) -> None:
        if self.ledger_path is None:
            return
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()

    def _load(self) -> None:
        try:
            with self.ledger_path.open("r", encoding="utf-8") as handle:
                for number, line in enumerate(handle, 1):
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    if event.get("schema") != self.SCHEMA:
                        raise ValueError(f"unsupported_schema_at_line_{number}")
                    kind, item = event.get("kind"), event.get("record")
                    if not isinstance(item, dict):
                        raise ValueError(f"invalid_record_at_line_{number}")
                    if kind == "PREDICTION":
                        self._predictions[item["prediction_id"]] = item
                    elif kind == "OUTCOME":
                        self._outcomes[item["prediction_id"]] = item
                    else:
                        raise ValueError(f"unknown_event_at_line_{number}")
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            self._load_error = str(exc)

    def record_prediction(self, prediction: dict[str, Any]) -> dict[str, Any]:
        """Register a forecast hypothesis for later comparison with an outcome."""
        if self._load_error:
            return self._result("UNKNOWN", "LEDGER_UNAVAILABLE", error=self._load_error)
        required = ("prediction_id", "boundary_id", "target_time", "forecast_value", "unit", "source_refs")
        if not isinstance(prediction, dict) or any(k not in prediction for k in required):
            return self._result("UNKNOWN", "MISSING_PREDICTION_FIELDS")
        pid, boundary, unit = prediction["prediction_id"], prediction["boundary_id"], prediction["unit"]
        if not all(isinstance(x, str) and x.strip() for x in (pid, boundary, unit)):
            return self._result("UNKNOWN", "INVALID_IDENTIFIERS_OR_UNIT")
        if not self._finite_number(prediction["target_time"]) or not self._finite_number(prediction["forecast_value"]):
            return self._result("UNKNOWN", "INVALID_NUMERIC_FIELDS")
        if not self._refs(prediction["source_refs"]):
            return self._result("UNKNOWN", "PROVENANCE_REQUIRED")
        if prediction.get("classification", "HYPOTHESIS") != "HYPOTHESIS":
            return self._result("UNKNOWN", "PREDICTION_MUST_REMAIN_HYPOTHESIS")
        item = {**prediction, "schema": self.SCHEMA, "classification": "HYPOTHESIS", "status": "PENDING_OUTCOME"}
        with self._lock:
            if pid in self._predictions:
                return self._result("UNKNOWN", "DUPLICATE_PREDICTION_ID")
            self._append({"schema": self.SCHEMA, "kind": "PREDICTION", "record": item})
            self._predictions[pid] = item
        return self._result("RECORDED", "AWAITING_OBSERVED_OUTCOME", prediction_id=pid, action="NONE")

    def record_outcome(self, outcome: dict[str, Any]) -> dict[str, Any]:
        """Compare a later, evidenced observation with one registered forecast."""
        if self._load_error:
            return self._result("UNKNOWN", "LEDGER_UNAVAILABLE", error=self._load_error)
        if not isinstance(outcome, dict):
            return self._result("UNKNOWN", "INVALID_OUTCOME")
        pid = outcome.get("prediction_id")
        with self._lock:
            prediction = self._predictions.get(pid) if isinstance(pid, str) else None
            if prediction is None:
                return self._result("UNKNOWN", "PREDICTION_NOT_FOUND")
            if pid in self._outcomes:
                return self._result("UNKNOWN", "OUTCOME_ALREADY_RECORDED")
            if not self._finite_number(outcome.get("observed_time")) or not self._finite_number(outcome.get("actual_value")):
                return self._result("UNKNOWN", "INVALID_OUTCOME_NUMERIC_FIELDS")
            if outcome["observed_time"] < prediction["target_time"]:
                return self._result("UNKNOWN", "OUTCOME_PRECEDES_FORECAST_TARGET")
            if outcome.get("unit") != prediction["unit"]:
                return self._result("UNKNOWN", "UNIT_MISMATCH")
            if not self._refs(outcome.get("source_refs")):
                return self._result("UNKNOWN", "OUTCOME_PROVENANCE_REQUIRED")
            item = {**outcome, "schema": self.SCHEMA, "classification": "OBSERVED_OUTCOME"}
            error = float(outcome["actual_value"]) - float(prediction["forecast_value"])
            item["signed_error"] = error
            item["absolute_error"] = abs(error)
            self._append({"schema": self.SCHEMA, "kind": "OUTCOME", "record": item})
            self._outcomes[pid] = item
        return self._result("EVALUATED", "FORECAST_COMPARED_WITH_OBSERVED_OUTCOME",
                             prediction_id=pid, signed_error=error, absolute_error=abs(error),
                             unit=prediction["unit"], classification="EVALUATION", action="NONE")

    def summary(self, boundary_id: str | None = None, unit: str | None = None) -> dict[str, Any]:
        if self._load_error:
            return self._result("UNKNOWN", "LEDGER_UNAVAILABLE", error=self._load_error)
        rows = []
        for pid, outcome in self._outcomes.items():
            prediction = self._predictions[pid]
            if boundary_id is not None and prediction["boundary_id"] != boundary_id:
                continue
            if unit is not None and prediction["unit"] != unit:
                continue
            rows.append(outcome)
        if not rows:
            return self._result("UNKNOWN", "NO_COMPARABLE_OUTCOMES", evaluated_count=0,
                                 pending_count=sum(1 for p in self._predictions.values() if p["prediction_id"] not in self._outcomes))
        errors = [float(row["absolute_error"]) for row in rows]
        return self._result("AVAILABLE", "DESCRIPTIVE_HISTORICAL_EVALUATION",
                            evaluated_count=len(rows), mean_absolute_error=sum(errors) / len(errors),
                            max_absolute_error=max(errors), unit=rows[0]["unit"],
                            boundary_id=boundary_id, pending_count=sum(1 for p in self._predictions.values() if p["prediction_id"] not in self._outcomes),
                            limitation="Историческая оценка не гарантирует точность будущих прогнозов и не меняет модель или пороги.")

    def status(self) -> dict[str, Any]:
        return {"version": self.VERSION, "ledger_status": "CORRUPT_OR_UNREADABLE" if self._load_error else "AVAILABLE",
                "prediction_count": len(self._predictions), "outcome_count": len(self._outcomes),
                "automatic_model_updates": False, "automatic_threshold_updates": False, "action": "NONE"}

    @staticmethod
    def _result(status: str, reason: str, **fields: Any) -> dict[str, Any]:
        return {"schema": "PGI-LEARNING-RESULT/1", "version": PGIPredictiveLearning.VERSION,
                "status": status, "reason": reason, "action": "NONE", **fields}
