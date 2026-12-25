# Symbiont Cognitive Hybrid: adaptive routing experiment v0.2

## Executive result

A research-only evidence-gap router was compared with the current v0.2 routing policy on 40 labelled synthetic graph cases (10 graph families × 4 variants). The candidate router recovered three classes of eligible work that the current policy misses: causal investigation alongside a conflict, backward investigation alongside a conflict, and associative investigation over a two-edge path.

This supports a narrow follow-up implementation candidate. It does **not** establish that the generated hypotheses are true or that the change improves real-world reasoning accuracy.

## Method

- Used the repository's actual `KnowledgeStore`, `GraphView`, `Strategies`, `Context`, and built-in SCE strategy implementations.
- Compared two research functions: a reconstruction of current v0.2 routing and an evidence-gap candidate.
- 40 cases: conflict + separate causal chain; conflict only; single-root repetition; independent sources; forward causal chain; incoming causal chain; one-step causal edge; isolated focus with unrelated causal noise; two-hop sparse association; conflict + incoming causal chain.
- Half of each family received extra irrelevant non-causal noise.
- Executed the selected built-in strategies to observe whether the route produced insights.
- Checked that a strategy explicitly disabled by owner configuration is filtered before execution.
- No production source, configuration, owner settings, canonical memory, `main`, Termux files, or IH patches were changed.

## Results

| Metric: strategy-selection eligibility | Current v0.2 | Evidence-gap candidate |
|---|---:|---:|
| True positives | 36 | 48 |
| False positives | 0 | 0 |
| False negatives | 12 | 0 |
| Precision | 100% | 100% |
| Recall | 75% | 100% |
| F1 | 0.857 | 1.000 |

These metrics compare selected strategy names with the deliberately planted evidence gaps in this synthetic dataset. The labels and graph shapes are authored for this experiment and overlap with the routing rules. Therefore the perfect candidate score is a controlled regression signal, not independent validation or a measure of hypothesis truth.

### Where the candidate differs

| Scenario | Current | Candidate | Why it matters |
|---|---|---|---|
| Conflict + separate causal chain | Contradictions | Contradictions + causal | Conflict no longer suppresses an independent causal line of inquiry. |
| Conflict + incoming causal chain | Contradictions | Contradictions + backward | A conflict no longer suppresses reverse causal analysis. |
| Two-hop association with independently supported edges | Abstain | Associative | The current fallback checks for two direct links at the focus, while the associative strategy itself needs a two-edge path through a neighbour. |
| Single-root repetition | Assumptions + patterns | Same | No change. |
| Independent support | Abstain | Same | No automatic over-promotion. |
| Isolated focus / unrelated causal noise | Abstain | Same | No unrelated causal work was scheduled. |

## Safety and authority checks

- Candidate routing only proposes strategy names; it does not change SCE knowledge status.
- Owner-disabled strategy check passed: when `strategy.causal.active=False` is set by the owner, causal is removed from the executable list while contradictions remains available.
- Existing SCE strategies remain read-only hypothesis/question generators in this experiment.
- This experiment does not test the entire live dialogue path, Android resource costs, or real owner MemoryVault data.

## Regression validation

Command:

```bash
python -m pytest tests/test_cognitive_hybrid.py tests/test_context_bus_restart.py tests/test_context_bus_decision_restart.py tests/test_memory_v2_cognition_integration.py tests/test_local_reasoning_core.py tests/test_local_reasoning_decimals.py tests/test_local_reasoning_v5.py tests/test_sce_dialogue.py tests/test_sce_knowledge.py tests/test_sce_observer.py tests/test_sce_focus_rotation.py tests/test_sce_full.py tests/test_sce_cycle_self.py tests/test_sce_emergence.py tests/test_reflection_engine.py tests/test_knowledge_consolidation.py -q
```

Result: **175 passed, 3 subtests passed**.

## Recommendation

Proceed only to a small isolated implementation prototype, not a merge or default enablement. The candidate should:

1. Evaluate each evidence gap independently instead of using a global conflict `else` gate.
2. Schedule `associative` only when there is a usable two-edge non-causal path through a neighbour, with independent support on both edges.
3. Filter every proposed strategy through `Strategies.is_active()` so owner settings remain authoritative.
4. Keep the existing maximum of three steps and existing SCE hypothesis-only authority.
5. Record why each strategy was selected so later tests can inspect its evidence basis.

Before enabling by default, add a second dataset with independently authored/adversarial graphs and score generated insight grounding, duplicate hypotheses, abstention quality, step cost, and precision against outcomes. Current SCE strategy benchmarks have shown noisy outputs, so routing recall must not be mistaken for reasoning correctness.
