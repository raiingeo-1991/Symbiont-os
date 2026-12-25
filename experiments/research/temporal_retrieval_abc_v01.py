#!/usr/bin/env python3
"""Deterministic A/B/C temporal-memory retrieval experiment on real MemoryVault.search.

A: current production MemoryVault._decay.
B: provisional per-kind exponential availability decay.
C: B plus a short-lived reinforcement bonus from last_recall.

All arms use isolated SQLite vaults, the same synthetic records, and the same queries.
No production source or user database is modified.
"""
from __future__ import annotations

import json
import math
import tempfile
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

# Make the repository root importable when this file is run directly.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.memory_vault import MemoryVault
import core.memory_vault as memory_vault_module

NOW = datetime(2026, 12, 24, 20, 0, tzinfo=timezone.utc)
DAY = 86400.0
TOP_K = 3

HALF_LIFE_DAYS = {
    "context": 0.5,
    "dialog": 0.5,
    "general": 0.5,
    "observation": 2.0,
    "open_loop": 21.0,
    "experience": 45.0,
    "fact": 180.0,
    "preference": 365.0,
    "principle": None,
    "rule": None,
}
DEFAULT_HALF_LIFE_DAYS = 30.0
REINFORCEMENT_HALF_LIFE_DAYS = 30.0


class QuietJournal:
    def append(self, *args, **kwargs):
        return {"event_id": "temporal-test"}

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def iso_age(days: float) -> str:
    return (NOW - timedelta(days=float(days))).isoformat()


def age_days(value: str | None) -> float:
    if not value:
        return 10_000.0
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (NOW - parsed).total_seconds() / DAY)


def make_cases():
    """One query per case; IDs in relevant are the answer key."""
    records = []
    cases = []

    def add_case(name, query, entries, relevant):
        ids = []
        for suffix, text, kind, age, importance, recall_count, last_recall in entries:
            memory_id = f"{name}-{suffix}"
            records.append({
                "id": memory_id, "text": text, "kind": kind,
                "age_days": age, "importance": importance,
                "recall_count": recall_count, "last_recall_days": last_recall,
            })
            if suffix in relevant:
                ids.append(memory_id)
        cases.append({"name": name, "query": query, "relevant": ids})

    add_case("temporary_context", "temporary desk location", [
        ("stale", "temporary desk location is room 12", "context", 45, 8, 0, None),
        ("current", "temporary desk location is room 4", "context", 0.2, 8, 0, None),
        ("noise", "temporary desk location discussion notes", "context", 20, 5, 0, None),
    ], ["current"])

    add_case("open_loop", "passport renewal deadline", [
        ("closed", "passport renewal deadline was last month", "open_loop", 70, 8, 0, None),
        ("active", "passport renewal deadline is next month", "open_loop", 2, 8, 0, None),
        ("noise", "passport renewal deadline discussion", "general", 15, 5, 0, None),
    ], ["active"])

    add_case("episodic", "train station incident", [
        ("old", "train station incident involved a cancelled train", "experience", 240, 8, 0, None),
        ("recent", "train station incident involved a lost bag", "experience", 8, 8, 0, None),
        ("noise", "train station incident was discussed", "dialog", 30, 5, 0, None),
    ], ["recent"])

    add_case("semantic_update", "project codename", [
        ("obsolete", "project codename was Amber", "fact", 300, 8, 0, None),
        ("current", "project codename is Juniper", "fact", 12, 8, 0, None),
        ("noise", "project codename planning notes", "general", 25, 5, 0, None),
    ], ["current"])

    add_case("preference_update", "coffee preference", [
        ("old", "coffee preference is oat milk", "preference", 340, 8, 0, None),
        ("current", "coffee preference is black coffee", "preference", 12, 8, 0, None),
        ("noise", "coffee preference conversation", "dialog", 2, 5, 0, None),
    ], ["current"])

    add_case("stable_fact", "birth city", [
        ("true", "birth city is Gdansk", "fact", 330, 8, 0, None),
        ("noise", "birth city was mentioned in conversation", "dialog", 4, 5, 0, None),
        ("noise2", "birth city background note", "general", 30, 5, 0, None),
    ], ["true"])

    add_case("stable_preference", "preferred writing language", [
        ("true", "preferred writing language is Russian", "preference", 330, 8, 0, None),
        ("noise", "preferred writing language discussion", "dialog", 5, 5, 0, None),
        ("noise2", "preferred writing language notes", "general", 20, 5, 0, None),
    ], ["true"])

    add_case("principle", "privacy principle", [
        ("true", "privacy principle never share private keys", "principle", 330, 8, 0, None),
        ("noise", "privacy principle discussion", "dialog", 3, 5, 0, None),
        ("noise2", "privacy principle note", "general", 20, 5, 0, None),
    ], ["true"])

    add_case("reinforced_fact", "garden gate code", [
        ("reinforced", "garden gate code is 4821", "fact", 250, 10, 4, 0.5),
        ("new_noise", "garden gate code context updated", "context", 0.2, 7, 3, 40),
        ("old_noise", "garden gate code old discussion", "general", 60, 5, 0, None),
    ], ["reinforced"])

    add_case("unreinforced_context", "delivery address context", [
        ("stale", "delivery address context is old warehouse", "context", 45, 8, 0, None),
        ("current", "delivery address context is new warehouse", "context", 0.2, 8, 0, None),
        ("noise", "delivery address context discussion", "dialog", 3, 5, 0, None),
    ], ["current"])

    add_case("long_term_experience", "mountain trip memory", [
        ("true", "mountain trip memory sunrise", "experience", 210, 8, 0, None),
        ("noise", "mountain trip memory discussion note archive detail", "dialog", 3, 5, 0, None),
        ("noise2", "mountain trip memory note archive detail", "general", 25, 5, 0, None),
    ], ["true"])

    return records, cases


def candidate_decay(row, reinforced: bool):
    kind = str(row["kind"] or "").lower()
    importance = max(0.0, min(float(row["importance"]), 10.0))
    recall_count = max(0, int(row["recall_count"] or 0))
    # Preserve the current bounded recall contribution in B and C, so C isolates
    # the effect of *time-bounded* reinforcement rather than deleting recall history.
    recall_bonus = min(recall_count * 0.3, 3.0)
    half_life = HALF_LIFE_DAYS.get(kind, DEFAULT_HALF_LIFE_DAYS)
    if half_life is None:
        base = importance + recall_bonus
    else:
        base = importance * math.exp(-math.log(2) * age_days(row["created_at"]) / half_life)
        base += recall_bonus
    if reinforced and row["last_recall"]:
        recent_recall_age = age_days(row["last_recall"])
        reinforcement = min(3.0, 1.0 * math.sqrt(recall_count))
        reinforcement *= math.exp(-math.log(2) * recent_recall_age / REINFORCEMENT_HALF_LIFE_DAYS)
        base += reinforcement
    return max(0.0, base)


def build_vault(path, records):
    vault = MemoryVault(path, QuietJournal())
    for item in records:
        memory_id = vault.remember(
            item["text"], kind=item["kind"], importance=item["importance"],
            metadata={"benchmark_id": item["id"]},
        )
        created = iso_age(item["age_days"])
        last_recall = iso_age(item["last_recall_days"]) if item["last_recall_days"] is not None else None
        with vault.lock:
            vault.db.execute(
                "UPDATE memories SET memory_id=?, created_at=?, updated_at=?, recall_count=?, last_recall=? WHERE memory_id=?",
                (item["id"], created, created, item["recall_count"], last_recall, memory_id),
            )
            if vault.fts_available:
                vault.db.execute(
                    "UPDATE memory_fts SET memory_id=? WHERE memory_id=?",
                    (item["id"], memory_id),
                )
            vault.db.commit()
    return vault


def run_arm(arm, records, cases):
    old_seconds_ago = memory_vault_module.seconds_ago
    memory_vault_module.seconds_ago = lambda value: age_days(value) * DAY
    try:
        with tempfile.TemporaryDirectory(prefix=f"symbiont_temporal_{arm.lower()}_") as td:
            vault = build_vault(Path(td) / "isolated.sqlite3", records)
            if arm == "B":
                vault._decay = types.MethodType(lambda self, row: candidate_decay(row, False), vault)
            elif arm == "C":
                vault._decay = types.MethodType(lambda self, row: candidate_decay(row, True), vault)
            results = {}
            for case in cases:
                found = vault.search(case["query"], limit=TOP_K, mark=False)
                ids = [record.memory_id for record in found]
                relevant = set(case["relevant"])
                hits = sum(1 for value in ids if value in relevant)
                relevant_positions = [index + 1 for index, value in enumerate(ids) if value in relevant]
                first_relevant_rank = min(relevant_positions) if relevant_positions else None
                results[case["name"]] = {
                    "query": case["query"],
                    "relevant": sorted(relevant),
                    "retrieved": ids,
                    "hits": hits,
                    "precision_at_1": 1.0 if ids and ids[0] in relevant else 0.0,
                    "recall_at_3": hits / max(1, len(relevant)),
                    "first_relevant_rank": first_relevant_rank,
                    "reciprocal_rank": 1.0 / first_relevant_rank if first_relevant_rank else 0.0,
                    "top1_hit": bool(ids and ids[0] in relevant),
                }
            vault.close()
            return results
    finally:
        memory_vault_module.seconds_ago = old_seconds_ago


def summarize(results):
    total_cases = len(results)
    hits = sum(item["hits"] for item in results.values())
    total_relevant = sum(len(item["relevant"]) for item in results.values())
    return {
        "cases": total_cases,
        "precision_at_1": round(sum(x["top1_hit"] for x in results.values()) / total_cases, 4),
        "mean_reciprocal_rank": round(sum(x["reciprocal_rank"] for x in results.values()) / total_cases, 4),
        "recall_at_3": round(hits / max(1, total_relevant), 4),
        "top1_accuracy": round(sum(x["top1_hit"] for x in results.values()) / total_cases, 4),
        "top1_intrusions": sum(1 for x in results.values() if not x["top1_hit"]),
    }


def main():
    records, cases = make_cases()
    arms = {arm: run_arm(arm, records, cases) for arm in ("A", "B", "C")}
    summary = {arm: summarize(result) for arm, result in arms.items()}
    per_case = {}
    for case in cases:
        name = case["name"]
        per_case[name] = {
            arm: {
                "top1": (arms[arm][name]["retrieved"] or [None])[0],
                "retrieved": arms[arm][name]["retrieved"],
                "top1_hit": arms[arm][name]["top1_hit"],
            }
            for arm in ("A", "B", "C")
        }
    payload = {
        "experiment": "temporal_retrieval_abc_v01",
        "source": "actual MemoryVault.search() from supplied Symbiont source archive",
        "now_virtual": NOW.isoformat(),
        "records": len(records),
        "queries": len(cases),
        "top_k": TOP_K,
        "arms": {
            "A": "Current production _decay; no source changes",
            "B": "Per-kind exponential availability half-lives; provisional",
            "C": "B plus a 30-day half-life reinforcement bonus from last_recall; provisional",
        },
        "candidate_half_life_days": HALF_LIFE_DAYS,
        "default_half_life_days": DEFAULT_HALF_LIFE_DAYS,
        "reinforcement_half_life_days": REINFORCEMENT_HALF_LIFE_DAYS,
        "summary": summary,
        "per_case": per_case,
        "details": arms,
        "limitations": [
            "Synthetic, hand-authored corpus and answer keys; not a representative owner memory corpus.",
            "All arms use real MemoryVault.search() and isolated SQLite databases, but B/C replace only the instance _decay scorer.",
            "Exact lexical matches remain retrievable by design; recall@3 is expected to be high because each query has three lexical candidates. Top-1 accuracy and MRR are the discriminating ranking metrics.",
            "The category-to-kind mapping and half-lives are provisional hypotheses, not approved production policy.",
            "The reinforcement rule is an experimental scoring bonus and does not change created_at or last_recall.",
            "No LLM, user database, network, or production source mutation is involved.",
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
