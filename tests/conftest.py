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
