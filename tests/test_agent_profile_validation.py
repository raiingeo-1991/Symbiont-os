import json

import pytest

from core.agent_profile import AgentProfile


@pytest.mark.parametrize(
    "payload",
    [
        {"traits": ["not", "an", "object"]},
        {"traits": {"curiosity": "high"}},
        {"traits": {"curiosity": True}},
        {"traits": {"curiosity": 1.5}},
        {"traits": {"curiosity": float("nan")}},
        {"aliases": "not-a-list"},
        {"aliases": ["valid", 7]},
        {"style": "unknown"},
        {"role": "UNKNOWN"},
        {"name": ""},
        {"name": 42},
    ],
)
def test_invalid_known_profile_fields_are_quarantined(tmp_path, payload):
    path = tmp_path / "agent.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    profile = AgentProfile(path)

    assert profile.quarantined is not None
    assert path.exists()
    assert profile.data == profile._default()
    assert profile.traits_prompt() == ""
    quarantined = tmp_path / profile.quarantined
    assert quarantined.exists()


def test_valid_profile_and_unknown_future_fields_are_preserved(tmp_path):
    path = tmp_path / "agent.json"
    original = {
        "name": "Alfa",
        "aliases": ["alfa", "a"],
        "style": "mentor",
        "role": "RESEARCHER",
        "traits": {"curiosity": 0.75},
        "future_extension": {"schema": 2},
    }
    path.write_text(json.dumps(original), encoding="utf-8")

    profile = AgentProfile(path)

    assert profile.quarantined is None
    assert profile.name() == "Alfa"
    assert profile.style() == "mentor"
    assert profile.role() == "RESEARCHER"
    assert profile.traits() == {"curiosity": 0.75}
    assert profile.data["future_extension"] == {"schema": 2}
    assert "curiosity=75%" in profile.traits_prompt()


def test_save_refuses_to_persist_invalid_direct_mutation(tmp_path):
    profile = AgentProfile(tmp_path / "agent.json")
    profile.data["traits"] = ["broken"]

    with pytest.raises(ValueError, match="traits"):
        profile.save()
