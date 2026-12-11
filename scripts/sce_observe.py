"""Эксперимент SCE v0.1 (раздел 13): наблюдение за памятью симбионта.

    python scripts/sce_observe.py
    python scripts/sce_observe.py --explain 5
    python scripts/sce_observe.py --memory symbiont_data/memory.sqlite3 \
        --store symbiont_data/sce_experiment/knowledge.jsonl

Память только читается (с копии). Результаты пишутся в отдельное
экспериментальное хранилище. Повторный запуск показывает, что изменилось.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.sce.links import explain, strength  # noqa: E402
from core.sce.observer import observe  # noqa: E402
from core.sce.store import KnowledgeStore  # noqa: E402


def name(store, link_id):
    link = store.links[link_id]
    a, b = store.concepts[link["a"]]["name"], store.concepts[link["b"]]["name"]
    return f"{a} — {link['relation']} — {b}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory", default="symbiont_data/memory.sqlite3")
    parser.add_argument("--store", default="symbiont_data/sce_experiment/knowledge.jsonl")
    parser.add_argument("--explain", type=int, default=3, help="сколько связей объяснить")
    args = parser.parse_args()

    store = KnowledgeStore(Path(args.store))
    if store.recovered_torn_tail:
        print(f"После сбоя недописанная строка отложена в {store.recovered_torn_tail}")
    report = observe(Path(args.memory), store)

    print(f"Записей памяти: {report.records_seen}, новых для SCE: {report.records_new}")
    print(f"Новых понятий: {report.concepts_new}, новых связей: {len(report.links_new)}")
    print("Память не изменилась." if report.memory_unchanged
          else "ВНИМАНИЕ: файл памяти изменился во время запуска (возможно, его менял сам симбионт).")
    for title, items in (("Окрепли", report.stronger), ("Ослабли", report.weaker)):
        if items:
            print(f"{title}:")
            for link_id, old, new in items:
                print(f"  {name(store, link_id)}: {old} → {new}")
    if report.patterns:
        print("Закономерности (вместе чаще, чем ожидалось):")
        for p in report.patterns[:10]:
            print(f"  {name(store, p.link_id)}: вместе {p.together} раз, ожидалось {p.expected}")
    if report.conflicts:
        print("Противоречия и отозванные связи:")
        for link_id in report.conflicts:
            print(f"  {name(store, link_id)} — {strength(store, link_id).level}")

    ranked = sorted(store.links, key=lambda lid: (-strength(store, lid).rank,
                                                  -strength(store, lid).observations, lid))
    for link_id in ranked[: max(0, args.explain)]:
        print()
        print("\n".join(explain(store, link_id)))
    print()
    print("Итог хранилища:", store.snapshot())


if __name__ == "__main__":
    main()
