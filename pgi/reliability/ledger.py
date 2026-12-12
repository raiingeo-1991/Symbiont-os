"""Append-only, deterministic ledger for evaluating PGI forecasts."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
from typing import Any, Iterable

VALID_OUTCOMES = {"CONFIRMED", "NOT_CONFIRMED", "UNVERIFIED", "CONTRADICTORY"}


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

@dataclass(frozen=True)
class Forecast:
    forecast_id: str
    scenario_id: str
    claim: str
    issued_at: str
    horizon: str
    evidence_refs: tuple[str, ...] = ()
    source_version: str = "UNKNOWN"

@dataclass(frozen=True)
class Evaluation:
    forecast_id: str
    outcome: str
    evaluated_at: str
    evidence_refs: tuple[str, ...] = ()
    rationale: str = ""

@dataclass(frozen=True)
class LedgerEntry:
    sequence: int
    kind: str
    payload: dict[str, Any]
    previous_hash: str
    entry_hash: str

class ReliabilityLedger:
    """In-memory prototype. Persistence and live Symbiont wiring are intentionally out of scope."""
    def __init__(self) -> None:
        self._entries: list[LedgerEntry] = []
        self._forecasts: dict[str, Forecast] = {}

    def _append(self, kind: str, payload: dict[str, Any]) -> LedgerEntry:
        previous = self._entries[-1].entry_hash if self._entries else "GENESIS"
        body = {"sequence": len(self._entries) + 1, "kind": kind,
                "payload": payload, "previous_hash": previous}
        digest = sha256(canonical(body).encode("utf-8")).hexdigest()
        entry = LedgerEntry(body["sequence"], kind, payload, previous, digest)
        self._entries.append(entry)
        return entry

    def register(self, forecast: Forecast) -> LedgerEntry:
        if not forecast.forecast_id or not forecast.scenario_id or not forecast.claim:
            raise ValueError("forecast_id, scenario_id and claim are required")
        if forecast.forecast_id in self._forecasts:
            raise ValueError("duplicate forecast_id")
        self._forecasts[forecast.forecast_id] = forecast
        return self._append("FORECAST", asdict(forecast))

    def evaluate(self, evaluation: Evaluation) -> LedgerEntry:
        if evaluation.outcome not in VALID_OUTCOMES:
            raise ValueError("unsupported outcome")
        if evaluation.forecast_id not in self._forecasts:
            raise KeyError("unknown forecast_id")
        if any(e.kind == "EVALUATION" and e.payload["forecast_id"] == evaluation.forecast_id
               for e in self._entries):
            raise ValueError("forecast already evaluated; append-only ledger forbids overwrite")
        return self._append("EVALUATION", asdict(evaluation))

    def verify(self) -> bool:
        previous = "GENESIS"
        for index, entry in enumerate(self._entries, 1):
            body = {"sequence": index, "kind": entry.kind,
                    "payload": entry.payload, "previous_hash": previous}
            if entry.sequence != index or entry.previous_hash != previous:
                return False
            if sha256(canonical(body).encode("utf-8")).hexdigest() != entry.entry_hash:
                return False
            previous = entry.entry_hash
        return True

    def summary(self) -> dict[str, int]:
        counts = {outcome: 0 for outcome in sorted(VALID_OUTCOMES)}
        counts["PENDING"] = 0
        evaluated = {e.payload["forecast_id"]: e.payload["outcome"]
                     for e in self._entries if e.kind == "EVALUATION"}
        for forecast_id in self._forecasts:
            outcome = evaluated.get(forecast_id)
            counts[outcome if outcome else "PENDING"] += 1
        return counts

    def entries(self) -> tuple[LedgerEntry, ...]:
        return tuple(self._entries)
