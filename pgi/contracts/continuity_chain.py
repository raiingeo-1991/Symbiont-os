"""Read-only probe of EventJournal -> SCA-1 Continuity Shadow.

Contract observed in Symbiont (core/continuity/shadow.py: on_core_event,
_process_core_event; symbiont_core.py: add_listener(..., replay_existing=True)):

* every Core journal event is mirrored once, in journal order, into the signed
  SCA-1 ledger with payload.core_event_id and payload.core_event_hash equal to
  the journal event's event_id and hash;
* the Shadow runs only when enabled (SYMBIONT_SCA1_SHADOW); events written while
  it is off are replayed at the next start with the Shadow on, so a tail that is
  not mirrored yet is a lag, not a loss.

Evidence strength: when the live Shadow is given, its ledger signatures are
verified and contradictions are VIOLATION. When only the ledger file can be
read, signatures are not verified and contradictions are at most SUSPECTED.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .transition import TransitionContract, TransitionStatus, overall_status

SCHEMA = "PGI-TRANSITION-CHECK/1"
VERSION = "PGI-CONTINUITY-CHAIN-PROBE/0.1"

JOURNAL_TO_SHADOW = TransitionContract(
    contract_id="event_journal->sca1_shadow",
    version="SCA1-SHADOW-MIRROR/1",
    source_component="EventJournal",
    target_component="SCA1ContinuityLedger",
    correlation_key="core_event_id",
    expected_event_type="mirror",
    source_ref="core/continuity/shadow.py: _process_core_event; symbiont_core.py: replay_existing=True",
    description="Every journal event is mirrored once, in order, with the same id and hash.",
)


class ContinuityChainProbe:
    def __init__(self, journal, shadow=None, ledger_path=None):
        if journal is None:
            raise ValueError("existing EventJournal instance is required")
        self.journal = journal
        self.shadow = shadow
        self.ledger_path = Path(ledger_path) if ledger_path else None

    def _mirrors(self):
        """(list of payload dicts in ledger order, verified flag, reason) or (None, None, reason)."""
        if self.shadow is not None:
            ledger = getattr(self.shadow, "ledger", None)
            if ledger is None:
                return None, None, "SHADOW_LEDGER_UNAVAILABLE"
            if ledger.verify() is not True:
                return None, None, "SHADOW_LEDGER_INTEGRITY_FAILED"
            return [dict(e.payload or {}) for e in ledger.events()], True, None
        if self.ledger_path is None or not self.ledger_path.exists():
            return None, None, "SHADOW_NEVER_ENABLED"
        payloads = []
        with self.ledger_path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    return None, None, "SHADOW_LEDGER_FILE_MALFORMED"
                payloads.append(dict(item.get("payload") or {}))
        return payloads, False, None

    def check(self, now: datetime | None = None, include_pass: bool = False) -> dict:
        now = now or datetime.now(timezone.utc)
        base = {
            "schema": SCHEMA,
            "version": VERSION,
            "contract": JOURNAL_TO_SHADOW.to_dict(),
            "observed_at": now.isoformat(),
            "action": "NONE",
            "semantics": "Transition contract check; findings are observations, not permissions.",
        }
        try:
            valid, _ = self.journal.verify()
            if valid is not True:
                return {**base, "status": "UNKNOWN", "reason": "JOURNAL_INTEGRITY_FAILED",
                        "counts": {}, "findings": []}
            events = self.journal.all_events()
            mirrors, verified, reason = self._mirrors()
        except Exception as exc:
            return {**base, "status": "UNKNOWN", "reason": "SOURCE_READ_FAILED",
                    "error_type": type(exc).__name__, "counts": {}, "findings": []}
        if mirrors is None:
            status = "NOT_APPLICABLE" if reason == "SHADOW_NEVER_ENABLED" else "UNKNOWN"
            return {**base, "status": status, "reason": reason, "counts": {}, "findings": []}

        # A contradiction is proven only when the Shadow ledger itself is verified.
        proven = TransitionStatus.VIOLATION if verified else TransitionStatus.SUSPECTED
        findings = []

        def add(record_id, status, reason, **extra):
            findings.append({"record_id": record_id, "status": status, "reason": reason, **extra})

        core_mirrors = [m for m in mirrors if m.get("core_event_id")]
        journal_by_id = {str(e.get("event_id")): (i, e) for i, e in enumerate(events)}
        mirror_ids = [str(m["core_event_id"]) for m in core_mirrors]
        repeats = Counter(mirror_ids)

        for position, mirror in enumerate(core_mirrors):
            core_id = str(mirror["core_event_id"])
            if repeats[core_id] > 1 and mirror_ids.index(core_id) != position:
                add(core_id, TransitionStatus.DEVIATION, "MIRRORED_MORE_THAN_ONCE")
                continue
            hit = journal_by_id.get(core_id)
            if hit is None:
                add(core_id, proven, "MIRROR_WITHOUT_JOURNAL_EVENT")
                continue
            index, event = hit
            if index != position:
                add(core_id, proven, "MIRROR_ORDER_DIFFERS_FROM_JOURNAL",
                    journal_position=index, mirror_position=position)
                continue
            if str(mirror.get("core_event_hash")) != str(event.get("hash")):
                add(core_id, proven, "MIRROR_HASH_DIFFERS_FROM_EVENT")
                continue
            if mirror.get("core_event_type") not in (None, event.get("type")):
                add(core_id, proven, "MIRROR_TYPE_DIFFERS_FROM_EVENT")
                continue
            add(core_id, TransitionStatus.PASS, "MIRRORED_IN_ORDER_WITH_MATCHING_HASH")

        mirrored = set(mirror_ids)
        lag = [e for e in events[len(core_mirrors):] if str(e.get("event_id")) not in mirrored]
        gap = [e for e in events[:len(core_mirrors)] if str(e.get("event_id")) not in mirrored]
        for event in gap:
            add(str(event.get("event_id")), proven, "JOURNAL_EVENT_SKIPPED_INSIDE_MIRROR")

        shadow_active = self.shadow is not None
        health = None
        if shadow_active:
            try:
                health = self.shadow.status().get("health")
            except Exception:
                health = "unknown"
        lag_summary = {
            "events": len(lag),
            "first_time": lag[0].get("time") if lag else None,
            "last_time": lag[-1].get("time") if lag else None,
            "types": dict(Counter(e.get("type") for e in lag)),
        }
        if lag:
            if not shadow_active:
                add(None, TransitionStatus.DELAYED, "SHADOW_OFF_TAIL_REPLAYED_AT_NEXT_ENABLE",
                    lag=lag_summary)
            elif health == "degraded":
                add(None, TransitionStatus.DEVIATION, "SHADOW_DEGRADED_TAIL_NOT_MIRRORED",
                    lag=lag_summary)
            else:
                add(None, TransitionStatus.DEVIATION, "ACTIVE_SHADOW_BEHIND_JOURNAL",
                    lag=lag_summary)

        counts = defaultdict(int)
        for item in findings:
            counts[item["status"].value] += 1
        status = overall_status(i["status"] for i in findings) if findings else TransitionStatus.NOT_APPLICABLE
        shown = [
            {**item, "status": item["status"].value}
            for item in findings
            if include_pass or item["status"] not in (TransitionStatus.PASS, TransitionStatus.NOT_APPLICABLE)
        ]
        return {
            **base,
            "status": status.value,
            "counts": {JOURNAL_TO_SHADOW.contract_id: dict(counts)},
            "shadow_active": shadow_active,
            "shadow_health": health,
            "signatures_verified": bool(verified),
            "journal_events": len(events),
            "mirrored_events": len(core_mirrors),
            "lag": lag_summary,
            "findings": shown,
            "findings_omitted": len(findings) - len(shown),
        }
