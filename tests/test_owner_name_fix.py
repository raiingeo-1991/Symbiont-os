from types import SimpleNamespace

import pytest

from core.owner_profile import OwnerProfile
from symbiont_core import Shell


def make(tmp_path, name, answers=()):
    owner = OwnerProfile(tmp_path / "owner.json")
    if name:
        owner.update({"name": name})
    sym = SimpleNamespace(owner=owner, profile=SimpleNamespace(name=lambda: "Сим"))
    shell = Shell(sym)
    queue = list(answers)
    asked = []
    shell._ask_owner = lambda q: asked.append(q) or (queue.pop(0) if queue else "нет")
    return shell, owner, asked


@pytest.mark.parametrize("stored,fixed", [
    ("меня завут Мамед", "Мамед"),
    ("меня зовут Мамед", "Мамед"),
    ("Привет, меня зовут анна мария", "Анна Мария"),
    ("я — Нино", "Нино"),
])
def test_phrase_name_is_fixed_after_yes(tmp_path, stored, fixed):
    shell, owner, asked = make(tmp_path, stored, ["да"])
    assert shell._offer_name_fix(interactive=True) is True
    assert owner.name() == fixed
    assert stored in asked[0]
    # прежнее значение не потерялось молча — оно в истории
    assert owner.data["history"][-1]["old"] == stored
    assert OwnerProfile(tmp_path / "owner.json").name() == fixed


def test_nothing_changes_without_yes(tmp_path):
    shell, owner, _ = make(tmp_path, "меня завут Мамед", ["нет"])
    assert shell._offer_name_fix(interactive=True) is False
    assert owner.name() == "меня завут Мамед"


@pytest.mark.parametrize("name", ["Мамед", "мамед", "Анна Мария", None])
def test_normal_names_are_not_questioned(tmp_path, name):
    shell, _, asked = make(tmp_path, name, ["да"])
    assert shell._offer_name_fix(interactive=True) is False
    assert asked == []


def test_not_asked_when_not_interactive(tmp_path):
    shell, owner, asked = make(tmp_path, "меня завут Мамед", ["да"])
    assert shell._offer_name_fix(interactive=False) is False
    assert asked == [] and owner.name() == "меня завут Мамед"
