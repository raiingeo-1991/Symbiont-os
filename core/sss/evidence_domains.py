"""Which journal events become immune evidence: one list for every reader.

The evidence listener (core/symbiont/immunity.py), the replay cursor
(core/sss/evidence_cursor.py) and the PGI ImmuneChainProbe used to keep their
own copies of this list, and they drifted: the probe never checked income./work.
events, which are real money and real orders. Change the list only here; a
change is a change of the evidence contract, so bump EVIDENCE_DOMAINS_VERSION.

No imports on purpose: PGI contracts read this without pulling in the Core.
"""

EVIDENCE_DOMAINS_VERSION = "EVIDENCE-DOMAINS/1"

EVIDENCE_DOMAINS = ("security.", "economy.", "quest.", "tsk.", "income.", "work.")


def is_evidence_event_type(event_type) -> bool:
    return str(event_type or "").startswith(EVIDENCE_DOMAINS)
