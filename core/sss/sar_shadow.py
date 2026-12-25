"""SAR in shadow mode: evaluate the Core's existing checks, record, block nothing.

Evidence comes only from checks the Core already runs (no new checks, no
network, no writes besides the journal record of a change):

* ``sss_status()``         — EventJournal, Immune Memory, SIS ledger and its
                             cross-check with memory, evidence delivery,
                             listener errors (the security part of status());
* ``law_check()``          — the approved Law and its articles;
* ``continuity_shadow``    — SCA-1, when enabled;
* ``immunity_worker``      — the last scan;
* ``adaptive_immunity``    — recognised attacks the owner has not decided on yet.

The shadow state lives in the EventJournal: the latest ``sar.shadow.decision``
event is the state, so a restart never forgets ISOLATED and nothing returns to
NORMAL on its own. Authority is NONE: no mandate, autopilot or permission reads
this yet (WP-SAR: shadow first, then narrowing only).
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Optional

from core.adaptive_immunity import what_happened
from core.sss.sar import (
    AUTONOMOUS, DEGRADED, DELAYED, DEVIATION, GATE_HOLD, GATE_OPEN, ISOLATED, LATCH_CLEAR,
    LATCH_SAFE_STOP, LIMITED, NORMAL, NOT_APPLICABLE, ONLINE, PASS, RECOVERY, SAFE_STOP,
    STATES, SUSPECTED, UNKNOWN, VIOLATION, Evidence, ResilienceSnapshot, SARPolicy, evaluate,
    plan_request,
)

EVENT_TYPE = "sar.shadow.decision"
_RANK = {NORMAL: 0, DEGRADED: 1, RECOVERY: 2, ISOLATED: 3, SAFE_STOP: 4}


def _ev(source, status, now, *, critical=False, verified=False, detail=""):
    return Evidence(source=source, status=status, observed_at=now, critical=critical,
                    verified=verified, detail=str(detail or "")[:300])


def _err(exc) -> str:
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------- existing checks -> evidence

def evidence_from_sss(sss: dict, now) -> list:
    """Map the Core's sss_status() to SAR evidence; nothing is re-checked here."""
    items = []
    journal = sss.get("journal") or {}
    if journal.get("valid") is True:
        items.append(_ev("event_journal", PASS, now, critical=True, verified=True,
                         detail=f"{journal.get('events')} событий, цепочка цела"))
    elif journal.get("valid") is False:
        items.append(_ev("event_journal", VIOLATION, now, critical=True, verified=True,
                         detail="цепочка журнала нарушена"))
    else:
        items.append(_ev("event_journal", UNKNOWN, now, critical=True))

    memory = sss.get("immune_memory") or {}
    if not memory.get("enabled"):
        items.append(_ev("immune_memory", UNKNOWN, now, critical=True,
                         detail=memory.get("error") or "иммунная память выключена"))
    elif memory.get("verified") is True:
        items.append(_ev("immune_memory", PASS, now, critical=True, verified=True,
                         detail=f"{memory.get('evidence_count')} доказательств, цепочка цела"))
    elif memory.get("verified") is False:
        items.append(_ev("immune_memory", VIOLATION, now, critical=True, verified=True,
                         detail="цепочка иммунной памяти нарушена"))
    else:
        items.append(_ev("immune_memory", UNKNOWN, now, critical=True, detail=memory.get("error")))

    sis = sss.get("sis_integrity") or {}
    cross = sss.get("anchor_cross_check")
    if not sis.get("enabled"):
        items.append(_ev("sis_ledger", UNKNOWN, now, critical=True,
                         detail=sis.get("error") or "SIS выключен"))
    elif sis.get("valid") is not True:
        failed_to_read = str(sis.get("error") or "").startswith("status failed")
        items.append(_ev("sis_ledger", UNKNOWN if failed_to_read else VIOLATION, now,
                         critical=True, verified=not failed_to_read,
                         detail=sis.get("error") or "реестр якорей SIS не прошёл проверку"))
    elif not isinstance(cross, dict) or cross.get("error"):
        items.append(_ev("sis_ledger", UNKNOWN, now, critical=True,
                         detail=(cross or {}).get("error") or "сверки с памятью нет"))
    elif cross.get("valid") is True:
        items.append(_ev("sis_ledger", PASS, now, critical=True, verified=True,
                         detail=f"{sis.get('anchored_records')} якорей, сверка с памятью чистая"))
    elif cross.get("mismatched") or cross.get("anchors_without_evidence"):
        items.append(_ev("sis_ledger", VIOLATION, now, critical=True, verified=True,
                         detail="якоря SIS расходятся с иммунной памятью"))
    else:  # only evidence still waiting for an anchor: a delay, not a contradiction
        items.append(_ev("sis_ledger", DELAYED, now, critical=True, verified=True,
                         detail=f"{len(cross.get('unanchored_evidence') or [])} доказательств ждут якоря"))

    delivery = (sss.get("evidence_delivery") or {}).get("delivery_state")
    status = {"HEALTHY": PASS, "BACKLOG": DELAYED, "BLOCKED": DEVIATION,
              "CURSOR_INVALID": DEVIATION}.get(delivery, UNKNOWN)
    items.append(_ev("evidence_delivery", status, now, verified=status != UNKNOWN,
                     detail=f"доставка доказательств: {delivery}"))

    errors = [e for e in (memory.get("error"), sis.get("error")) if e]
    if errors and delivery == "HEALTHY":
        # The live listener failed earlier, but the delivery cursor has since
        # delivered every event: the failure is history, not the present state.
        items.append(_ev("evidence_listener", PASS, now, verified=True,
                         detail="прошлый сбой записи уже догнан курсором: " + "; ".join(map(str, errors))))
    else:
        items.append(_ev("evidence_listener", DEVIATION if errors else PASS, now, verified=True,
                         detail="; ".join(str(e) for e in errors)))
    return items


def evidence_from_law(report: dict, now) -> Evidence:
    state = report.get("law_state")
    if state in ("CHANGED", "BROKEN"):
        return _ev("law", VIOLATION, now, critical=True, verified=True, detail=f"Закон: {state}")
    if state == "NOT_APPROVED":
        return _ev("law", UNKNOWN, now, critical=True, detail="Закон не утверждён владельцем")
    if state != "MATCH":
        return _ev("law", UNKNOWN, now, critical=True, detail=f"Закон: {state}")
    if report.get("alarm"):
        return _ev("law", DEVIATION, now, critical=True, verified=True,
                   detail="отклонение от статей Закона")
    return _ev("law", PASS, now, critical=True, verified=True, detail="Закон утверждён и цел")


def evidence_from_continuity(core, now) -> Evidence:
    shadow = getattr(core, "continuity_shadow", None)
    if shadow is None:
        error = getattr(core, "continuity_shadow_error", None)
        if error:
            return _ev("continuity", DEVIATION, now, verified=True, detail=error)
        return _ev("continuity", NOT_APPLICABLE, now, detail="SCA-1 выключен")
    status = shadow.status()
    if status.get("ledger_valid") is False:
        return _ev("continuity", VIOLATION, now, verified=True,
                   detail="журнал непрерывности SCA-1 не прошёл проверку")
    if status.get("health") != "healthy":
        return _ev("continuity", DEVIATION, now, verified=True,
                   detail=status.get("last_error") or status.get("witness_error") or "degraded")
    return _ev("continuity", PASS, now, verified=True)


def evidence_from_worker(core, now) -> Evidence:
    worker = getattr(core, "immunity_worker", None)
    if worker is None:
        return _ev("immunity_worker", NOT_APPLICABLE, now, detail="не создан")
    status = worker.status()
    if status.get("last_error"):
        return _ev("immunity_worker", DEVIATION, now, verified=True, detail=status["last_error"])
    if status.get("journal_failures"):
        return _ev("immunity_worker", DEVIATION, now, verified=True,
                   detail=f"не записано в журнал: {status['journal_failures']}")
    if not status.get("running") and not status.get("runs"):
        return _ev("immunity_worker", NOT_APPLICABLE, now, detail="не запускался")
    return _ev("immunity_worker", PASS, now, verified=True)


def evidence_from_attacks(core, now) -> Evidence:
    """Атака, о которой владелец ещё не решил, — подозрение: доверять состоянию как прежде нельзя."""
    learner = getattr(core, "adaptive_immunity", None)
    if learner is None:
        error = getattr(core, "adaptive_immunity_error", None)
        return _ev("attacks", DEVIATION if error else NOT_APPLICABLE, now, verified=bool(error), detail=error)
    waiting = learner.proposals()
    if not waiting:
        return _ev("attacks", PASS, now, verified=True)
    return _ev("attacks", SUSPECTED, now,
               detail="ждут решения владельца: " + "; ".join(sorted({what_happened(p) for p in waiting.values()})))


def availability(core) -> dict[str, Any]:
    """What the system can reach, from configuration only: asking the provider
    whether it is reachable would be a network call."""
    provider = getattr(core, "llm_provider", None)
    if provider is not None:
        from urllib.parse import urlparse
        host = urlparse(str(getattr(provider, "url", "") or "")).hostname or ""
        return {"mode": ONLINE, "llm": getattr(provider, "name", "?"),
                "local_llm": host in ("localhost", "127.0.0.1", "::1"),
                "note": "внешний ИИ настроен (доступность сети не проверялась)"}
    error = getattr(core, "_llm_error", None)
    if error:
        return {"mode": LIMITED, "llm": None, "note": str(error)[:200]}
    return {"mode": AUTONOMOUS, "llm": None,
            "note": "внешний ИИ не подключён: работают локальные функции"}


def collect_snapshot(core, state: dict, policy: SARPolicy, now: Optional[datetime] = None):
    now = now or datetime.now(timezone.utc)
    evidence = []
    try:
        sss = core.sss_status()
        evidence += evidence_from_sss(sss, now)
    except Exception as exc:
        sss = {}
        for source in ("event_journal", "immune_memory", "sis_ledger"):
            evidence.append(_ev(source, UNKNOWN, now, critical=True, detail=_err(exc)))
    for source, collect in (("law", lambda: evidence_from_law(core.law_check(record=False), now)),
                            ("continuity", lambda: evidence_from_continuity(core, now)),
                            ("immunity_worker", lambda: evidence_from_worker(core, now)),
                            ("attacks", lambda: evidence_from_attacks(core, now))):
        try:
            evidence.append(collect())
        except Exception as exc:
            evidence.append(_ev(source, UNKNOWN, now, critical=source == "law", detail=_err(exc)))
    sis = (sss.get("sis_integrity") or {}) if sss else {}
    if sis.get("witness_enabled"):
        witness = ("VALID" if sis.get("witness_valid") else "INVALID", "LOCAL_ONLY")
    else:
        witness = ("UNAVAILABLE", "NONE")
    snapshot = ResilienceSnapshot(
        operational_state=state["operational_state"], decision_gate=state["decision_gate"],
        safety_latch=state["safety_latch"], evidence=tuple(evidence), now=now,
        policy_version=policy.version, witness_state=witness[0], witness_class=witness[1],
    )
    return snapshot, availability(core)


# ---------------------------------------------------------------- shadow

class SARShadow:
    """Evaluates the Core's state, records each change in the journal, blocks nothing."""

    def __init__(self, core, policy: Optional[SARPolicy] = None, events: Optional[list] = None):
        self.core = core
        self.policy = policy or SARPolicy()
        self._lock = threading.Lock()
        self.state = {"operational_state": NORMAL, "decision_gate": GATE_OPEN,
                      "safety_latch": LATCH_CLEAR}
        self._recorded_key = None
        self._last: dict[str, Any] = {"mode": "shadow", "authority": "NONE", "evaluated_at": None,
                                      **self.state}
        self._restore(events)

    def _restore(self, events=None):
        """The latest recorded decision in the journal is the shadow state."""
        try:
            events = self.core.journal.all_events() if events is None else events
        except Exception as exc:
            self._last["restore_error"] = _err(exc)
            return
        for event in reversed(events):
            if event.get("type") != EVENT_TYPE:
                continue
            payload = event.get("payload") or {}
            state = payload.get("to_state")
            gate = payload.get("decision_gate")
            latch = payload.get("safety_latch")
            if state in STATES and gate in (GATE_OPEN, GATE_HOLD) and latch in (LATCH_CLEAR, LATCH_SAFE_STOP):
                self.state = {"operational_state": state, "decision_gate": gate, "safety_latch": latch}
                self._recorded_key = self._key(payload)
                self._last.update(self.state)
                self._last["restored_from"] = event.get("event_id")
            else:
                # An unreadable record holds the gate until the next evaluation.
                self.state["decision_gate"] = GATE_HOLD
                self._last["restore_error"] = "последняя запись SAR в журнале не читается"
            return

    @staticmethod
    def _key(payload: dict):
        return (payload.get("to_state"), payload.get("decision_gate"), payload.get("safety_latch"),
                tuple(payload.get("reason_codes") or ()), payload.get("availability"))

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._last)

    def evaluate(self) -> dict[str, Any]:
        """One shadow evaluation. Never raises; never blocks or permits anything."""
        with self._lock:
            before = dict(self.state)
            try:
                snapshot, reach = collect_snapshot(self.core, self.state, self.policy)
                request = plan_request(snapshot, self.policy)
                decision = evaluate(snapshot, request, self.policy)
            except Exception as exc:
                self._last.update({"error": _err(exc),
                                   "evaluated_at": datetime.now(timezone.utc).isoformat()})
                return dict(self._last)
            self.state = {"operational_state": decision.to_state,
                          "decision_gate": decision.decision_gate,
                          "safety_latch": decision.safety_latch}
            payload = {**decision.as_dict(), "availability": reach["mode"],
                       "requested": request.target_state, "mode": "shadow",
                       "evidence": {e.source: e.status for e in snapshot.evidence}}
            worse = (_RANK.get(self.state["operational_state"], 0)
                     > _RANK.get(before["operational_state"], 0)
                     or (self.state["decision_gate"] == GATE_HOLD
                         and before["decision_gate"] != GATE_HOLD))
            changed = self._key(payload) != self._recorded_key
            journal_error = None
            if changed:
                try:
                    self.core.journal.append(EVENT_TYPE, payload)
                    self._recorded_key = self._key(payload)
                except Exception as exc:  # shown, and retried at the next evaluation
                    journal_error = _err(exc)
            self._last = {
                "mode": "shadow", "authority": "NONE",
                **self.state,
                "verdict": decision.verdict,
                "requested": request.target_state,
                "reason_codes": list(decision.reason_codes),
                "availability": reach,
                "evidence": [{"source": e.source, "status": e.status, "critical": e.critical,
                              "detail": e.detail} for e in snapshot.evidence],
                "evaluated_at": snapshot.now.isoformat(),
                "changed": changed, "worse": worse,
                "journal_error": journal_error, "error": None,
            }
            return dict(self._last)


def owner_summary(status: dict) -> list[str]:
    """Lines for the shell: what SAR sees, in the owner's words."""
    state = status.get("operational_state")
    gate = status.get("decision_gate")
    meaning = {
        NORMAL: "всё в порядке",
        DEGRADED: "есть некритичные проблемы: работать можно, но осторожнее",
        ISOLATED: "доказано нарушение целостности: нужен разбор владельца",
        RECOVERY: "идёт восстановление",
        SAFE_STOP: "безопасная остановка: снимает только владелец",
    }.get(state, "")
    lines = [f"[SAR, режим тени] Состояние: {state} — {meaning}",
             f"  Шлюз решений: {gate}" + (" (ждёт надёжных доказательств)" if gate == GATE_HOLD else ""),
             "  Режим тени: SAR только наблюдает, ничего не блокирует и не разрешает."]
    reach = status.get("availability") or {}
    if reach:
        lines.append(f"  Доступность: {reach.get('mode')} — {reach.get('note', '')}")
    for item in status.get("evidence") or []:
        if item.get("status") not in (PASS, NOT_APPLICABLE):
            mark = "!" if item.get("critical") else "-"
            lines.append(f"  {mark} {item['source']}: {item['status']} {item.get('detail') or ''}".rstrip())
    codes = [c for c in status.get("reason_codes") or [] if c not in ("EVIDENCE_ACCEPTABLE",)]
    if codes:
        lines.append("  Причины: " + ", ".join(codes[:8]))
    if status.get("error"):
        lines.append(f"  Ошибка оценки: {status['error']}")
    if status.get("journal_error"):
        lines.append(f"  Запись в журнал не удалась: {status['journal_error']}")
    return lines


__all__ = ["SARShadow", "collect_snapshot", "evidence_from_sss", "evidence_from_law",
           "availability", "owner_summary", "EVENT_TYPE"]
