"""Read-only probe of the immune evidence chain: EventJournal -> ImmuneMemory -> SIS.

Contracts observed in Symbiont:

* journal -> immune_memory (symbiont_core.Symbiont._record_immune_evidence):
  every journal event of the evidence domains (core/sss/evidence_domains.py:
  security./economy./quest./tsk./income./work. and, since version 2, the immune
  system's own conclusions) is recorded synchronously as
  ``fact`` evidence with the same source_event_id and source_event_hash.
  A failed recording is retried by the replay cursor
  (core/sss/evidence_cursor.py) and at the next start, but a missing record is
  still reported as a deviation: the probe does not guess about retries.
* immune_memory -> sis (core/sss/sis_integrity.py: anchor_evidence, cross_check):
  every evidence record is anchored in the keyed SIS Anchor Ledger with a
  manifest equal to SISIntegrity._manifest(evidence).

Nothing is written. Missing or unverifiable data gives UNKNOWN, never VIOLATION.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from core.sss.evidence_domains import EVIDENCE_DOMAINS

from .transition import TransitionContract, TransitionStatus, overall_status

SCHEMA = "PGI-TRANSITION-CHECK/1"
VERSION = "PGI-IMMUNE-CHAIN-PROBE/0.2"
# Shared with the evidence listener; the probe used to miss income./work.
DOMAINS = EVIDENCE_DOMAINS

JOURNAL_TO_IMMUNE = TransitionContract(
    contract_id="event_journal->immune_memory",
    version="IMMUNE-EVIDENCE-SYNC/1",
    source_component="EventJournal",
    target_component="ImmuneMemory",
    correlation_key="source_event_id",
    expected_event_type="fact",
    source_ref="symbiont_core.py: Symbiont._record_immune_evidence",
    description="Domain journal events become fact evidence with the same event id and hash.",
)

IMMUNE_TO_SIS = TransitionContract(
    contract_id="immune_memory->sis_anchor_ledger",
    version="SIS-ANCHOR-MANIFEST/1",
    source_component="ImmuneMemory",
    target_component="SISAnchorLedger",
    correlation_key="evidence_id",
    expected_event_type="anchor",
    source_ref="core/sss/sis_integrity.py: anchor_evidence, _manifest, cross_check",
    description="Every evidence record has a keyed anchor whose manifest matches it.",
)


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


class ImmuneChainProbe:
    def __init__(self, journal, immune_memory, sis_integrity=None):
        if journal is None or immune_memory is None:
            raise ValueError("existing EventJournal and ImmuneMemory instances are required")
        self.journal = journal
        self.immune_memory = immune_memory
        self.sis = sis_integrity

    def _anchors(self):
        """{evidence_id: manifest or None}, or None if SIS is absent/unverifiable."""
        if self.sis is None:
            return None, "SIS_NOT_ENABLED"
        ledger = getattr(self.sis, "ledger", None)
        if ledger is None:
            return None, "SIS_LEDGER_UNAVAILABLE"
        valid, _ = ledger.verify()
        if valid is not True:
            return None, "SIS_LEDGER_INTEGRITY_FAILED"
        anchors = {}
        for event_id, summary in ledger.entries():
            try:
                anchors[str(event_id)] = json.loads(summary)
            except (TypeError, ValueError):
                anchors[str(event_id)] = None
        return anchors, None

    def check(self, now: datetime | None = None, include_pass: bool = False) -> dict:
        now = now or datetime.now(timezone.utc)
        base = {
            "schema": SCHEMA,
            "version": VERSION,
            "contracts": [JOURNAL_TO_IMMUNE.to_dict(), IMMUNE_TO_SIS.to_dict()],
            "observed_at": now.isoformat(),
            "action": "NONE",
            "semantics": "Transition contract checks; findings are observations, not permissions.",
        }
        try:
            journal_valid, _ = self.journal.verify()
            if journal_valid is not True:
                return {**base, "status": "UNKNOWN", "reason": "JOURNAL_INTEGRITY_FAILED",
                        "counts": {}, "findings": []}
            events = self.journal.all_events()
            immune_valid, _ = self.immune_memory.verify()
            if immune_valid is not True:
                return {**base, "status": "UNKNOWN", "reason": "IMMUNE_MEMORY_INTEGRITY_FAILED",
                        "counts": {}, "findings": []}
            evidence = list(self.immune_memory.list_evidence())
            anchors, sis_reason = self._anchors()
        except Exception as exc:
            return {**base, "status": "UNKNOWN", "reason": "SOURCE_READ_FAILED",
                    "error_type": type(exc).__name__, "counts": {}, "findings": []}

        findings = []

        def add(transition, record_id, status, reason, **extra):
            findings.append({"transition": transition, "record_id": record_id,
                             "status": status, "reason": reason, **extra})

        # ---------- journal -> immune memory ----------
        t1 = JOURNAL_TO_IMMUNE.contract_id
        domain_events = [e for e in events if str(e.get("type", "")).startswith(DOMAINS)]
        journal_ids = {str(e.get("event_id")) for e in events}
        facts = defaultdict(list)
        for item in evidence:
            if item.get("evidence_kind") == "fact":
                facts[str(item.get("source_event_id"))].append(item)
        fact_times = [t for t in (_time(i.get("observed_at")) for i in evidence) if t]
        contract_start = min(fact_times) if fact_times else None

        delays = []
        for event in domain_events:
            event_id = str(event.get("event_id"))
            found = facts.get(event_id, [])
            event_time = _time(event.get("time"))
            ref = {"event_id": event_id, "event_type": event.get("type")}
            if not found:
                if contract_start is None or event_time is None:
                    add(t1, event_id, TransitionStatus.UNKNOWN, "NO_EVIDENCE_CONTRACT_START_UNKNOWN", evidence=ref)
                elif event_time < contract_start:
                    add(t1, event_id, TransitionStatus.UNKNOWN, "PRE_CONTRACT_EVENT_NOT_RECORDED", evidence=ref)
                else:
                    add(t1, event_id, TransitionStatus.DEVIATION, "EVENT_NOT_RECORDED_NO_RETRY", evidence=ref)
                continue
            item = found[0]
            ref["evidence_id"] = item.get("evidence_id")
            if str(item.get("source_event_hash")) != str(event.get("hash")):
                add(t1, event_id, TransitionStatus.VIOLATION, "EVIDENCE_HASH_DIFFERS_FROM_EVENT", evidence=ref)
                continue
            if item.get("source_event_type") != event.get("type"):
                add(t1, event_id, TransitionStatus.VIOLATION, "EVIDENCE_TYPE_DIFFERS_FROM_EVENT", evidence=ref)
                continue
            recorded = _time(item.get("observed_at"))
            delay = (recorded - event_time).total_seconds() if recorded and event_time else None
            if delay is not None and delay >= 0:
                delays.append(delay)
            add(t1, event_id, TransitionStatus.PASS, "RECORDED_WITH_MATCHING_HASH",
                delay_seconds=delay, evidence=ref)

        # A fact may be written before its journal event and then named in that
        # event's payload (the Law's approval does this). The hash-chained journal
        # vouching for the evidence id, with the same event type, is a link — not an orphan.
        referenced = {(str((e.get("payload") or {}).get("evidence_id")), str(e.get("type")))
                      for e in domain_events if isinstance(e.get("payload"), dict)
                      and (e.get("payload") or {}).get("evidence_id")}
        for source_id, items in facts.items():
            item = items[0]
            if str(item.get("source_event_type", "")).startswith(DOMAINS) and source_id not in journal_ids:
                if (str(item.get("evidence_id")), str(item.get("source_event_type"))) in referenced:
                    add(t1, source_id, TransitionStatus.PASS, "EVIDENCE_REFERENCED_BY_JOURNAL_EVENT",
                        evidence={"evidence_id": item.get("evidence_id")})
                    continue
                add(t1, source_id, TransitionStatus.SUSPECTED, "EVIDENCE_WITHOUT_JOURNAL_EVENT",
                    evidence={"evidence_id": item.get("evidence_id")})

        # ---------- immune memory -> SIS ----------
        t2 = IMMUNE_TO_SIS.contract_id
        if anchors is None:
            add(t2, None, TransitionStatus.UNKNOWN, sis_reason)
        else:
            manifest_of = getattr(self.sis, "_manifest", None)
            by_id = {str(item.get("evidence_id")): item for item in evidence}
            for evidence_id, item in by_id.items():
                if evidence_id not in anchors:
                    add(t2, evidence_id, TransitionStatus.DEVIATION, "EVIDENCE_NOT_ANCHORED")
                    continue
                if not callable(manifest_of):
                    add(t2, evidence_id, TransitionStatus.UNKNOWN, "MANIFEST_RULE_UNAVAILABLE")
                    continue
                try:
                    expected = manifest_of(item)
                except Exception:
                    add(t2, evidence_id, TransitionStatus.UNKNOWN, "MANIFEST_NOT_COMPUTABLE")
                    continue
                if anchors[evidence_id] == expected:
                    add(t2, evidence_id, TransitionStatus.PASS, "ANCHOR_MATCHES_EVIDENCE")
                else:
                    add(t2, evidence_id, TransitionStatus.VIOLATION, "ANCHOR_DIFFERS_FROM_EVIDENCE")
            for evidence_id in sorted(set(anchors) - set(by_id)):
                add(t2, evidence_id, TransitionStatus.VIOLATION, "ANCHOR_WITHOUT_EVIDENCE")

        counts = defaultdict(lambda: defaultdict(int))
        for item in findings:
            counts[item["transition"]][item["status"].value] += 1
        status = overall_status(item["status"] for item in findings) if findings else TransitionStatus.NOT_APPLICABLE
        shown = [
            {**item, "status": item["status"].value}
            for item in findings
            if include_pass or item["status"] not in (TransitionStatus.PASS, TransitionStatus.NOT_APPLICABLE)
        ]
        return {
            **base,
            "status": status.value,
            "counts": {k: dict(v) for k, v in counts.items()},
            "journal_events_checked": len(domain_events),
            "evidence_checked": len(evidence),
            "anchors_checked": len(anchors) if anchors is not None else None,
            "contract_start": contract_start.isoformat() if contract_start else None,
            "recording_delay": {"samples": len(delays),
                                "max_seconds": max(delays) if delays else None,
                                "unit": "seconds"},
            "findings": shown,
            "findings_omitted": len(findings) - len(shown),
        }
