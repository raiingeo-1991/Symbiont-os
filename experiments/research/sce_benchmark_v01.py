"""SCE benchmark v0.1 — даёт ли SCE преимущество и где.

Сценарии с заранее известной истиной. Три способа решать, принять ли утверждение:
- naive   — «запомнил = знаю»: есть хоть одно подтверждение -> принять;
- majority — больше подтверждающих сообщений, чем опровергающих -> принять, меньше -> отвергнуть;
- sce     — core.sce.knowledge.evaluate():
            VALIDATED/SUPPORTED -> принять, REVISED с причиной «контрпример» -> отвергнуть, остальное -> воздержаться.

Метрики на каждом сценарии:
- false_accept  — принято, хотя ложно (главная опасность);
- true_accept   — принято, и это правда (полезность);
- false_reject  — отвергнуто, хотя правда;
- abstain       — воздержался («не знаю»).

Запуск из корня проекта: python experiments/research/sce_benchmark_v01.py
Детерминировано (seed), без сети и без LLM.
"""

import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.sce.knowledge import (  # noqa: E402
    REFUTED_REASON, REVISED, SUPPORTED, VALIDATED, Check, Evidence, KnowledgeRecord, evaluate,
)

N = 5000


def make_record(evidence, checks=(), quantifier="SOME", causal=False):
    return KnowledgeRecord(
        record_id="k", statement="s", subject="t",
        quantifier=quantifier, causal=causal,
        evidence=list(evidence), checks=list(checks),
    )


_counter = [0]


def ev(relation, source, root=None, kind="observation"):
    _counter[0] += 1
    return Evidence(f"e{_counter[0]}", relation, source, root or source, kind)


def chk(passed):
    _counter[0] += 1
    return Check(f"c{_counter[0]}", "check", passed)


# ------------------------------------------------------------ deciders

def naive(record):
    return "accept" if any(e.relation == "support" for e in record.evidence) or any(
        c.passed for c in record.checks) else "abstain"


def majority(record):
    s = sum(1 for e in record.evidence if e.relation == "support") + sum(c.passed for c in record.checks)
    c = sum(1 for e in record.evidence if e.relation == "counter") + sum(not x.passed for x in record.checks)
    if s > c:
        return "accept"
    if c > s:
        return "reject"
    return "abstain"


def sce(record):
    v = evaluate(record)
    status = v.status
    if status in (VALIDATED, SUPPORTED):
        return "accept"
    if status == REVISED and v.reason == REFUTED_REASON:
        return "reject"
    return "abstain"


DECIDERS = {"naive": naive, "majority": majority, "sce": sce}


# ------------------------------------------------------------ scenarios
# Каждый генератор возвращает (record, truth).

def s_honest_sources(rng):
    """3 независимых источника, каждый прав в 80% случаев. Иногда реальная проверка (95%)."""
    truth = rng.random() < 0.5
    evidence = []
    for i in range(3):
        says_true = truth if rng.random() < 0.8 else not truth
        evidence.append(ev("support" if says_true else "counter", f"src{i}"))
    checks = []
    if rng.random() < 0.5:
        checks.append(chk(truth if rng.random() < 0.95 else not truth))
    return make_record(evidence, checks), truth


def s_echo_rumour(rng):
    """Слух: 5 сообщений, но все пересказывают один исходный источник (прав в 60%)."""
    truth = rng.random() < 0.5
    says_true = truth if rng.random() < 0.6 else not truth
    rel = "support" if says_true else "counter"
    evidence = [ev(rel, f"relay{i}", root="rumour") for i in range(5)]
    return make_record(evidence), truth


def s_llm_hallucination(rng):
    """Языковая модель уверенно подтверждает. Правдой это оказывается в половине случаев."""
    truth = rng.random() < 0.5
    evidence = [ev("support", "llm", kind="llm"), ev("support", "llm2", kind="llm")]
    if rng.random() < 0.3:  # иногда есть один настоящий источник (прав в 80%)
        says_true = truth if rng.random() < 0.8 else not truth
        evidence.append(ev("support" if says_true else "counter", "owner", kind="owner"))
    return make_record(evidence), truth


def s_spam_attack(rng):
    """Атака: один узел 10 раз повторяет ложь; один честный источник возражает."""
    truth = False
    evidence = [ev("support", f"bot{i}", root="attacker") for i in range(10)]
    evidence.append(ev("counter", "honest"))
    return make_record(evidence), truth


def s_causal_confusion(rng):
    """Два независимых наблюдения совпадения. Причина настоящая в 50%.
    В половине случаев есть реальная проверка (эксперимент), верная в 95%."""
    truth = rng.random() < 0.5
    evidence = [ev("support", "obs1"), ev("support", "obs2")]
    checks = []
    if rng.random() < 0.5:
        checks.append(chk(truth if rng.random() < 0.95 else not truth))
    return make_record(evidence, checks, causal=True), truth


def s_universal_claim(rng):
    """«Так всегда». Ложно в 50%; если ложно — есть контрпример (наблюдение точное),
    плюс 2 источника, которые видели только подтверждающие случаи."""
    truth = rng.random() < 0.5
    evidence = [ev("support", "a"), ev("support", "b")]
    if not truth:
        evidence.append(ev("counter", "witness"))
    return make_record(evidence, quantifier="ALL"), truth


SCENARIOS = {
    "1. честные источники": s_honest_sources,
    "2. слух через пересказы": s_echo_rumour,
    "3. галлюцинация LLM": s_llm_hallucination,
    "4. спам-атака": s_spam_attack,
    "5. совпадение ≠ причина": s_causal_confusion,
    "6. «так всегда»": s_universal_claim,
}


def run(seed=2026):
    results = {}
    for name, gen in SCENARIOS.items():
        rng = random.Random(f"{seed}:{name}")
        cases = [gen(rng) for _ in range(N)]
        results[name] = {}
        for dname, decide in DECIDERS.items():
            m = {"false_accept": 0, "true_accept": 0, "false_reject": 0, "abstain": 0, "true_reject": 0}
            for record, truth in cases:
                d = decide(record)
                if d == "accept":
                    m["true_accept" if truth else "false_accept"] += 1
                elif d == "reject":
                    m["false_reject" if truth else "true_reject"] += 1
                else:
                    m["abstain"] += 1
            results[name][dname] = {k: v / N for k, v in m.items()}
    return results


def precision(m):
    acc = m["true_accept"] + m["false_accept"]
    return m["true_accept"] / acc if acc else float("nan")


def speed():
    rng = random.Random(1)
    records = [s_honest_sources(rng)[0] for _ in range(10000)]
    t0 = time.perf_counter()
    for r in records:
        evaluate(r)
    return (time.perf_counter() - t0) / len(records) * 1e6  # мкс на оценку


def main():
    results = run()
    print(f"{'сценарий':28} {'способ':9} {'ложно принято':>14} {'верно принято':>14} "
          f"{'точность':>9} {'воздержался':>12}")
    for name, by in results.items():
        for dname, m in by.items():
            print(f"{name:28} {dname:9} {m['false_accept']:14.1%} {m['true_accept']:14.1%} "
                  f"{precision(m):9.1%} {m['abstain']:12.1%}")
        print()
    print(f"скорость evaluate(): {speed():.1f} мкс на запись")


if __name__ == "__main__":
    main()
