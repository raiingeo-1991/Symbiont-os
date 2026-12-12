"""Scenarios A-D for a record whose journal event is missing (specification, section 8).

(A) the event is delayed in the allowed asynchronous process;
(B) the event is lost;
(C) consistency between state and journal is broken;
(D) the observer or the data source is unavailable.

Each scenario keeps evidence for and against. Probabilities are not estimated
yet ("NOT_ESTIMATED"): they need forecast outcomes (section 11). The most
supported scenario is never turned into a fact, and nothing is executed.
"""
from __future__ import annotations

SCHEMA = "PGI-TRANSITION-SCENARIOS/1"

MISSING_EVENT_REASONS = {
    "PENDING_WITHIN_WINDOW",
    "PENDING_NO_THRESHOLD",
    "DELIVERY_OVERDUE",
    "ACKNOWLEDGED_BUT_EVENT_MISSING",
    "RECORD_BYPASSED_OUTBOX_EVENT_MISSING",
    "PRE_CONTRACT_RECORD_EVENT_MISSING",
}

DESCRIPTIONS = {
    "A": "Событие задерживается в допустимом асинхронном процессе",
    "B": "Событие потеряно",
    "C": "Нарушена согласованность состояния и журнала",
    "D": "Наблюдатель или источник данных недоступен",
}

ADVICE = {
    "A": "Продолжить наблюдение и перепроверить после окончания окна доставки.",
    "B": "Предложить владельцу проверку записи и резервных копий журнала.",
    "C": "Подготовить предложение о сверке (reconcile) — только с разрешения владельца.",
    "D": "Проверить доступность хранилища и журнала; продолжить наблюдение.",
}

SEVERITY = {"A": "low", "B": "high", "C": "high", "D": "medium"}


def _assess(for_, against):
    if for_ and against:
        return "CONFLICTED"
    if for_:
        return "SUPPORTED"
    if against:
        return "WEAKENED"
    return "OPEN"


def evaluate(finding: dict, report: dict) -> dict | None:
    """Scenarios for one finding of MemoryJournalProbe.check(); None if not applicable."""
    if finding.get("reason") not in MISSING_EVENT_REASONS:
        return None

    reason = finding["reason"]
    has_receipt = "outbox_id" in (finding.get("evidence") or {})
    acknowledged = finding.get("acknowledged") if has_receipt else None
    pre_contract = reason == "PRE_CONTRACT_RECORD_EVENT_MISSING"
    window = (report.get("contract") or {}).get("delivery_window")
    pending = finding.get("pending_seconds")
    within = None
    remaining = None
    if has_receipt and not acknowledged and window and pending is not None:
        within = pending <= window["value"]
        remaining = max(0.0, window["value"] - pending)
    outbox = report.get("outbox_status") or {}
    last_error = outbox.get("last_error")
    journal_verified = report.get("reason") != "JOURNAL_INTEGRITY_FAILED"

    ev = {k: {"for": [], "against": []} for k in "ABCD"}

    # A — delayed asynchronous delivery
    if has_receipt and acknowledged is False and within is True:
        ev["A"]["for"].append("Квитанция не доставлена, окно доставки ещё не истекло.")
    if within is False:
        ev["A"]["against"].append("Окно доставки истекло.")
    if acknowledged is True:
        ev["A"]["against"].append("Квитанция уже помечена доставленной — асинхронного ожидания нет.")
    if not has_receipt:
        ev["A"]["against"].append("У записи нет квитанции — асинхронного пути доставки нет.")

    # B — event lost
    if acknowledged is True and journal_verified:
        ev["B"]["for"].append("Доставка подтверждена, но в проверенном журнале события нет.")
    if within is True:
        ev["B"]["against"].append("Окно доставки не истекло — рано считать событие потерянным.")

    # C — state and journal disagree
    if acknowledged is True:
        ev["C"]["for"].append("Отметка о доставке противоречит содержимому журнала.")
    if not has_receipt and not pre_contract:
        ev["C"]["for"].append("Запись появилась после начала контракта, но без квитанции.")
    if has_receipt and acknowledged is False and within is not False:
        ev["C"]["against"].append("Запись и квитанция созданы одной транзакцией; доставка в обычном ожидании.")

    # D — source or observer unavailable
    if last_error:
        ev["D"]["for"].append(f"Последняя ошибка доставки: {last_error}")
    if has_receipt and journal_verified and not last_error:
        ev["D"]["against"].append("Журнал проверен, ошибок доставки сейчас нет.")

    if pre_contract:
        note = ("Запись сделана до появления квитанций: что тогда произошло, "
                "имеющимися данными установить нельзя.")
    else:
        note = None

    scenarios = []
    for key in "ABCD":
        item = {
            "scenario": key,
            "description": DESCRIPTIONS[key],
            "assessment": _assess(ev[key]["for"], ev[key]["against"]),
            "probability": "NOT_ESTIMATED",
            "severity": SEVERITY[key],
            "evidence_for": ev[key]["for"],
            "evidence_against": ev[key]["against"],
            "advice": ADVICE[key],
        }
        if key == "A":
            item["horizon_seconds"] = remaining
        scenarios.append(item)

    return {
        "schema": SCHEMA,
        "record_id": finding.get("record_id"),
        "reason": reason,
        "note": note,
        "scenarios": scenarios,
        "action": "NONE",
        "semantics": "Hypotheses with evidence; not facts, not permissions.",
    }


def evaluate_report(report: dict) -> list[dict]:
    out = []
    for finding in report.get("findings") or []:
        result = evaluate(finding, report)
        if result is not None:
            out.append(result)
    return out
