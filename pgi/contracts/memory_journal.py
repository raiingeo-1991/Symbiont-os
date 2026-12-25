"""Read-only probe of the MemoryVault -> EventJournal transition.

Contract observed in Symbiont (core/memory_vault.py: remember, import_record,
_flush_journal_outbox):

* a memory record and its outbox receipt are committed in one SQLite transaction;
* the receipt is delivered to EventJournal as a ``memory.created`` event whose
  payload carries the same ``memory_id`` (correlation key);
* after delivery the receipt is marked ``delivered = 1`` (acknowledgement);
* undelivered receipts are retried; reconciliation prevents duplicate events;
* a record the owner asked to forget leaves the vault with a ``memory.forgotten``
  event, so its earlier ``memory.created`` event has no record on purpose.

The probe never writes: it only runs SELECT statements and journal verification.
It never calls MemoryVault.search() (that method updates recall counters).
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from .thresholds import ThresholdSource, Threshold, normalized_excess
from .transition import TransitionContract, TransitionStatus, overall_status

SCHEMA = "PGI-TRANSITION-CHECK/1"
VERSION = "PGI-MEMORY-JOURNAL-PROBE/0.1"


def default_contract(delivery_window: Threshold | None = None) -> TransitionContract:
    return TransitionContract(
        contract_id="memory_vault->event_journal",
        version="MEMORY-JOURNAL-OUTBOX/1",
        source_component="MemoryVault",
        target_component="EventJournal",
        correlation_key="memory_id",
        expected_event_type="memory.created",
        source_ref="core/memory_vault.py: remember, import_record, _flush_journal_outbox",
        delivery_window=delivery_window,
        description="Committed memory record must appear in EventJournal as memory.created.",
    )


def _parse_time(value: Any):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


class MemoryJournalProbe:
    def __init__(self, vault, journal, contract: TransitionContract | None = None):
        if vault is None or journal is None:
            raise ValueError("existing MemoryVault and EventJournal instances are required")
        self.vault = vault
        self.journal = journal
        self.contract = contract or default_contract()
        if self.contract.delivery_window is not None and self.contract.delivery_window.unit != "seconds":
            raise ValueError("delivery_window must be expressed in seconds")

    # ---------- read-only data access ----------

    def _read_vault(self):
        lock = getattr(self.vault, "lock", None)
        db = getattr(self.vault, "db", None)
        if db is None:
            raise ValueError("MemoryVault has no database handle")

        def run():
            memories = [
                (str(r[0]), r[1])
                for r in db.execute("SELECT memory_id, created_at FROM memories").fetchall()
            ]
            outbox = [
                (str(r[0]), r[1], r[2], r[3], r[4])
                for r in db.execute(
                    "SELECT outbox_id, event_type, payload, created_at, delivered FROM journal_outbox"
                ).fetchall()
            ]
            return memories, outbox

        if lock is not None:
            with lock:
                return run()
        return run()

    def _read_journal(self):
        valid, count = self.journal.verify()
        if valid is not True:
            return None
        return self.journal.all_events()

    # ---------- analysis ----------

    def observed_delays(self) -> list[float]:
        """Delivery delays (seconds) of receipts that already have their event.

        Used to measure a baseline; it does not judge anything.
        """
        data = self._collect()
        if data is None:
            return []
        return [d for d in data["delays"].values() if d is not None and d >= 0]

    def delay_series(self) -> list[tuple[str, float]]:
        """(receipt time, delivery delay in seconds), ordered by receipt time.

        One metric with one meaning and unit, suitable for gradient analysis.
        """
        data = self._collect()
        if data is None:
            return []
        points = []
        for record_id, delay in data["delays"].items():
            start = _parse_time(data["receipts"][record_id]["created_at"])
            if delay is None or delay < 0 or start is None:
                continue
            if len(data["events"].get(record_id, [])) != 1:
                continue
            points.append((start, delay))
        points.sort(key=lambda p: p[0])
        return [(t.isoformat(), d) for t, d in points]

    def _collect(self):
        memories, outbox_rows = self._read_vault()
        events = self._read_journal()
        if events is None:
            return None
        expected = self.contract.expected_event_type
        key = self.contract.correlation_key

        receipt_groups = defaultdict(list)
        bad_receipts = []
        for outbox_id, event_type, payload, created_at, delivered in outbox_rows:
            if event_type != expected:
                continue
            try:
                body = json.loads(payload)
                record_id = str(body.get(key) or "")
            except (TypeError, ValueError, AttributeError):
                record_id = ""
            if not record_id:
                bad_receipts.append(outbox_id)
                continue
            receipt_groups[record_id].append({
                "outbox_id": outbox_id,
                "created_at": created_at,
                "delivered": bool(delivered),
            })

        # Ambiguous groups are excluded from normal timing analysis.
        receipts = {
            record_id: group[0]
            for record_id, group in receipt_groups.items()
            if len(group) == 1
        }
        duplicate_receipts = {
            record_id: group
            for record_id, group in receipt_groups.items()
            if len(group) > 1
        }

        journal_events = defaultdict(list)
        forgotten = {
            str(event["payload"].get(key)) for event in events
            if event.get("type") == "memory.forgotten" and isinstance(event.get("payload"), dict)
        }
        for event in events:
            if event.get("type") != expected or not isinstance(event.get("payload"), dict):
                continue
            record_id = event["payload"].get(key)
            if record_id:
                journal_events[str(record_id)].append(event)

        delays = {}
        for record_id, receipt in receipts.items():
            found = journal_events.get(record_id)
            start = _parse_time(receipt["created_at"])
            end = _parse_time(found[0].get("time")) if found else None
            delays[record_id] = (end - start).total_seconds() if start and end else None

        return {
            "memories": dict(memories),
            "receipts": receipts,
            "duplicate_receipts": duplicate_receipts,
            "bad_receipts": bad_receipts,
            "events": journal_events,
            "forgotten": forgotten,
            "delays": delays,
        }

    def check(self, now: datetime | None = None, include_pass: bool = False) -> dict:
        now = now or datetime.now(timezone.utc)
        window = self.contract.delivery_window
        base = {
            "schema": SCHEMA,
            "version": VERSION,
            "contract": self.contract.to_dict(),
            "observed_at": now.isoformat(),
            "action": "NONE",
            "semantics": (
                "Transition contract check (step voltage). Findings are observations, "
                "not permissions; UNKNOWN is not a violation."
            ),
        }
        try:
            data = self._collect()
        except Exception as exc:
            return {**base, "status": TransitionStatus.UNKNOWN.value,
                    "reason": "SOURCE_READ_FAILED", "error_type": type(exc).__name__,
                    "counts": {}, "findings": []}
        if data is None:
            return {**base, "status": TransitionStatus.UNKNOWN.value,
                    "reason": "JOURNAL_INTEGRITY_FAILED", "counts": {}, "findings": []}

        memories, receipts, events = data["memories"], data["receipts"], data["events"]
        duplicate_receipts = data["duplicate_receipts"]
        all_receipts = list(receipts.values())
        for group in duplicate_receipts.values():
            all_receipts.extend(group)
        receipt_times = [
            t for t in (_parse_time(r["created_at"]) for r in all_receipts) if t
        ]
        contract_start = min(receipt_times) if receipt_times else None

        findings = []

        def add(record_id, status, reason, **extra):
            findings.append({"record_id": record_id, "status": status, "reason": reason, **extra})

        for record_id, created_at in sorted(memories.items(), key=lambda x: str(x[1])):
            found = events.get(record_id, [])
            receipt = receipts.get(record_id)
            evidence = {"event_ids": [e.get("event_id") for e in found]}

            duplicates = duplicate_receipts.get(record_id)
            if duplicates:
                evidence["outbox_ids"] = sorted(
                    item["outbox_id"] for item in duplicates
                )
                acknowledged_count = sum(item["delivered"] for item in duplicates)
                add(
                    record_id,
                    TransitionStatus.DEVIATION,
                    "DUPLICATE_RECEIPTS",
                    acknowledged=acknowledged_count == len(duplicates),
                    acknowledged_receipts=acknowledged_count,
                    pending_receipts=len(duplicates) - acknowledged_count,
                    event_present=bool(found),
                    event_count=len(found),
                    evidence=evidence,
                )
                continue

            if receipt is None:
                created = _parse_time(created_at)
                if contract_start is None or created is None:
                    add(record_id, TransitionStatus.UNKNOWN, "NO_RECEIPT_CONTRACT_START_UNKNOWN",
                        event_present=bool(found), evidence=evidence)
                elif created < contract_start:
                    if found:
                        add(record_id, TransitionStatus.NOT_APPLICABLE, "PRE_CONTRACT_RECORD_EVENT_PRESENT",
                            event_present=True, evidence=evidence)
                    else:
                        add(record_id, TransitionStatus.UNKNOWN, "PRE_CONTRACT_RECORD_EVENT_MISSING",
                            event_present=False, evidence=evidence)
                else:
                    add(record_id, TransitionStatus.SUSPECTED,
                        "RECORD_BYPASSED_OUTBOX_EVENT_PRESENT" if found else "RECORD_BYPASSED_OUTBOX_EVENT_MISSING",
                        event_present=bool(found), evidence=evidence)
                continue

            evidence["outbox_id"] = receipt["outbox_id"]
            delivered = receipt["delivered"]
            start = _parse_time(receipt["created_at"])
            if start is None:
                add(record_id, TransitionStatus.UNKNOWN, "INVALID_RECEIPT_TIMESTAMP",
                    acknowledged=delivered, event_present=bool(found), evidence=evidence)
                continue

            if found:
                delay = data["delays"].get(record_id)
                if delay is None:
                    add(record_id, TransitionStatus.UNKNOWN, "INVALID_EVENT_TIMESTAMP",
                        acknowledged=delivered, event_present=True, evidence=evidence)
                    continue
                deviation = {"delivery_delay_excess": None}
                extra = {"acknowledged": delivered, "event_present": True,
                         "delay_seconds": delay, "deviation": deviation, "evidence": evidence}
                if delay < 0:
                    add(record_id, TransitionStatus.SUSPECTED, "EVENT_BEFORE_RECEIPT", **extra)
                    continue
                if len(found) > 1:
                    add(record_id, TransitionStatus.DEVIATION, "DUPLICATE_EVENTS",
                        event_count=len(found), **extra)
                    continue
                if window is not None:
                    deviation["delivery_delay_excess"] = normalized_excess(delay, window)
                if not delivered:
                    add(record_id, TransitionStatus.DELAYED, "EVENT_PRESENT_ACK_PENDING", **extra)
                elif window is None:
                    add(record_id, TransitionStatus.PASS, "DELIVERED_TIMING_NOT_JUDGED_NO_THRESHOLD", **extra)
                elif delay <= window.value:
                    add(record_id, TransitionStatus.PASS, "DELIVERED_WITHIN_WINDOW", **extra)
                else:
                    add(record_id, TransitionStatus.DEVIATION, "DELIVERED_LATE", **extra)
                continue

            # No event in the verified journal.
            if delivered:
                add(record_id, TransitionStatus.VIOLATION, "ACKNOWLEDGED_BUT_EVENT_MISSING",
                    acknowledged=True, event_present=False, evidence=evidence)
                continue
            age = (now - start).total_seconds()
            extra = {"acknowledged": False, "event_present": False,
                     "pending_seconds": age, "evidence": evidence,
                     "deviation": {"delivery_delay_excess": None}}
            if window is None:
                add(record_id, TransitionStatus.UNKNOWN, "PENDING_NO_THRESHOLD", **extra)
            elif age <= window.value:
                add(record_id, TransitionStatus.DELAYED, "PENDING_WITHIN_WINDOW", **extra)
            else:
                extra["deviation"]["delivery_delay_excess"] = normalized_excess(age, window)
                add(record_id, TransitionStatus.DEVIATION, "DELIVERY_OVERDUE", **extra)

        for record_id, found in sorted(events.items()):
            if record_id not in memories and record_id not in data["forgotten"]:
                add(record_id, TransitionStatus.SUSPECTED, "EVENT_WITHOUT_RECORD",
                    event_present=True, evidence={"event_ids": [e.get("event_id") for e in found]})

        for outbox_id in data["bad_receipts"]:
            add(None, TransitionStatus.UNKNOWN, "RECEIPT_WITHOUT_CORRELATION_ID",
                evidence={"outbox_id": outbox_id})

        counts = defaultdict(int)
        for item in findings:
            counts[item["status"].value] += 1
        status = overall_status(item["status"] for item in findings)

        outbox_status = None
        status_fn = getattr(self.vault, "journal_outbox_status", None)
        if callable(status_fn):
            try:
                outbox_status = status_fn()
            except Exception as exc:
                outbox_status = {"status": "UNKNOWN", "error_type": type(exc).__name__}

        shown = [
            {**item, "status": item["status"].value}
            for item in findings
            if include_pass or item["status"] not in (TransitionStatus.PASS, TransitionStatus.NOT_APPLICABLE)
        ]
        delays = [d for d in data["delays"].values() if d is not None and d >= 0]
        return {
            **base,
            "status": status.value,
            "counts": dict(counts),
            "records_checked": len(memories),
            "receipts_checked": (
                len(receipts)
                + sum(len(group) for group in duplicate_receipts.values())
            ),
            "contract_start": contract_start.isoformat() if contract_start else None,
            "delay_summary": {
                "samples": len(delays),
                "max_seconds": max(delays) if delays else None,
                "unit": "seconds",
            },
            "outbox_status": outbox_status,
            "findings": shown,
            "findings_omitted": len(findings) - len(shown),
        }
