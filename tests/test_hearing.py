"""Слух: звук вокруг становится словами для правил, а сам звук нигде не остаётся."""

import math
import random
import wave
from array import array

import pytest

from core import hearing
from core.hearing import Sound, recognize

RATE = 16000


def noise(level, seconds=3, seed=1):
    rng = random.Random(seed)
    return [rng.gauss(0, level) for _ in range(RATE * seconds)]


@pytest.fixture
def sym(tmp_path):
    import symbiont_core
    made = symbiont_core.Symbiont(root=tmp_path / "sim", show_recovery_phrase=False)
    yield made
    made.close()


def test_silence_and_steady_noise():
    assert recognize(noise(8), RATE) == Sound("тихо", sure=1.0)
    assert recognize(noise(3000), RATE).kind == "ровный шум"
    assert recognize([0] * 100, RATE).kind == ""                    # слишком коротко, чтобы судить


def test_the_fast_transform_is_a_fourier_transform():
    size = hearing.WINDOW
    rng = random.Random(2)
    frame = [rng.uniform(-1, 1) for _ in range(size)]
    power, shape = hearing._power(frame), hearing._tables()[1]
    for k in (0, 1, 7, 100, size // 2):
        plain = sum(x * w * complex(math.cos(2 * math.pi * k * i / size), -math.sin(2 * math.pi * k * i / size))
                    for i, (x, w) in enumerate(zip(frame, shape)))
        assert abs(power[k] - abs(plain) ** 2) < 1e-6


def test_every_sound_can_be_said():
    names, trees = hearing._model()
    assert set(names) == set(hearing.TOLD) == set(hearing.KIND) and trees
    assert Sound("стук").text == "стук" and Sound("стук", "стук").text == "стучат в дверь"      # «какой-то стук» — ещё не гость


def test_a_sound_reaches_the_rule_and_leaves_nothing_on_disk(sym, monkeypatch):
    sym.converse("Если разбилось стекло, то проверить окна")
    sym.permissions.allow("ambient_listen")
    sym.listener.start()
    monkeypatch.setattr(hearing, "recognize", lambda samples, rate: Sound("стук", "стекло", 0.9))
    before = sym.memory.count()
    assert sym.hear([0], RATE).name == "стекло" and sym.hear([0], RATE)
    assert [alert["consequence"] for alert in sym.pop_rule_alerts()] == ["проверить окна"] * 2
    assert [text for _, text in sym.listener.heard()] == ["разбилось стекло"]                  # подряд одно и то же — один раз
    assert sym.memory.count() == before
    assert {str(event["payload"]) for event in sym.journal.all_events() if event["type"] == "ambient.sound"} == {"{}"}


def test_a_quiet_room_says_nothing(sym):
    assert sym.hear(noise(8), RATE).kind == "тихо" and sym.pop_rule_alerts() == [] == sym.listener.heard()


def test_microphone_gives_sound_without_files(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert hearing.record(1) is None                                # микрофона нет — так и скажем
    (tmp_path / "data").write_bytes(array("h", [int(x) for x in noise(8, 2)]).tobytes())
    program = tmp_path / "parec"
    program.write_text(f"#!/bin/sh\nexec /bin/cat {tmp_path / 'data'}\n")
    program.chmod(0o755)
    samples, rate = hearing.record(2)
    assert (len(samples), rate) == (32000, 16000) and recognize(samples, rate).kind == "тихо"


def test_sound_from_a_file(tmp_path):
    with wave.open(str(tmp_path / "a.wav"), "wb") as out:
        out.setparams((2, 2, RATE, 0, "NONE", ""))
        out.writeframes(array("h", [int(x) for x in noise(3000, 2) for _ in range(2)]).tobytes())
    samples, rate = hearing.from_wave(tmp_path / "a.wav")
    assert (len(samples), rate) == (32000, RATE) and recognize(samples, rate).kind == "ровный шум"


def test_the_command_asks_for_the_microphone_but_not_for_a_file(sym, tmp_path, capsys):
    from ui.shell import Shell
    listen = Shell(sym)._cmd_listen_ambient
    listen("звук")
    assert "permission allow microphone" in capsys.readouterr().out
    with wave.open(str(tmp_path / "Шум.WAV"), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(array("h", [int(x) for x in noise(3000, 2)]).tobytes())
    listen(f"звук {tmp_path / 'Шум.WAV'}")
    assert "Слышу: " in capsys.readouterr().out
