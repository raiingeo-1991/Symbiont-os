import subprocess
import sys
from pathlib import Path

import symbiont_core as core
from core import event_journal

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_symbiont_core_reexports_event_journal():
    assert core.EventJournal is event_journal.EventJournal


def test_event_journal_module_does_not_import_the_core():
    code = "import sys; import core.event_journal; assert 'symbiont_core' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, check=True)


def test_event_journal_roundtrip_through_the_new_module(tmp_path):
    journal = event_journal.EventJournal(tmp_path / "events.log")
    first = journal.append("test.first", {"value": 1})
    second = journal.append("test.second", {"value": 2})
    events = journal.all_events()
    assert [event["type"] for event in events] == ["test.first", "test.second"]
    assert events[1]["previous"] == events[0]["hash"]
    assert first["hash"] == events[0]["hash"] and second["hash"] == events[1]["hash"]

    reopened = core.EventJournal(tmp_path / "events.log")
    assert [event["type"] for event in reopened.all_events()] == ["test.first", "test.second"]
