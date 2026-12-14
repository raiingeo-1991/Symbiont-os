"""Полигон режимов: полный Сим во всех сочетаниях переключателей и в переходах."""
import contextlib
import io
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import symbiont_core as sc
from pgi.sandbox.modes import FLAGS, judge, main, modes_report


@pytest.fixture(scope="module")
def report():
    return modes_report()


def test_all_combinations_and_transitions_hold_the_laws(report):
    assert report["configs"] == 2 ** len(FLAGS) and report["transitions"] == 2 * len(FLAGS)
    assert report["violations"] == []
    assert report["artifacts"]["shadow"] and report["implies"] == {"witness": ["shadow"]}
    assert report["p2p_started"] is True                          # сеть реально запускалась


def run(env, root):
    saved = dict(os.environ)
    os.environ.update({"SYMBIONT_IMMUNITY_AUTONOMOUS": "0", **env})
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return sc.Symbiont(root=root, show_recovery_phrase=False)
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_witness_not_created_keeps_shadow_and_says_so(tmp_path):
    sym = run({"SYMBIONT_SCA1_SHADOW": "1", "SYMBIONT_SCA1_WITNESS": "1"}, tmp_path / "rt")
    try:
        assert sym.continuity_shadow is not None                   # раньше: Shadow выключался
        assert "missing" in sym.continuity_witness_error
        faults = " ".join(sym.startup_faults() if hasattr(sym, "startup_faults") else [])
        status = sym.status()["continuity"]
        assert status["enabled"] is True and status["witness_error"]
    finally:
        sym.close()


def fake(files=(), status=None, findings=(), memories=1, events=1):
    return {"files": list(files), "status": dict(status or {}), "findings": list(findings), "error": None,
            "leaked_threads": [], "memories": memories, "events": events, "work": {}, "step": "x"}


def all_runs(make):
    import itertools
    names = list(FLAGS)
    return {frozenset(c): make(set(c)) for n in range(len(names) + 1) for c in itertools.combinations(names, n)}


def test_judge_sees_a_module_switching_another_off():
    def make(on):
        enabled = "true" if "shadow" in on and "p2p" not in on else "false"
        return fake(status={"continuity.enabled": enabled, **{f"{n}.x": "1" for n in on}})
    verdict = judge(all_runs(make), [])
    assert any(v["law"] == "M7" and "сеть P2P" in v["text"] for v in verdict["violations"])


def test_judge_sees_an_inert_switch():
    verdict = judge(all_runs(lambda on: fake(status={f"{n}.x": "1" for n in on if n != "smsa"})), [])
    assert verdict["inert"] == ["smsa"]
    assert any(v["law"] == "M6" for v in verdict["violations"])


def test_judge_sees_a_switched_off_module_writing():
    def make(on):
        files = {"continuity/ledger.jsonl"} if "shadow" in on else set()
        if "p2p" in on:
            files.add("continuity/ledger.jsonl")                   # P2P пишет файлы Shadow при выключенном Shadow
        return fake(files=files, status={f"{n}.x": "1" for n in on})
    verdict = judge(all_runs(make), [])
    assert any(v["law"] == "M2" for v in verdict["violations"])


def test_cli(capsys):
    assert main([]) == 0
    assert "Нарушений нет" in capsys.readouterr().out
