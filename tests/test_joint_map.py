"""Карта стыков: кто какие данные пишет и читает — по живому прогону в полигоне."""
import io
import json
import os
from types import SimpleNamespace

from pgi.sandbox.joints import FileTrace, build_map, joint_map, main, normalize


def test_ids_in_names_are_folded():
    assert normalize("gateway/inbox/00000000000000000001-ab12cd.json") == "gateway/inbox/*.json"
    assert normalize("wp/w2a27ad/result") == "wp/*/result"
    assert normalize("gateway/bot_state.json") == "gateway/bot_state.json"
    assert normalize("service_rules.json") == "service_rules.json"


def test_the_map_finds_the_real_joints():
    report = joint_map()
    by = {j["resource"]: j for j in report["joints"]}
    inbox, outbox = by["gateway/inbox/*.json"], by["gateway/outbox/*.json"]
    assert inbox["kind"] == outbox["kind"] == "между компонентами"
    assert inbox["writers"] == ["gateway.telegram_bot"] and "core.service_desk" in inbox["readers"]
    assert outbox["writers"] == ["core.service_desk"] and "gateway.telegram_bot" in outbox["readers"]
    for state in ("work.json", "income.json", "service_rules.json", "gateway/bot_state.json"):
        assert by[state]["kind"] == "через перезапуск", state
    assert not any(r.endswith((".tmp", ".lock")) or r.startswith("sim/") for r in by)


def test_coverage_is_honest():
    report = joint_map()
    by = {j["resource"]: j for j in report["joints"]}
    assert by["gateway/inbox/*.json"]["covered_by"] and by["gateway/bot_state.json"]["covered_by"]
    # Эти стыки полигон пока не ломает — карта обязана это сказать.
    for resource in ("work.json", "income.json", "service_rules.json"):
        assert resource in report["uncovered"]
    assert report["action"] == "NONE"


def test_tracing_is_undone_after_the_run(tmp_path):
    real = io.open, os.replace, os.unlink
    with FileTrace(tmp_path).active():
        (tmp_path / "x").write_text("1")
    assert (io.open, os.replace, os.unlink) == real


def test_access_outside_the_world_is_not_recorded(tmp_path):
    tracer = FileTrace(tmp_path / "world")
    (tmp_path / "world").mkdir()
    with tracer.active():
        (tmp_path / "elsewhere").write_text("1")
    assert tracer.events == []


def test_a_file_only_one_side_touches_is_not_a_crossing_joint():
    joints = build_map([("core.a", "write", "x.json"), ("core.a", "read", "x.json"),
                        ("core.a", "write", "y.json"), ("core.a", "write", "z.json"),
                        ("core.b", "read", "z.json")])
    kinds = {j["resource"]: j["kind"] for j in joints}
    assert kinds == {"x.json": "через перезапуск", "y.json": "только запись", "z.json": "между компонентами"}


def test_cli_and_shell(capsys):
    assert main([]) == 0
    assert "Карта стыков" in capsys.readouterr().out
    main(["--json"])
    assert json.loads(capsys.readouterr().out)["crossing"] >= 8
    from symbiont_core import Shell
    Shell._cmd_pgi_joint_map(SimpleNamespace())
    out = capsys.readouterr().out
    assert "отдельном процессе" in out and "gateway/outbox/*.json" in out
