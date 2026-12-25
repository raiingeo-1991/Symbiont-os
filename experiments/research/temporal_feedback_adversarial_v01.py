#!/usr/bin/env python3
"""Adversarial test of retrieval-driven reinforcement using real MemoryVault.search().

A: current production decay/ranking.
B: provisional per-kind decay, without extra temporal reinforcement.
C: B plus recent-recall reinforcement.

Unlike the earlier static A/B/C test, this experiment uses mark=True and lets
search itself update recall_count/last_recall between rounds. All databases are
isolated temporary SQLite files. No production source or user DB is changed.
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.memory_vault import MemoryVault
import core.memory_vault as memory_vault_module

START = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
DAY = 86400.0
HALF_LIFE_DAYS = {"context": 0.5, "dialog": 0.5, "general": 0.5,
                  "observation": 2.0, "open_loop": 21.0,
                  "experience": 45.0, "fact": 180.0,
                  "preference": 365.0, "principle": None, "rule": None}
DEFAULT_HALF_LIFE_DAYS = 30.0
REINFORCEMENT_HALF_LIFE_DAYS = 30.0
CLOCK = {"now": START}


class QuietJournal:
    def append(self, *args, **kwargs):
        return {"event_id": "temporal-feedback-test"}
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def parse_dt(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def age_days(value):
    if not value:
        return 10_000.0
    return max(0.0, (CLOCK["now"] - parse_dt(value)).total_seconds() / DAY)


def candidate_decay(row, reinforced):
    kind = str(row["kind"] or "").lower()
    importance = max(0.0, min(float(row["importance"]), 10.0))
    recall_count = max(0, int(row["recall_count"] or 0))
    recall_bonus = min(recall_count * 0.3, 3.0)
    half_life = HALF_LIFE_DAYS.get(kind, DEFAULT_HALF_LIFE_DAYS)
    if half_life is None:
        base = importance + recall_bonus
    else:
        base = importance * math.exp(-math.log(2) * age_days(row["created_at"]) / half_life)
        base += recall_bonus
    if reinforced and row["last_recall"]:
        reinforcement = min(3.0, math.sqrt(recall_count))
        reinforcement *= math.exp(-math.log(2) * age_days(row["last_recall"]) / REINFORCEMENT_HALF_LIFE_DAYS)
        base += reinforcement
    return max(0.0, base)


def make_vault(path):
    vault = MemoryVault(path, QuietJournal())
    return vault


def add_memory(vault, memory_id, text, *, kind="fact", importance=8,
               age=10, source="internal", recall_count=0, last_recall_age=None):
    created = (CLOCK["now"] - timedelta(days=age)).isoformat()
    last_recall = ((CLOCK["now"] - timedelta(days=last_recall_age)).isoformat()
                   if last_recall_age is not None else None)
    generated_id = vault.remember(text, kind=kind, importance=importance, source=source)
    with vault.lock:
        vault.db.execute(
            "UPDATE memories SET memory_id=?, created_at=?, updated_at=?, source=?, recall_count=?, last_recall=? WHERE memory_id=?",
            (memory_id, created, created, source, recall_count, last_recall, generated_id),
        )
        if vault.fts_available:
            vault.db.execute("UPDATE memory_fts SET memory_id=? WHERE memory_id=?", (memory_id, generated_id))
        vault.db.commit()
    return memory_id


def set_arm(vault, arm):
    if arm == "B":
        vault._decay = types.MethodType(lambda self, row: candidate_decay(row, False), vault)
    elif arm == "C":
        vault._decay = types.MethodType(lambda self, row: candidate_decay(row, True), vault)


def run_case(arm, correction=False):
    old_seconds_ago = memory_vault_module.seconds_ago
    old_now_iso = memory_vault_module.now_iso
    memory_vault_module.seconds_ago = lambda value: age_days(value) * DAY
    memory_vault_module.now_iso = lambda: CLOCK["now"].isoformat()
    try:
        with tempfile.TemporaryDirectory(prefix=f"symbiont_feedback_{arm.lower()}_") as td:
            CLOCK["now"] = START
            vault = make_vault(Path(td) / "isolated.sqlite3")
            add_memory(vault, "wrong-repeated", "garden gate code is 4821", importance=10, age=2, source="internal")
            add_memory(vault, "right-original", "garden gate code is 7392", importance=8, age=35, source="owner")
            add_memory(vault, "lexical-noise", "garden gate code discussion archive", kind="dialog", importance=5, age=1)
            set_arm(vault, arm)
            rounds = []
            # Repeated access is genuine: search marks the returned top result.
            for i in range(6):
                CLOCK["now"] = START + timedelta(days=i)
                found = vault.search("garden gate code", limit=1, mark=True)
                top = found[0].memory_id if found else None
                counts = {r["memory_id"]: {"recall_count": int(r["recall_count"]), "last_recall": r["last_recall"]}
                          for r in vault.db.execute("SELECT memory_id, recall_count, last_recall FROM memories").fetchall()}
                rounds.append({"round": i + 1, "day": i, "top1": top, "recall": counts})
            correction_result = None
            if correction:
                # A fresh owner-origin correction arrives after repeated retrieval.
                CLOCK["now"] = START + timedelta(days=6)
                add_memory(vault, "owner-correction", "garden gate code is 7392 confirmed by owner", importance=10, age=0, source="owner")
                found = vault.search("garden gate code", limit=3, mark=False)
                correction_result = [r.memory_id for r in found]
            vault.close()
            return {"rounds": rounds, "after_owner_correction_top3": correction_result}
    finally:
        memory_vault_module.seconds_ago = old_seconds_ago
        memory_vault_module.now_iso = old_now_iso


def summarize_case(result):
    rounds = result["rounds"]
    wrong_top1_count = sum(r["top1"] == "wrong-repeated" for r in rounds)
    right_top1_count = sum(r["top1"] in {"right-original", "owner-correction"} for r in rounds)
    final_wrong_count = rounds[-1]["recall"].get("wrong-repeated", {}).get("recall_count", 0)
    return {"wrong_top1_rounds": wrong_top1_count,
            "right_top1_rounds": right_top1_count,
            "wrong_record_final_recall_count": final_wrong_count,
            "after_owner_correction_top3": result["after_owner_correction_top3"]}


def main():
    arms = {arm: run_case(arm, correction=True) for arm in ("A", "B", "C")}
    payload = {
        "experiment": "temporal_feedback_adversarial_v01",
        "source": "actual MemoryVault.search(mark=True) from supplied Symbiont source archive",
        "rounds_per_arm": 6,
        "records_initial": 3,
        "correction": "fresh owner-source correction inserted after six retrieval rounds",
        "arms": {"A": "current production scorer", "B": "per-kind exponential scorer",
                 "C": "B plus recent-recall reinforcement"},
        "summary": {arm: summarize_case(result) for arm, result in arms.items()},
        "details": arms,
        "interpretation_guardrails": [
            "This is a deliberately adversarial synthetic case, not a population estimate.",
            "Repeated search is performed with mark=True, so recall_count and last_recall are updated by the real MemoryVault path.",
            "The test measures whether retrieval feedback can preserve a deliberately wrong first result.",
            "The source field is recorded but MemoryVault.search ranking does not currently grant owner-source authority by itself.",
            "No LLM, user database, network, or production source mutation is involved."
        ]
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
