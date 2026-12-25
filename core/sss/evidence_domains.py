"""Which journal events become immune evidence: one list for every reader.

The evidence listener (core/symbiont/immunity.py), the replay cursor
(core/sss/evidence_cursor.py) and the PGI ImmuneChainProbe used to keep their
own copies of this list, and they drifted: the probe never checked income./work.
events, which are real money and real orders. Change the list only here; a
change is a change of the evidence contract, so bump EVIDENCE_DOMAINS_VERSION.

Version 2 (25.12.2026): the immune system remembers its own work too — what it
recognised, what the owner decided, how healing ended. Before that Immune Memory
kept the attacks but not one conclusion about them. Older journals need nothing:
the listener replays the journal at every start and delivers what is missing.

"immune.drill.completed" is left out on purpose: the fault drill writes a fact of
the same name straight into Immune Memory, without a journal event behind it.

No imports on purpose: PGI contracts read this without pulling in the Core.
"""

EVIDENCE_DOMAINS_VERSION = "EVIDENCE-DOMAINS/2"

EVIDENCE_DOMAINS = (
    "security.", "economy.", "quest.", "tsk.", "income.", "work.",
    "immune.pattern.", "immune.reflex.", "immune.antibody.",
    "immune.drill.risk_", "immune.drill.stopped", "immune.drill.started",
    "immunity.heal.",
)

# One story — one incident_id: the same drawing of an attack, one proposal, one healing candidate, one risk.
STORY_KEYS = {
    "immune.pattern.": "signature", "immune.reflex.": "signature", "immune.antibody.proposed": "signature",
    "immune.antibody.decided": "proposal", "immune.drill.risk_": "finding", "immunity.heal.": "candidate",
}


def is_evidence_event_type(event_type) -> bool:
    return str(event_type or "").startswith(EVIDENCE_DOMAINS)


def story_of(event_type, payload):
    """The incident an immune event belongs to, or None (then the event stands alone)."""
    for prefix, key in STORY_KEYS.items():
        if str(event_type).startswith(prefix):
            return payload.get(key) or None
    return None
