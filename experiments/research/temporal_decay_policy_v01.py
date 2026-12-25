"""Read-only research probe for Symbiont's temporal memory decay policies.

Run from the Symbiont repository root:
    python experiments/research/temporal_decay_policy_v01.py

This probe calls the repository's existing MemoryVault._decay and MemoryDecay
implementations. It does not open a real vault, write data, or modify source.
Candidate half-lives and reinforcement schedules are experimental hypotheses.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import core.memory_vault as memory_vault_module
from core.memory_vault import MemoryVault
from core.memory_decay import MemoryDecay

REPORT_DAYS = (1, 7, 30, 90, 180, 365)

# (experimental category, current MemoryVault kind, importance on its 1-10 scale)
MEMORY_TYPES = (
    ("working_context", "general", 5),
    ("emotional_state", "ambient", 5),
    ("open_loop", "open_loop", 7),
    ("episodic_event", "dialog", 6),
    ("semantic_fact", "knowledge", 7),
    ("preference", "preference", 7),
    ("principle", "principle", 8),
)

# Deliberately provisional values, not recommended production settings.
HALF_LIFE_DAYS = {
    "working_context": 0.5,
    "emotional_state": 2.0,
    "open_loop": 21.0,
    "episodic_event": 45.0,
    "semantic_fact": 180.0,
    "preference": 365.0,
    "principle": None,  # explicit owner revision, not automatic aging
}

# Deterministic test schedule: recurring use reinforces availability.
REINFORCE_EVERY_DAYS = {
    "working_context": 1,
    "emotional_state": 3,
    "open_loop": 7,
    "episodic_event": 30,
    "semantic_fact": 60,
    "preference": 90,
    "principle": 120,
}


def run_probe() -> dict:
    original_seconds_ago = memory_vault_module.seconds_ago
    virtual_age_days = 0.0
    memory_vault_module.seconds_ago = lambda _created_at: virtual_age_days * 86400.0
    probe_vault = object.__new__(MemoryVault)
    results = {}
    try:
        for category, current_kind, importance in MEMORY_TYPES:
            row = {
                "importance": importance,
                "kind": current_kind,
                "recall_count": 0,
                "created_at": "VIRTUAL_DAY_0",
            }
            existing = {}
            for day in REPORT_DAYS:
                virtual_age_days = float(day)
                # Normalize existing 1-10 MemoryVault weight to 0-1 for display.
                existing[day] = round(MemoryVault._decay(probe_vault, row) / 10.0, 4)

            half_life = HALF_LIFE_DAYS[category]
            if half_life is None:
                type_specific = {day: round(importance / 10.0, 4) for day in REPORT_DAYS}
                reinforced = dict(type_specific)
            else:
                engine = MemoryDecay(half_life_seconds=half_life * 86400.0)
                type_specific = {}
                for day in REPORT_DAYS:
                    score = engine.apply(
                        category,
                        activation=1.0,
                        importance=importance / 10.0,
                        age_seconds=day * 86400.0,
                        recall_count=0,
                    ).priority
                    type_specific[day] = round(score, 4)

                # Stateful day-by-day availability with periodic reinforcement.
                activation = 1.0
                recall_count = 0
                reinforced = {}
                for day in range(1, 366):
                    activation = engine.apply(
                        category,
                        activation=activation,
                        importance=importance / 10.0,
                        age_seconds=86400.0,
                        recall_count=recall_count,
                    ).activation
                    if day % REINFORCE_EVERY_DAYS[category] == 0:
                        activation = min(1.0, activation + 0.35)
                        recall_count += 1
                    if day in REPORT_DAYS:
                        priority = engine.score(
                            importance=importance / 10.0,
                            activation=activation,
                            age_seconds=day * 86400.0,
                            recall_count=recall_count,
                        )
                        reinforced[day] = round(priority, 4)

            results[category] = {
                "current_memoryvault_policy": existing,
                "type_specific_half_life": type_specific,
                "type_specific_plus_reinforcement": reinforced,
                "candidate_half_life_days": half_life,
                "reinforce_every_days": REINFORCE_EVERY_DAYS[category],
            }
    finally:
        memory_vault_module.seconds_ago = original_seconds_ago

    return {
        "experiment": "temporal_decay_policy_v01",
        "source_policy": {
            "no_decay_kinds": sorted(MemoryVault.NO_DECAY_KINDS),
            "decay_per_day": 0.15,
            "minimum_weight": 1.5,
            "memory_v2_decay_is_shadow_only": True,
            "memory_v2_uses_one_decay_engine": True,
        },
        "report_days": list(REPORT_DAYS),
        "score_note": (
            "Scores are normalized to 0-1 for display, but formulas differ; "
            "they are directional policy probes, not calibrated equivalent probabilities."
        ),
        "candidate_parameters_are_provisional": True,
        "results": results,
    }


if __name__ == "__main__":
    result = run_probe()
    print(json.dumps(result, ensure_ascii=False, indent=2))
