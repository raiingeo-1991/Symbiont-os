"""Deterministic, LLM-free experiment: causal path evidence audit.

Compares the existing SCE causal strategy with an experimental evidence-aware
strategy over 100 labelled graph cases. Synthetic graph labels test provenance
logic, not real-world causal truth.
"""
from __future__ import annotations
import json
import tempfile
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.sce.store import KnowledgeStore
from core.sce.view import GraphView
from core.sce.strategies import Context, causal, causal_evidence


def add_concept(store, key):
    return store.concept(key, key.upper())["concept_id"]


def add_edge(store, ids, a, b, roots, *, causal=True, counter=()):
    link = store.link(ids[a], "leads_to", ids[b], causal=causal)
    for i, root in enumerate(roots):
        store.add_evidence(link["record_id"], "support", f"{a}-{b}-s{i}-{root}",
                           root_source_id=root, source_kind="observation")
    for i, root in enumerate(counter):
        store.add_evidence(link["record_id"], "counter", f"{a}-{b}-c{i}-{root}",
                           root_source_id=root, source_kind="observation")
    return link


def build_case(store, kind, seed):
    ids = {k: add_concept(store, k) for k in "abcdefx"}
    if kind == "independent_routes":
        add_edge(store, ids, "a", "b", (f"p{seed}-1",))
        add_edge(store, ids, "b", "d", (f"p{seed}-1",))
        add_edge(store, ids, "a", "c", (f"p{seed}-2",))
        add_edge(store, ids, "c", "d", (f"p{seed}-2",))
    elif kind == "shared_source_routes":
        root = f"shared-{seed}"
        add_edge(store, ids, "a", "b", (root,))
        add_edge(store, ids, "b", "d", (root,))
        add_edge(store, ids, "a", "c", (root,))
        add_edge(store, ids, "c", "d", (root,))
    elif kind == "single_route":
        add_edge(store, ids, "a", "b", (f"single-{seed}",))
        add_edge(store, ids, "b", "d", (f"single-{seed}",))
    elif kind == "no_route":
        add_edge(store, ids, "a", "b", (f"noise-{seed}",))
        add_edge(store, ids, "c", "d", (f"noise2-{seed}",))
    elif kind == "conflicted_route":
        add_edge(store, ids, "a", "b", (f"support-{seed}",), counter=(f"counter-{seed}",))
        add_edge(store, ids, "b", "d", (f"support-{seed}",))
    else:
        raise ValueError(kind)
    # Irrelevant branch: should not change the classification of a -> d.
    add_edge(store, ids, "a", "x", (f"decoy-{seed}",))
    return ids


def main():
    labels = {
        "independent_routes": "independent",
        "shared_source_routes": "shared_source",
        "single_route": "single_route",
        "no_route": "none",
        "conflicted_route": "none",
    }
    kinds = list(labels)
    rows = []
    with tempfile.TemporaryDirectory() as td:
        for kind in kinds:
            for i in range(20):
                store = KnowledgeStore(Path(td) / f"{kind}-{i}.jsonl")
                ids = build_case(store, kind, i)
                view = GraphView(store)
                ctx = Context(view, ids["a"], llm=None)
                baseline = [x for x in causal(ctx) if x.pair == (ids["a"], ids["d"])]
                candidate = [x for x in causal_evidence(ctx) if ids["d"] in x.concepts]
                if not candidate:
                    predicted = "none"
                elif any(x.kind == "hypothesis" for x in candidate):
                    predicted = "independent"
                elif any("общего корневого" in x.text for x in candidate):
                    predicted = "shared_source"
                else:
                    predicted = "single_route"
                rows.append({"case": kind, "expected": labels[kind], "predicted": predicted,
                             "baseline_transitive_hypothesis": bool(baseline),
                             "candidate_kind": candidate[0].kind if candidate else "none",
                             "candidate_basis": candidate[0].basis if candidate else ""})
    correct = sum(r["expected"] == r["predicted"] for r in rows)
    confusion = Counter((r["expected"], r["predicted"]) for r in rows)
    baseline_false_overreach = sum(
        r["baseline_transitive_hypothesis"] and r["expected"] in ("shared_source", "single_route", "none")
        for r in rows
    )
    print(f"CASES={len(rows)}")
    print(f"candidate_classification_accuracy={correct/len(rows):.3f} ({correct}/{len(rows)})")
    print(f"baseline_transitive_hypotheses={sum(r['baseline_transitive_hypothesis'] for r in rows)}")
    print(f"baseline_unqualified_hypotheses_on_non-independent_cases={baseline_false_overreach}")
    print("CONFUSION")
    for (expected, predicted), count in sorted(confusion.items()):
        print(f"{expected:18s} -> {predicted:18s}: {count}")
    print("LLM_CALLS=0 (Context.llm=None; both strategies are deterministic)")
    out = Path(__file__).with_name("non_llm_reasoning_v01_results.json")
    out.write_text(json.dumps({"cases": rows, "summary": {
        "total": len(rows), "correct": correct, "accuracy": correct/len(rows),
        "baseline_transitive_hypotheses": sum(r["baseline_transitive_hypothesis"] for r in rows),
        "baseline_unqualified_hypotheses_on_non_independent_cases": baseline_false_overreach,
        "llm_calls": 0,
    }}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"RESULTS_FILE={out}")

if __name__ == "__main__":
    main()
