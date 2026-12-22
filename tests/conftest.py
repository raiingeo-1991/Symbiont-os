"""Тесты не зависят от настроек телефона владельца.

Владелец включает функции переменными окружения (например,
export SYMBIONT_SCA1_SHADOW=1 в ~/.bashrc). Без этой изоляции тест
«Shadow ни разу не включался» видит включённый Shadow. Тест, которому
переменная нужна, ставит её сам через monkeypatch.setenv.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(autouse=True)
def _isolate_symbiont_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith("SYMBIONT_"):
            monkeypatch.delenv(name, raising=False)
    # Карта слов на телефоне владельца включается сама; тест берёт её, только если просит.
    monkeypatch.setenv("SYMBIONT_WORD_MAP", "")


# Долгие тесты — каждый идёт десятки секунд или минуты (замер --durations, 16.12.2026).
# Полный прогон по-прежнему запускает всё. Быстрый прогон во время работы:
#   python -m pytest -q -n 4 -m "not slow" tests
# Перед слиянием в main — всегда полный прогон.
SLOW_TESTS = (
    "test_memory_v2_stress.py::",                                   # 30 000 записей
    "test_modes.py::test_all_combinations_and_transitions_hold_the_laws",
    "test_modes.py::test_cli",
    "test_p2p_drill.py::test_drill_runs_against_a_working_network",
    "test_fault_drill.py::test_drill_runs_on_copies_and_never_touches_live_data",
    "test_toggles.py::test_cli",
    "test_toggles.py::test_every_switch_holds_the_laws",
    # Прожитые жизни: на телефоне каждая идёт по нескольку минут (замер владельца, 22.12.2026).
    "test_about_owner.py::test_the_polygon",
    "test_change.py::test_a_life_full_of_changes",
    "test_habits.py::test_the_polygon",
    "test_human_talk.py::test_a_month_of_heavy_talk",
    "test_own_words.py::test_a_life_of_asking_again",
    "test_shelves.py::test_the_polygon",
    "test_talk.py::test_a_month_of_living_talk",
)


def pytest_collection_modifyitems(config, items):
    for item in items:
        if any(slow in item.nodeid for slow in SLOW_TESTS):
            item.add_marker(pytest.mark.slow)
