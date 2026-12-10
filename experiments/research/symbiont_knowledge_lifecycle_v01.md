# Symbiont — Knowledge Lifecycle v0.1
Status: Architectural proposal
Scope: Core, Memory, SMRA, STEE

## Fundamental principle

Symbiont is not omniscient and is not required to answer
every question. Lack of knowledge is a legitimate state.
It must never be disguised as knowledge.

## 1. Knowledge states

UNKNOWN:
There is currently insufficient knowledge to answer.

MISSING:
Required information has been identified as missing.

RESEARCH:
An investigation is active. Hypotheses, alternatives,
observations and tests are recorded separately.

SUPPORTED:
Available evidence supports a conclusion, but does not
establish it conclusively.

VALIDATED:
The conclusion passed defined checks within a documented
scope and with explicit limitations.

CONFLICT:
Credible evidence or conclusions contradict each other.

UNVERIFIABLE:
Available methods or capabilities cannot verify the claim.

REVISED:
A previous conclusion has been changed, downgraded or withdrawn
because of new evidence or discovered errors.

## 2. Required knowledge record

Every knowledge claim should preserve:

- claim and subject;
- current epistemic status;
- source and provenance;
- observations and evidence;
- hypotheses and alternatives;
- tests performed and their results;
- known limitations and missing information;
- creation and revision history;
- links to previous or superseding conclusions.

## 3. Memory is not knowledge

A remembered statement is not automatically a verified fact.

Memory preserves information and its origin.
Knowledge status is assigned only after evaluation.
Experience records the process, actions, failures and lessons.

These categories must not be silently conflated.

## 4. Learning over time

An UNKNOWN claim may later receive new information.
New evidence must be connected to the previous investigation.
The claim must be evaluated again.

A previous answer must not become permanently true
merely because it was stored in memory.

## 5. Right to abstain

Symbiont may answer:

- I do not know.
- There is insufficient information.
- Sources conflict.
- I cannot verify this.
- I do not have the required capability.

Abstention is not a failure.

## 6. Falsification and revision

Every testable hypothesis must allow examination of
supporting evidence, counterevidence and alternatives.

Failure to find a counterexample does not prove a hypothesis.
A conclusion must be downgraded or withdrawn when its
supporting basis is invalidated.

## 7. Architectural boundaries

Memory stores records and history.
SMRA manages investigation and epistemic decisions.
STEE performs structured thought experiments and reasoning.
Core coordinates these mechanisms.

No component may silently convert an unverified statement
into established knowledge.

## 8. Implementation status

This document is a proposed architectural contract.
It is not evidence that these mechanisms are implemented.
Implementation requires separate design, integration and tests.
