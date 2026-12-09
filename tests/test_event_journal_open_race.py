"""Opening a journal while another process appends must not fork the chain.

Found in Termux: test_event_journal_serializes_writers_across_processes
failed now and then with "EventJournal chain break". The constructor read
the file and took its stat without the process lock, so a writer could slip
in between and the new journal would append on top of a stale last hash.
"""

import threading

from core.event_journal import EventJournal


def test_writer_between_read_and_stat_does_not_fork_chain(tmp_path, monkeypatch):
    path = tmp_path / "events.log"
    EventJournal(path).append("seed", {"i": 0})

    original_read = EventJournal._read_verified_events
    state = {"armed": True}

    def read_then_let_writer_in(self):
        events = original_read(self)
        if state["armed"]:
            state["armed"] = False
            writer = threading.Thread(
                target=lambda: EventJournal(path).append("other.process", {"i": 1}),
            )
            writer.start()
            # Without the shared lock the writer finishes here, before stat.
            writer.join(timeout=0.5)
            state["writer"] = writer
        return events

    monkeypatch.setattr(EventJournal, "_read_verified_events", read_then_let_writer_in)
    journal = EventJournal(path)
    monkeypatch.setattr(EventJournal, "_read_verified_events", original_read)
    state["writer"].join(timeout=5)

    journal.append("this.process", {"i": 2})

    valid, count = EventJournal(path).verify()
    assert valid is True
    assert count == 3
