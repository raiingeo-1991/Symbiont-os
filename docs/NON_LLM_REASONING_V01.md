# Symbiont: Non-LLM Reasoning Experiment v0.1

## Goal

Test a concrete improvement to deterministic reasoning without invoking a language model. The experiment reuses the existing SCE graph, evidence lifecycle, source-root provenance, and strategy registry. It adds no new architecture layer.

## Existing capability used

SCE already contains deterministic strategies for association, causal chains, analogy, patterns, contradictions, thought experiments, scenarios, backward reasoning, and assumption review. Its Knowledge Lifecycle distinguishes support from counter-evidence, counts independent root sources, quarantines `llm` and `derived` evidence, and prevents unverified hypotheses from becoming supported/validated facts.

## Change under test

Added the built-in strategy `causal_evidence` in `core/sce/strategies.py`.

- Enumerates simple directed causal paths from the focus, bounded by the existing `MAX_DEPTH`.
- Collects root-source IDs from each edge. Only evidence already accepted by `GraphView` participates.
- A transitive causal hypothesis is emitted only when two distinct paths have non-empty, non-overlapping root-source sets.
- If there is only one route, or multiple routes share a root source, the strategy opens a question instead of proposing a causal link.
- A conflicted edge is not traversed because the existing graph view excludes it from usable causal edges.
- An already-recorded direct causal relation is not duplicated. A non-causal association does not suppress a missing causal hypothesis.
- Results remain hypotheses/questions. The strategy never writes evidence or marks a claim supported/validated.
- No LLM callback is used.

## Experiment

100 deterministic synthetic graph cases, 20 per class:

1. Two causal paths with independent roots.
2. Two paths sharing the same root.
3. One causal path only.
4. No path.
5. A path containing a conflicted edge.

The existing `causal` strategy was run on the same graphs as a baseline. The new strategy classified the target relation as independent-path hypothesis, shared-source question, single-path question, or no output.

## Results

- Candidate classification: 100/100 (1.000) on this controlled synthetic set.
- Baseline causal strategy emitted 60 transitive hypotheses: 20 independent-path, 20 shared-source, and 20 single-path cases.
- The baseline did not distinguish the provenance quality of the latter 40 cases; the new strategy downgraded them to questions.
- No output was generated for the 40 no-path/conflicted cases.
- LLM calls: 0. Both direct strategy tests used `Context.llm=None`; an integration test ran `SCEngine(..., llm=None)`.
- In the integration test, the generated record was not `SUPPORTED` or `VALIDATED`.

## Tests

- New focused tests: 10 passed.
- Complete SCE test group (`tests/test_sce_*.py`): 117 passed.
- `compileall` passed for SCE, the new tests, and the experiment script.

## Interpretation and limitations

This is evidence that the new deterministic strategy correctly distinguishes source-independent graph paths under the rules used to generate the test cases. The synthetic labels and the strategy share the same formal assumptions, so 100% is not an independent measure of real-world reasoning accuracy. It does not establish semantic understanding, general intelligence, or real-world causal truth.

The change improves epistemic discipline, not language fluency: Symbiont is less likely to promote a single or source-dependent causal route into a new causal-link hypothesis. It still needs external/owner observations or real checks before a claim can become supported or validated.

The uploaded archive did not include the canonical personal MemoryVault database. No real owner memory corpus was used. Full repository tests and Android/Termux performance were not run.

## Safety / integration

The change was tested in an isolated extraction of the supplied archive. It was not applied to `main`, Termux, or the user's working repository. Existing IH patch files were not edited. Review and apply only on a separate working branch after `git apply --check` / patch dry-run and the relevant regression tests.
