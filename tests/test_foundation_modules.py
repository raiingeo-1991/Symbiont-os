import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

import symbiont_core as core
from core import constants, recovery_phrase, utils

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_symbiont_core_reexports_the_foundation_names():
    for name in ["now_iso", "unix_time", "parse_iso", "seconds_ago", "human_ago", "canonical_json",
                 "digest", "atomic_write", "clean_input", "clamp", "broadcast_targets"]:
        assert getattr(core, name) is getattr(utils, name), name
    for name in ["WORDLIST", "generate_recovery_phrase", "validate_recovery_phrase",
                 "derive_master_seed", "derive_identity"]:
        assert getattr(core, name) is getattr(recovery_phrase, name), name
    for name in ["SMSA_PERMISSION_MAP", "CORE_VERSION", "ROOT_DIR", "MAX_MEMORY_RESULTS",
                 "DEFAULT_FOOD_BUDGET", "CURRENCY", "DECAY_PER_DAY", "DECAY_MIN_WEIGHT",
                 "RECALL_BOOST", "DEFAULT_LLM_URL", "DEFAULT_LLM_MODEL", "LISTEN_MIN_LENGTH",
                 "LISTEN_DEBOUNCE_SEC", "P2P_UDP_PORT", "P2P_TCP_PORT", "P2P_BROADCAST_INTERVAL",
                 "P2P_PEER_TIMEOUT", "BATTERY_MIN"]:
        assert getattr(core, name) == getattr(constants, name), name


def test_foundation_modules_do_not_import_the_core():
    code = ("import sys; import core.utils, core.constants, core.recovery_phrase; "
            "assert 'symbiont_core' not in sys.modules")
    subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, check=True)


def test_constants_keep_their_values():
    assert constants.CORE_VERSION == "11.0"
    assert constants.CURRENCY == "SYM"
    assert constants.DEFAULT_FOOD_BUDGET == 10.0
    assert (constants.P2P_UDP_PORT, constants.P2P_TCP_PORT) == (50999, 51000)
    assert constants.BATTERY_MIN == 15.0
    assert constants.ROOT_DIR == Path("symbiont_data")
    assert constants.SMSA_PERMISSION_MAP["task_execution"] == "task.execute"
    assert "ambient_listen" not in constants.SMSA_PERMISSION_MAP


def test_canonical_json_and_digest_are_stable():
    value = {"b": 1, "a": "я"}
    assert utils.canonical_json(value) == '{"a":"я","b":1}'
    assert utils.digest(value) == hashlib.sha256('{"a":"я","b":1}'.encode("utf-8")).hexdigest()


def test_time_helpers():
    assert utils.parse_iso("2026-01-02T03:04:05Z").year == 2026
    # invalid input falls back to "now", so the age is (almost) zero
    assert abs(utils.seconds_ago("not a date")) < 1.0
    assert utils.human_ago(5) == "5 сек назад"
    assert utils.human_ago(120) == "2 мин назад"
    assert utils.human_ago(7200) == "2 ч назад"
    assert utils.human_ago(200000) == "2 дн назад"
    assert utils.now_iso().endswith("+00:00")


def test_clean_input_and_clamp():
    assert utils.clean_input("  > > sym> hello ") == "hello"
    assert utils.clean_input("SYM status") == "status"
    assert utils.clean_input("sym") == ""
    assert utils.clamp(5) == 1.0 and utils.clamp(-1) == 0.0 and utils.clamp("0.4") == 0.4


def test_atomic_write_creates_parent_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / "nested" / "state.json"
    utils.atomic_write(target, json.dumps({"ok": True}))
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}
    assert list(target.parent.glob("*.tmp")) == []


def test_recovery_phrase_roundtrip_and_tamper_detection():
    phrase = recovery_phrase.generate_recovery_phrase()
    assert recovery_phrase.validate_recovery_phrase(phrase)
    words = phrase.split()
    words[0] = "tampered" if words[0] != "tampered" else "other"
    assert not recovery_phrase.validate_recovery_phrase(" ".join(words))
    assert not recovery_phrase.validate_recovery_phrase("too short")


def test_identity_derivation_is_deterministic_and_normalized():
    seed_a = recovery_phrase.derive_master_seed("Alpha  Beacon cipher")
    seed_b = recovery_phrase.derive_master_seed("alpha beacon CIPHER")
    assert seed_a == seed_b and len(seed_a) == 32
    identity = recovery_phrase.derive_identity(seed_a)
    assert identity == recovery_phrase.derive_identity(seed_b)
    assert identity["symbiont_id"].startswith("sym-") and len(identity["symbiont_id"]) == 20
    assert identity["public_key"] != identity["secret_key"]


def test_script_entrypoint_works_from_another_directory(tmp_path):
    result = subprocess.run([sys.executable, str(PROJECT_ROOT / "symbiont_core.py"), "--test"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-500:]
