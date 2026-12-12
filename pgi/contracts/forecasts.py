"""Persistent forecast ledger: prediction versus outcome (PGI specification, section 11).

* A forecast is stored BEFORE its outcome is known, so it cannot be fitted afterwards.
* The file is append-only and hash-chained; nothing is ever rewritten.
* If a signer (TSK) is available, every entry hash is signed. Without a signer the
  entry is honestly marked unsigned; a hash chain alone is local control only.
* Outcomes are decided from facts only. When facts cannot decide, the forecast
  stays pending or is marked UNVERIFIED — never guessed.
* Hypotheses written here are not facts and must never be copied into
  ImmuneMemory/SIS as established facts.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX
    fcntl = None

SCHEMA = "PGI-FORECAST-LEDGER/1"
GENESIS = "0" * 64
OUTCOMES = ("CONFIRMED", "NOT_CONFIRMED", "UNVERIFIED")
NOT_FORECAST_REASONS = {"PRE_CONTRACT_RECORD_EVENT_MISSING"}


class ForecastLedgerError(Exception):
    pass


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


class ForecastLedger:
    def __init__(self, path, signer=None):
        """signer: object with sign(str) -> str, verify(str, sig) -> bool, node_id() -> str (e.g. TSK)."""
        self.path = Path(path)
        self.signer = signer
        self._lock = threading.RLock()
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")

    # ---------- storage ----------

    def _locked(self):
        ledger = self

        class _Lock:
            def __enter__(self):
                ledger._lock.acquire()
                self.stream = None
                if fcntl is not None:
                    ledger.path.parent.mkdir(parents=True, exist_ok=True)
                    self.stream = open(ledger.lock_path, "a+")
                    fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX)
                return self

            def __exit__(self, *exc):
                try:
                    if self.stream is not None:
                        fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
                        self.stream.close()
                finally:
                    ledger._lock.release()
        return _Lock()

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        entries = []
        with self.path.open("r", encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except ValueError as exc:
                    raise ForecastLedgerError(f"malformed line {number}") from exc
                if not isinstance(entry, dict):
                    raise ForecastLedgerError(f"invalid entry at line {number}")
                entries.append(entry)
        return entries

    @staticmethod
    def _body(entry: dict) -> dict:
        return {k: entry.get(k) for k in ("schema", "sequence", "kind", "payload", "previous_hash")}

    def _check(self, entries: list[dict]) -> dict:
        previous = GENESIS
        signed = unsigned = failures = 0
        for index, entry in enumerate(entries, 1):
            if entry.get("sequence") != index or entry.get("previous_hash") != previous:
                return {"valid": False, "error": f"chain break at entry {index}"}
            if _digest(self._body(entry)) != entry.get("entry_hash"):
                return {"valid": False, "error": f"hash mismatch at entry {index}"}
            signature = entry.get("signature")
            if signature:
                signed += 1
                if self.signer is not None:
                    try:
                        ok = bool(self.signer.verify(entry["entry_hash"], signature))
                    except Exception:
                        ok = False
                    if not ok:
                        failures += 1
            else:
                unsigned += 1
            previous = entry["entry_hash"]
        result = {"valid": failures == 0, "entries": len(entries), "signed": signed,
                  "unsigned": unsigned, "signature_failures": failures,
                  "signatures_checked": self.signer is not None}
        if failures:
            result["error"] = "signature verification failed"
        return result

    def verify(self) -> dict:
        with self._locked():
            try:
                return self._check(self._read())
            except (OSError, ForecastLedgerError) as exc:
                return {"valid": False, "error": f"{type(exc).__name__}: {exc}"}

    def _append_many(self, items: list[tuple[str, dict]]) -> list[dict]:
        """Append entries under lock; refuses to write onto a damaged ledger."""
        if not items:
            return []
        with self._locked():
            entries = self._read()
            state = self._check(entries)
            if not state.get("valid"):
                raise ForecastLedgerError("ledger integrity failed; writing refused: "
                                          + str(state.get("error")))
            previous = entries[-1]["entry_hash"] if entries else GENESIS
            sequence = len(entries)
            written = []
            lines = []
            for kind, payload in items:
                sequence += 1
                entry = {"schema": SCHEMA, "sequence": sequence, "kind": kind,
                         "payload": payload, "previous_hash": previous}
                entry["entry_hash"] = _digest(entry)
                entry["signature"] = None
                entry["signed_by"] = None
                if self.signer is not None:
                    entry["signature"] = self.signer.sign(entry["entry_hash"])
                    entry["signed_by"] = self.signer.node_id()
                previous = entry["entry_hash"]
                written.append(entry)
                lines.append(_canonical(entry) + "\n")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write("".join(lines))
                stream.flush()
                os.fsync(stream.fileno())
            return written

    # ---------- state ----------

    def _state(self, entries):
        forecasts = {}
        evaluations = {}
        for entry in entries:
            payload = entry.get("payload") or {}
            if entry.get("kind") == "FORECAST":
                forecasts[payload["forecast_id"]] = payload
            elif entry.get("kind") == "EVALUATION":
                evaluations[payload["forecast_id"]] = payload
        return forecasts, evaluations

    def forecasts(self) -> tuple[dict, dict]:
        with self._locked():
            entries = self._read()
        return self._state(entries)

    # ---------- forecasts ----------

    def record_forecasts(self, report: dict, scenario_results: list[dict]) -> list[dict]:
        """Store scenario hypotheses for records not already under an open forecast."""
        if report.get("reason") in ("JOURNAL_INTEGRITY_FAILED", "SOURCE_READ_FAILED"):
            return []
        findings = {f.get("record_id"): f for f in report.get("findings") or []}
        window = (report.get("contract") or {}).get("delivery_window")
        forecasts, _ = self.forecasts()
        # One forecast set per (record, observed situation): repeating the command
        # does not duplicate it; a new situation for the same record gets a new set.
        seen = {(f["record_id"], f["reason"]) for f in forecasts.values()}
        items = []
        for result in scenario_results:
            record_id, reason = result.get("record_id"), result.get("reason")
            if reason in NOT_FORECAST_REASONS or (record_id, reason) in seen:
                continue
            finding = findings.get(record_id) or {}
            for scenario in result.get("scenarios") or []:
                items.append(("FORECAST", {
                    "forecast_id": "fc-" + uuid.uuid4().hex,
                    "record_id": record_id,
                    "reason": reason,
                    "scenario": scenario["scenario"],
                    "claim": scenario["description"],
                    "assessment": scenario["assessment"],
                    "probability": scenario.get("probability", "NOT_ESTIMATED"),
                    "issued_at": report.get("observed_at"),
                    "horizon_seconds": scenario.get("horizon_seconds"),
                    "window_seconds": window.get("value") if window else None,
                    "window_source": window.get("source") if window else None,
                    "evidence_for": scenario.get("evidence_for", []),
                    "evidence_against": scenario.get("evidence_against", []),
                    "observed": {
                        "acknowledged": finding.get("acknowledged"),
                        "pending_seconds": finding.get("pending_seconds"),
                        "outbox_id": (finding.get("evidence") or {}).get("outbox_id"),
                    },
                    "contract_version": (report.get("contract") or {}).get("version"),
                }))
        return [e["payload"] for e in self._append_many(items)]

    # ---------- outcomes from facts ----------

    @staticmethod
    def _decide(forecast: dict, finding: dict | None, now) -> tuple[str, str] | None:
        if finding is None:
            return None
        scenario = forecast["scenario"]
        if finding.get("event_present") is True:
            if scenario == "A":
                return "CONFIRMED", "Событие появилось в журнале после ожидания."
            if scenario == "B":
                return "NOT_CONFIRMED", "Событие не потеряно: оно есть в журнале."
            return "UNVERIFIED", "Появление события не позволяет проверить этот сценарий по фактам."
        if finding.get("event_present") is False and scenario == "A":
            issued = _time(forecast.get("issued_at"))
            horizon = forecast.get("horizon_seconds")
            if issued is not None and horizon is not None and now is not None \
                    and now > issued + timedelta(seconds=float(horizon)):
                return "NOT_CONFIRMED", "Окно доставки истекло, а события в журнале нет."
        return None

    def evaluate(self, full_report: dict) -> list[dict]:
        """Evaluate open forecasts against a check made with include_pass=True."""
        if full_report.get("reason") in ("JOURNAL_INTEGRITY_FAILED", "SOURCE_READ_FAILED"):
            return []
        now = _time(full_report.get("observed_at"))
        findings = {f.get("record_id"): f for f in full_report.get("findings") or []}
        forecasts, evaluations = self.forecasts()
        items = []
        for forecast_id, forecast in forecasts.items():
            if forecast_id in evaluations:
                continue
            issued = _time(forecast.get("issued_at"))
            if issued is not None and now is not None and now < issued:
                continue  # clock went backwards: do not decide
            finding = findings.get(forecast["record_id"])
            decision = self._decide(forecast, finding, now)
            if decision is None:
                continue
            outcome, rationale = decision
            items.append(("EVALUATION", {
                "forecast_id": forecast_id,
                "outcome": outcome,
                "evaluated_at": full_report.get("observed_at"),
                "rationale": rationale,
                "evidence": {
                    "status": finding.get("status") if finding else None,
                    "reason": finding.get("reason") if finding else None,
                    "event_ids": (finding.get("evidence") or {}).get("event_ids") if finding else None,
                },
            }))
        return [e["payload"] for e in self._append_many(items)]

    # ---------- learning summary ----------

    def summary(self) -> dict:
        integrity = self.verify()
        if not integrity.get("valid"):
            return {"status": "UNKNOWN", "integrity": integrity}
        forecasts, evaluations = self.forecasts()
        table = defaultdict(lambda: {"CONFIRMED": 0, "NOT_CONFIRMED": 0, "UNVERIFIED": 0, "PENDING": 0})
        for forecast_id, forecast in forecasts.items():
            outcome = evaluations.get(forecast_id, {}).get("outcome", "PENDING")
            table[(forecast["scenario"], forecast["assessment"])][outcome] += 1
        calibration = []
        for (scenario, assessment), counts in sorted(table.items()):
            decided = counts["CONFIRMED"] + counts["NOT_CONFIRMED"]
            calibration.append({
                "scenario": scenario,
                "assessment": assessment,
                **counts,
                "confirmed_share": (counts["CONFIRMED"] / decided) if decided else None,
            })
        return {
            "status": "AVAILABLE",
            "integrity": integrity,
            "forecasts": len(forecasts),
            "evaluated": len(evaluations),
            "pending": len(forecasts) - len(evaluations),
            "calibration": calibration,
            "semantics": ("confirmed_share is an observed frequency over decided forecasts, "
                          "not a probability model; small samples are not reliable."),
        }
