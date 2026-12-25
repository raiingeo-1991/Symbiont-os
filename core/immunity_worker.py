"""Autonomous active-immunity loop.

Owner's design: the immune system works on its own, not only on command.
It stays within the PGI/SLCA boundaries: discovery and diagnostics are
read-only, candidate patches are never evaluated or applied here, and the
owner is told when something new appears. Detection never grants the right
to fix.
"""

from __future__ import annotations

import threading
import time

from core.utils import now_iso


# Проверка, которая не выполнилась, ничего не доказала: о ней владелец узнаёт так же, как о находке.
CHECKS = {
    "pgi_error": "контракты PGI", "integration_error": "стыки компонентов",
    "evidence_delivery_error": "доставка доказательств", "law_error": "Закон", "sar_error": "SAR",
}


class ImmunityWorker:
    """Runs the read-only immunity scan periodically and raises owner alerts."""

    def __init__(self, run_scan, journal, interval_seconds=6 * 3600.0,
                 first_delay_seconds=120.0):
        self.run_scan = run_scan
        self.journal = journal
        self.interval_seconds = max(0.01, float(interval_seconds))
        self.first_delay_seconds = max(0.0, float(first_delay_seconds))
        self._lock = threading.RLock()
        self._cycle = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = None
        self._last_run = None
        self._last_error = None
        self._last_summary = None
        self._last_duration = None
        self._previous_candidates = None
        self._previous_integration = None
        self._previous_delivery = None
        self._previous_pgi = None
        self._previous_failed = None
        self._runs = 0
        self._alerts = []
        # A journal write that fails is counted and shown, never silently dropped:
        # a scan that ran is not the same as a scan whose result reached the journal.
        self._journal_failures = 0
        self._last_journal_error = None

    # ------------------------------------------------------------------

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="SymbiontImmunityWorker",
                daemon=True,
            )
            self._thread.start()
        self._journal("immunity.worker.started", {
            "interval_seconds": self.interval_seconds,
            "first_delay_seconds": self.first_delay_seconds,
        })
        return True

    def _journal(self, event_type, payload):
        """Append to the journal. A failure is recorded in status(), not hidden."""
        try:
            self.journal.append(event_type, payload)
            return True
        except Exception as exc:
            with self._lock:
                self._journal_failures += 1
                self._last_journal_error = {
                    "at": now_iso(),
                    "event_type": event_type,
                    "error": f"{type(exc).__name__}: {exc}"[:300],
                }
            return False

    def _run(self):
        if self._stop_event.wait(self.first_delay_seconds):
            return
        while True:
            self.run_once()
            if self._stop_event.wait(self.interval_seconds):
                return

    def busy(self):
        return self._cycle.locked()

    def run_once(self):
        """One cycle at a time: the owner may ask for one while the background thread is busy with its own."""
        with self._cycle:
            return self._run_cycle()

    def _run_cycle(self):
        """One autonomous cycle; never raises into the background thread."""
        started = time.monotonic()
        try:
            summary = self.run_scan()
            sar_error = (summary.get("sar") or {}).get("error")
            if sar_error:
                summary["sar_error"] = sar_error
        except Exception as exc:
            with self._lock:
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._last_run = now_iso()
                self._last_duration = round(time.monotonic() - started, 3)
            self._alert("scan_failed", {"error_type": type(exc).__name__})
            return None
        # Law, article 16: every scan has a verifiable result, time and duration.
        duration = round(time.monotonic() - started, 3)

        reasons = []
        if summary.get("errors"):
            reasons.append("errors")
        if summary.get("integrity_fail", 0) > 0:
            reasons.append("integrity_fail")
        if summary.get("law_alarm"):
            reasons.append("law")
        candidates = int(summary.get("candidate_count", 0))
        with self._lock:
            previous = self._previous_candidates
            self._previous_candidates = candidates
            self._last_summary = dict(summary)
            self._last_error = None
            self._last_run = now_iso()
            self._last_duration = duration
            self._runs += 1
        if previous is not None and candidates > previous:
            reasons.append("new_candidates")
        # Integration hardening: a joint that broke since the last cycle is news for the owner.
        current = set(summary.get("integration_findings") or [])
        with self._lock:
            seen = self._previous_integration
            self._previous_integration = current
        new_integration = sorted(current - (seen or set()))
        if new_integration:
            reasons.append("integration")
        # A broken contract between components, and a check that could not run: news once, while it lasts.
        found = set(summary.get("pgi_findings") or [])
        failed = {f"{what}: {summary[key]}" for key, what in CHECKS.items() if summary.get(key)}
        with self._lock:
            new_pgi = sorted(found - (self._previous_pgi or set()))
            new_failed = sorted(failed - (self._previous_failed or set()))
            self._previous_pgi, self._previous_failed = found, failed
        if new_pgi:
            reasons.append("pgi")
        if new_failed:
            reasons.append("check_failed")
        # The sandbox drill: protection that got worse, or a drill that could not run.
        drill = summary.get("sandbox") or {}
        drill_news = bool(drill.get("worse")) or bool(drill.get("error"))
        if drill_news:
            reasons.append("sandbox")
        # Evidence delivery stopped (an event the cursor cannot deliver, or a cursor
        # that does not match the journal): news for the owner once, when it starts.
        delivery = summary.get("evidence_delivery")
        with self._lock:
            previous_delivery = self._previous_delivery
            self._previous_delivery = delivery
        delivery_news = delivery in ("BLOCKED", "CURSOR_INVALID") and delivery != previous_delivery
        if delivery_news:
            reasons.append("evidence_delivery")
        # SAR (shadow) saw the system get worse: news for the owner, never an action.
        sar = summary.get("sar") or {}
        sar_news = bool(sar.get("worse"))
        if sar_news:
            reasons.append("sar")

        self._journal("immunity.cycle.completed", {
            "candidate_count": candidates,
            "integrity_fail": summary.get("integrity_fail", 0),
            "error_count": len(summary.get("errors") or []),
            "duration_seconds": duration,
            "law_deviations": summary.get("law_deviations"),
            "evidence_delivery": delivery,
        })
        if reasons:
            self._alert(",".join(reasons), {
                "candidate_count": candidates,
                "previous_candidate_count": previous,
                "integrity_fail": summary.get("integrity_fail", 0),
                "errors": list(summary.get("errors") or [])[:5],
                "integration": new_integration[:10],
                "pgi": new_pgi[:100],
                "check_failed": new_failed,
                "sandbox": ({"worse": drill.get("worse", [])[:10], "error": drill.get("error"),
                             "passed": drill.get("passed"), "total": drill.get("total")}
                            if drill_news else None),
                "evidence_delivery": delivery if delivery_news else None,
                "sar": ({"operational_state": sar.get("operational_state"),
                         "decision_gate": sar.get("decision_gate")} if sar_news else None),
            })
        return summary

    def _alert(self, reason, details):
        alert = {"at": now_iso(), "reason": reason, **details}
        with self._lock:
            self._alerts.append(alert)
            del self._alerts[:-20]
        # The owner still sees the alert in the shell; the flag says whether it
        # also reached the journal (and through it the evidence chain).
        alert["journal_recorded"] = self._journal("security.immunity.alert", dict(alert))

    def pop_alerts(self):
        """Alerts not yet shown to the owner."""
        with self._lock:
            alerts, self._alerts = self._alerts, []
        return alerts

    def stop(self, timeout=10.0):
        with self._lock:
            thread = self._thread
            if thread is None:
                return True
            self._stop_event.set()
        if thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        stopped = not thread.is_alive()
        if stopped:
            with self._lock:
                if self._thread is thread:
                    self._thread = None
            self._journal("immunity.worker.stopped", {})
        return stopped

    def status(self):
        with self._lock:
            return {
                "running": self._thread is not None and self._thread.is_alive(),
                "interval_seconds": self.interval_seconds,
                "runs": self._runs,
                "last_run": self._last_run,
                "last_error": self._last_error,
                "last_duration_seconds": self._last_duration,
                "last_summary": self._last_summary,
                "unread_alerts": len(self._alerts),
                "journal_failures": self._journal_failures,
                "last_journal_error": self._last_journal_error,
            }
