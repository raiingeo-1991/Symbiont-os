# Cognitive Hybrid Experiment v0.2: evaluation report

**Status:** isolated experimental implementation; not merged into `main`.
**Source snapshot:** `Symbiont-Alfa-current.tar.gz`, supplied 2026-12-24.
**Changed runtime files:** `symbiont_core.py`, `core/cognition.py`.
**No new runtime module or service was introduced.**

## 1. What the hybrid does

The existing `CognitiveEngine` remains the coordinator. On an explicit deep-thinking request (`подумай`, `обдумай`, `думай` at the start of the request), it:

1. Refreshes SCE from a read-only snapshot of the canonical `MemoryVault`.
2. Uses the request first and `ContextBus` goals/open loops/project as fallback focus hints.
3. Chooses up to three SCE strategies from the actual graph evidence around the selected focus.
4. Presents returned insights as hypotheses, never as facts or evidence.
5. Passes the compact `ContextBus` snapshot and clearly labelled hypotheses to the LLM synthesizer when one is available.
6. Uses the same guarded LLM consumer as `CognitiveEngine`, including `external_ai` permission and canary checks.

Ordinary dialogue does not launch SCE thinking. If the graph has only one unsupported co-mention and no usable reasoning structure, the hybrid abstains rather than spending strategy budget on empty runs.

## 2. Changes made during evaluation

The first prototype spent steps on `assumptions` even when no repeated single-root evidence existed, and fell back to `analogy` for a one-edge graph. It also returned the generic local fallback `Запомнил.` for a deep-thinking request with no usable graph evidence.

The evaluated v0.2 implementation changes this:

- `assumptions` runs only when a repeated link has exactly one support root;
- `patterns` runs only for repeated, non-established links;
- `contradictions` runs when the selected focus touches a conflict;
- causal outgoing and incoming evidence can both be explored; a middle node may run `thought_experiment` and `backward` rather than silently ignoring incoming causes;
- `associative` is used as a fallback only when at least two links exist around the focus;
- no strategy is launched for a lone unsupported co-mention;
- the response distinguishes a real limited analysis from insufficient evidence, instead of saying `Запомнил.`;
- the journal records both attempted and productive strategies.

## 3. Controlled effectiveness check

Five manually labelled synthetic cases were run through the real `Symbiont.converse()` path, with no external LLM:

| Case | Expected behaviour | Observed behaviour | SCE steps | Approx. call time |
|---|---|---|---:|---:|
| Repeated co-mention, one root | Flag source dependence and repeated pattern | Both hypotheses surfaced | 2 | 131 ms |
| Explicit support/counter conflict | Surface conflict, not choose a side | Conflict hypotheses surfaced | 1 | 70 ms |
| Causal chain, focus on source | Explore transitive causal consequence | Causal hypothesis surfaced | 1 | 76 ms |
| Causal chain, focus on middle node | Explore downstream and upstream directions | `thought_experiment` + `backward` surfaced | 2 | 94 ms |
| Unrelated facts, no graph edge | Abstain; do not invent a relation | No SCE step and no hypothesis | 0 | 37 ms |

These are small, deterministic, synthetic checks, not a statistically representative accuracy benchmark. Timings are from the model execution environment, not an Android/Termux device benchmark.

## 4. Regression and safety checks

- Hybrid + ContextBus + Memory V2 retrieval + LocalReasoning + SCE + Reflection/Consolidation targeted suite: **175 passed, 3 subtests passed**.
- Canary and security hardening suites: **122 passed**.
- `py_compile` for changed runtime/test files: passed.
- Remote SCE provider uses `mind.llm` (the same guarded consumer as the main cognitive path); permission denial, permission revocation and outgoing canary checks passed.
- Ordinary turns do not invoke SCE thinking.
- Hypotheses remain in the SCE experimental store and are explicitly labelled unverified; they are not promoted to canonical `MemoryVault` facts.

The full repository suite was not run. The SCE stress/fuzz script did not finish within the available execution window and is not counted as passed.

## 5. Existing strategy benchmark: important limitation

The repository's hidden-edge strategy benchmark (`experiments/research/sce_strategies_benchmark_v01.py`) produced:

| Strategy | Precision | Recall | F1 |
|---|---:|---:|---:|
| associative | 24.2% | 60.0% | 0.35 |
| causal | 47.8% | 13.8% | 0.21 |
| analogy | 0.0% | 0.0% | 0.00 |
| backward | 17.7% | 13.8% | 0.15 |
| causal + associative | 19.5% | 20.0% | 0.20 |

This is not a direct benchmark of the orchestration patch, but it demonstrates that SCE strategy outputs are noisy candidate hypotheses. Therefore the hybrid must remain hypothesis-only and must not automatically promote its outputs to supported knowledge.

The separate knowledge-evaluation benchmark shows a conservative evaluator: on honest-source cases it reached 99.0% precision but abstained on 75.3%; it abstained on all rumor, LLM-only and spam-attack cases. This evaluator is not automatically applied as a final verifier to every hybrid insight in this prototype.

## 6. Data limitation

The supplied archive did not include the canonical SQLite MemoryVault database. The bundled SCE journal had 12 events, one concept and no links. Consequently, the evaluation could not replay the owner's full accumulated memory or real ongoing work. The controlled cases above use synthetic memories.

A meaningful next evaluation requires an owner-approved, anonymized MemoryVault snapshot or a curated set of real tasks with expected outcomes. Until then, claims are limited to functional integration and controlled-case behaviour.

## 7. Conclusion

**Partial success.** The hybrid improves the existing system's ability to run a bounded, context-directed SCE exploration on explicit request, and it can surface useful source-dependence, contradiction and causal hypotheses while abstaining on a simple negative control. The v0.2 routing avoids several empty strategy runs and handles incoming/outgoing causal evidence more completely.

It does **not** prove higher general reasoning accuracy, autonomous truth discovery, parallel multi-agent thinking, or AGI. Strategy benchmark precision remains low. Keep the feature opt-in and hypothesis-only. Do not make it the default dialogue path until it has been evaluated on real, representative owner data and a larger labelled test set.
