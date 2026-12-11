"""SCE strategies benchmark v0.1 — какие стратегии угадывают спрятанные связи.

Синтетический мир: несколько областей; внутри — причинные цепочки и их «срезки»
(A→B→C и A→C), плюс ассоциации внутри области и случайные шумовые связи между
областями. Лаборатория SCE прячет 25% связей и смотрит, какие стратегия угадает.

Запуск из корня проекта: python experiments/research/sce_strategies_benchmark_v01.py
"""

import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.sce.config import Config  # noqa: E402
from core.sce.lab import Lab  # noqa: E402
from core.sce.store import KnowledgeStore  # noqa: E402
from core.sce.strategies import Strategies  # noqa: E402


def build_world(store, seed=1, areas=4, per_area=6, noise=4):
    rng = random.Random(seed)
    concepts = {}
    for a in range(areas):
        for i in range(per_area):
            key = f"a{a}c{i}"
            concepts[key] = store.concept(key, f"объект {a}-{i}")["concept_id"]

    def link(x, y, causal):
        lk = store.link(concepts[x], "влияет на" if causal else "упоминаются вместе", concepts[y], causal=causal)
        for r in ("owner", "mic"):
            store.add_evidence(lk["record_id"], "support", f"m-{x}-{y}-{r}", root_source_id=r)

    for a in range(areas):
        keys = [f"a{a}c{i}" for i in range(per_area)]
        chain = keys[:4]
        for x, y in zip(chain, chain[1:]):
            link(x, y, True)
        link(chain[0], chain[2], True)           # срезка, которую можно вывести
        link(chain[1], chain[3], True)
        for x, y in ((keys[3], keys[4]), (keys[4], keys[5]), (keys[3], keys[5])):
            link(x, y, False)                    # треугольник ассоциаций
    all_keys = sorted(concepts)
    for _ in range(noise):
        x, y = rng.sample(all_keys, 2)
        if x[:2] != y[:2]:
            link(x, y, False)


def main():
    with tempfile.TemporaryDirectory() as d:
        store = KnowledgeStore(Path(d) / "k.jsonl")
        build_world(store)
        config = Config(store)
        strategies = Strategies(store, config)
        lab = Lab(store, strategies, config)
        names = ["associative", "causal", "analogy", "backward"]
        strategies.compose("causal", "associative")
        names.append("causal+associative")
        print(f"мир: {len(store.concepts)} понятий, {len(store.links)} связей; 10 разбиений, прячем 25%")
        print(f"{'стратегия':22} {'угадано':>8} {'спрятано':>9} {'точность':>9} {'полнота':>8} {'F1':>6}")
        for name in names:
            hits = hidden = proposed = 0
            for seed in range(1, 11):
                r = lab.run(name, seed=seed)["result"]
                hits += r["hits"]
                hidden += r["hidden"]
                proposed += r["proposed_pairs"]
            p = hits / proposed if proposed else 0.0
            rc = hits / hidden if hidden else 0.0
            f1 = 2 * p * rc / (p + rc) if p + rc else 0.0
            print(f"{name:22} {hits:8} {hidden:9} {p:9.1%} {rc:8.1%} {f1:6.2f}")
        print("\nПредложения лаборатории:", lab.suggest() or "нет")


if __name__ == "__main__":
    main()
