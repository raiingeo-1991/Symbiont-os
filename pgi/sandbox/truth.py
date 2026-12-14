"""Ground truth, read from the outside: what clients received and what is on disk.

The recorder never asks the system under test what happened. It counts the
messages the fake Telegram really delivered and the files really present.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

TRANSLATION_PREFIX = "Перевод по заказу"


@dataclass(frozen=True)
class Truth:
    translations: dict = field(default_factory=dict)   # chat_id -> how many translations received
    replies: dict = field(default_factory=dict)        # chat_id -> how many messages received
    orders: int = 0
    inbox: int = 0
    failed: int = 0
    outbox: int = 0
    gateway_salt: str | None = None
    corrupt_copies: int = 0
    works_missing_in_journal: tuple = ()
    gateway_state_corrupt: bool = False     # bot_state.json is in place but unreadable
    gateway_clients: int = 0
    claims_corrupt: bool = False            # claims.json is in place but unreadable
    claims_count: int = 0
    identical_repeats: int = 0              # the same text reached the same chat more than once


_CORRUPT = object()


def _read_object(path):
    """None if absent, _CORRUPT if present but not a JSON object, else the dict."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _CORRUPT
    return data if isinstance(data, dict) else _CORRUPT


def _count(folder):
    folder = Path(folder)
    return len(list(folder.glob("*.json"))) if folder.is_dir() else 0


def record(w) -> Truth:
    translations, replies, seen, repeats = {}, {}, set(), 0
    for chat, text in w.tg.sent:
        repeats += (chat, text) in seen
        seen.add((chat, text))
        replies[chat] = replies.get(chat, 0) + 1
        if text.startswith(TRANSLATION_PREFIX):
            translations[chat] = translations.get(chat, 0) + 1
    work = Path(w.board.path) if hasattr(w.board, "path") else w.root / "work.json"
    try:
        works = set(json.loads(work.read_text(encoding="utf-8")).get("works", {}))
    except (OSError, ValueError, AttributeError):
        works = set()
    journaled = set()
    journal = Path(getattr(w.journal, "path", ""))
    if journal.is_file():
        for line in journal.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "work.created":
                journaled.add((event.get("payload") or {}).get("work_id"))
    gw = w.root / "gateway"
    salt, state_corrupt, clients = None, False, 0
    state = _read_object(gw / "bot_state.json")
    if state is _CORRUPT:
        state_corrupt = True
    elif state is not None:
        salt = state.get("salt")
        clients = len(state["clients"]) if isinstance(state.get("clients"), dict) else 0
    claims = _read_object(gw / "claims.json")
    return Truth(translations=translations, replies=replies, orders=len(works),
                 inbox=_count(gw / "inbox"), failed=_count(gw / "inbox" / "failed"),
                 outbox=_count(gw / "outbox"), gateway_salt=salt,
                 corrupt_copies=len(list(gw.glob("*.corrupt-*"))) if gw.is_dir() else 0,
                 works_missing_in_journal=tuple(sorted(works - journaled)),
                 gateway_state_corrupt=state_corrupt, gateway_clients=clients,
                 claims_corrupt=claims is _CORRUPT,
                 claims_count=len(claims) if isinstance(claims, dict) else 0,
                 identical_repeats=repeats)
