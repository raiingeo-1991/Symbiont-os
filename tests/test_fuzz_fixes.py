"""Три дыры, найденные перебором сбоев по стыкам, закрыты."""
import json

import pytest

from core.service_rules import ServiceRules
from core.work import WorkIntegrityError
from gateway.telegram_bot import Gateway

from test_blind_spots_closed import probe_findings
from test_gateway import cycle, world

RULES = "state_file->quarantine|service_rules|STATE_FILE_QUARANTINED"
WORK = "state_file->quarantine|work_private|WORK_DATA_CORRUPT"


def test_damaged_rules_are_kept_aside_and_stop_the_service(tmp_path):
    w = world(tmp_path)
    path = w.rules.path
    path.write_text("{испорчено", encoding="utf-8")
    rules = ServiceRules(path, w.journal)
    assert rules.quarantined and not path.exists()
    kept = list(path.parent.glob("service_rules.json.corrupt-*"))
    assert kept and kept[0].read_text(encoding="utf-8") == "{испорчено"
    assert not rules.is_approved() and rules.load_error            # без автономии, как и раньше
    rules.set("payment_instructions", "BLIK 123")                                 # следующая запись
    assert kept[0].read_text(encoding="utf-8") == "{испорчено"      # испорченное не затёрто
    w.rules = rules
    w.desk.rules = rules
    assert RULES in probe_findings(w)


def test_damaged_client_text_is_refused_loudly(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    (work, _), = w.desk.orders()
    path = w.board.private_path(work["work_id"], "input")
    path.write_bytes(b"chuzhoy tekst")
    with pytest.raises(WorkIntegrityError):
        w.board.read_input(work["work_id"])
    assert not path.exists()
    assert list(path.parent.glob("input.corrupt-*"))[0].read_bytes() == b"chuzhoy tekst"
    assert WORK in probe_findings(w)
    events = [json.loads(l)["type"] for l in w.journal.path.read_text(encoding="utf-8").splitlines()]
    assert "work.private_corrupt" in events


def test_intact_data_reads_as_before(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "ka pl\nGamarjoba")
    cycle(w)
    (work, _), = w.desk.orders()
    assert w.board.read_input(work["work_id"]).decode("utf-8") == "Gamarjoba"
    assert WORK not in probe_findings(w)


def test_state_damaged_while_running_is_kept_aside(tmp_path):
    w = world(tmp_path)
    w.tg.message(1, "/help")
    cycle(w)
    w.bot.state_path.write_text("{испорчено на ходу", encoding="utf-8")
    w.tg.message(2, "/help")
    cycle(w)                                                         # следующее сохранение
    kept = list(w.bot.state_path.parent.glob("bot_state.json.corrupt-*"))
    assert kept and kept[0].read_text(encoding="utf-8") == "{испорчено на ходу"
    assert json.loads(w.bot.state_path.read_text(encoding="utf-8"))["salt"] == w.bot.state["salt"]
