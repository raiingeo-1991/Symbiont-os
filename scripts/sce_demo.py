"""Демонстрация первого среза SCE. Запуск из корня проекта:

    python scripts/sce_demo.py

Пишет во временную папку и ничего не трогает в symbiont_data.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.sce import KnowledgeStore, SelfModel, ThinkingCycle  # noqa: E402


def show(record):
    print(f"  [{record.status}] {record.statement}  ({record.reason})")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        store = KnowledgeStore(Path(tmp) / "knowledge.jsonl")

        print("1. Утверждение без данных — честное «не знаю»:")
        pump = store.create(
            "Насос Гамма перегревается из-за засора фильтра",
            "насос Гамма",
            kind="hypothesis",
            causal=True,
            alternatives=["Неисправен датчик температуры"],
            falsifiers=["После чистки фильтра температура не снизилась"],
        )
        show(pump)

        print("2. Модель уверенно «подтверждает» — это не доказательство:")
        pump = store.add_evidence(pump.record_id, "support", "local-llm", source_kind="llm")
        show(pump)

        print("3. Два независимых наблюдения — только ассоциация, не причина:")
        store.add_evidence(pump.record_id, "support", "owner", source_kind="owner")
        pump = store.add_evidence(pump.record_id, "support", "sensor-log", source_kind="document")
        show(pump)

        print("4. Реальная проверка: почистили фильтр — температура упала:")
        pump = store.add_check(pump.record_id, "Чистка фильтра, температура -12 градусов", True)
        show(pump)

        print("5. Новый факт противоречит выводу — пересмотр, история цела:")
        pump = store.add_evidence(pump.record_id, "counter", "technician", source_kind="observation",
                                  note="Через день снова перегрев при чистом фильтре")
        show(pump)
        print(f"     пересмотров: {pump.revisions}, событий по записи: {len(store.history(pump.record_id))}")

        print("6. Очередь исследований и бюджет:")
        store.open_research(pump.record_id, "Почему снова перегрев?", priority=1)
        cycle = ThinkingCycle(store, daily_budget=3)
        for report in cycle.run():
            print(f"  шаг: {report.status}; вопросы:")
            for q in report.open_questions:
                print(f"    - {q}")
        print(f"  бюджет на сегодня: осталось {cycle.budget_left()}")

        print("7. Модель себя: симуляция не доказывает способность:")
        me = SelfModel(store)
        me.record_attempt("перевод ru-pl", True, "Пробный перевод в песочнице", simulated=True)
        me.record_attempt("перевод ka-pl", True, "Владелец проверил перевод письма")
        for row in me.describe():
            print(f"  {row['capability']}: {row['label']} "
                  f"(реальных попыток {row['real_attempts']}, симуляций {row['simulations']})")

        print("Итог:", store.snapshot())


if __name__ == "__main__":
    main()
