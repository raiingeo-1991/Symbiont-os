Symbiont Non-LLM Reasoning Experiment v0.1

Purpose: add a deterministic, provenance-aware causal-path strategy inside the existing SCE strategy registry. No LLM is called and no new architecture layer is added.

Files:
- non-llm-reasoning-v01.patch: source change + focused tests
- experiments/research/non_llm_reasoning_v01.py: 100-case synthetic benchmark
- experiments/research/non_llm_reasoning_v01_results.json: raw case classifications and summary
- docs_NON_LLM_REASONING_V01.md: methodology, results, limitations

Apply from repository root on a separate branch:
  patch --dry-run -p1 < non-llm-reasoning-v01.patch
  patch -p1 < non-llm-reasoning-v01.patch

Then run:
  python -m pytest tests/test_sce_*.py -q
  PYTHONPATH=. python experiments/research/non_llm_reasoning_v01.py

Do not apply directly to main. This is an experiment, not a production merge. Results are synthetic and do not establish real-world causal truth.
