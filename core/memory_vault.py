"""MemoryVault: canonical long-term memory (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

from core import word_forms
from core.asking import news
from core.constants import (
    DECAY_MIN_WEIGHT, DECAY_PER_DAY, MAX_MEMORY_RESULTS, RECALL_BOOST, RECALL_LIMIT,
)
from core.memory_record import SHOWN, MemoryRecord
from core.utils import human_ago, now_iso, seconds_ago, whole_text


def _is_moment(text):
    try:
        return bool(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return False


ABOUT_AT_ONCE = 40      # предметов в одном вопросе: больше бывает только в случайно вставленном тексте


def _read_latin(text):
    """Русское чтение того, что сказано латиницей, или пусто."""
    heard = word_forms.from_latin(text)
    return heard if heard != text else ""


class MemoryVault:
    TRUSTED_SOURCES = frozenset({
        "human", "owner", "symbiont", "internal", "reflection", "night_worker", SHOWN,
    })
    FORGET = "forget-"                  # расписка в journal_outbox: эту запись владелец забыл

    def __init__(self, path, journal):
        self.path = path; self.journal = journal; self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._outbox_needs_reconcile = True
        self._record_listeners = []
        self._link_listeners = []
        self._excluded_memory_ids_provider = None
        self.last_record_listener_errors = []
        self.last_link_listener_errors = []
        self._thoughts = None                   # {номер записи: мысль целиком}, читается при первой нужде
        self._initialize()

    def pending_memory_ids(self):
        """Return durable owner-review IDs, independent of integrity enrollment."""
        with self.lock:
            rows = self.db.execute(
                "SELECT memory_id FROM memory_review WHERE status = 'pending' ORDER BY created_at, memory_id"
            ).fetchall()
        return [str(row["memory_id"]) for row in rows]

    def confirm_pending_memory(self, memory_id):
        """Record the owner's approval without rewriting the immutable memory."""
        memory_id = str(memory_id)
        with self.lock:
            row = self.db.execute(
                "SELECT status FROM memory_review WHERE memory_id = ?", (memory_id,)
            ).fetchone()
            if row is None or row["status"] != "pending":
                raise ValueError(f"Memory {memory_id} is not waiting for owner confirmation")
            self.db.execute(
                "UPDATE memory_review SET status = 'accepted', updated_at = ? WHERE memory_id = ?",
                (now_iso(), memory_id),
            )
            self.db.commit()
        return True

    def set_excluded_memory_ids_provider(self, callback):
        """Set a read-time trust filter without changing canonical stored records."""
        if callback is not None and not callable(callback):
            raise TypeError("excluded memory IDs provider must be callable")
        with self.lock:
            self._excluded_memory_ids_provider = callback

    def excluded_memory_ids(self):
        with self.lock:
            provider = self._excluded_memory_ids_provider
        if provider is None:
            return set()
        try:
            return {str(value) for value in provider()}
        except Exception:
            # A failed trust lookup must not expose unconfirmed records.
            return {"*"}

    def is_visible(self, memory_id):
        excluded = self.excluded_memory_ids()
        return "*" not in excluded and str(memory_id) not in excluded

    def visible_memories(self, limit=None):
        """Return records eligible for cognition; raw all_memories stays canonical."""
        excluded = self.excluded_memory_ids()
        records = self.all_memories(limit=None if limit is None else max(1, int(limit)) + len(excluded))
        if "*" in excluded:
            return []
        visible = [record for record in records if record.memory_id not in excluded]
        return visible if limit is None else visible[:max(1, int(limit))]

    def add_record_listener(self, callback):
        """Subscribe to committed canonical records; observers cannot veto writes."""
        if not callable(callback):
            raise TypeError("record listener must be callable")
        with self.lock:
            if callback not in self._record_listeners:
                self._record_listeners.append(callback)
        return callback

    def remove_record_listener(self, callback):
        with self.lock:
            try:
                self._record_listeners.remove(callback)
                return True
            except ValueError:
                return False

    def _notify_record_listeners(self, memory_id):
        record = self.get_by_id(memory_id)
        if record is None:
            return
        with self.lock:
            listeners = tuple(self._record_listeners)
        errors = []
        for callback in listeners:
            try:
                callback(record)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
        self.last_record_listener_errors = errors

    def add_link_listener(self, callback):
        """Subscribe to committed Vault links; observers cannot veto writes."""
        if not callable(callback):
            raise TypeError("link listener must be callable")
        with self.lock:
            if callback not in self._link_listeners:
                self._link_listeners.append(callback)
        return callback

    def remove_link_listener(self, callback):
        with self.lock:
            try:
                self._link_listeners.remove(callback)
                return True
            except ValueError:
                return False

    def _notify_link_listeners(self, from_id, to_id, kind):
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM links WHERE from_id = ? AND to_id = ? AND kind = ?",
                (from_id, to_id, kind),
            ).fetchone()
            listeners = tuple(self._link_listeners)
        if row is None:
            return
        link = dict(row)
        errors = []
        for callback in listeners:
            try:
                callback(link)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
        self.last_link_listener_errors = errors

    def _initialize(self):
        with self.lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY, text TEXT NOT NULL, kind TEXT NOT NULL,
                    importance INTEGER NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, source TEXT NOT NULL, project TEXT,
                    tags TEXT NOT NULL, metadata TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_m_kind ON memories(kind);
                CREATE INDEX IF NOT EXISTS idx_m_imp ON memories(importance);
                CREATE INDEX IF NOT EXISTS idx_m_created ON memories(created_at);
                CREATE TABLE IF NOT EXISTS links (
                    from_id TEXT NOT NULL, to_id TEXT NOT NULL, kind TEXT NOT NULL,
                    strength REAL NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY (from_id, to_id, kind)
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    message_id TEXT PRIMARY KEY, role TEXT NOT NULL,
                    text TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS night_reports (
                    report_id TEXT PRIMARY KEY, report_date TEXT NOT NULL,
                    text TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ambient_log (
                    ambient_id TEXT PRIMARY KEY, text TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS journal_outbox (
                    outbox_id TEXT PRIMARY KEY, event_type TEXT NOT NULL,
                    payload TEXT NOT NULL, created_at TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS memory_review (
                    memory_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL CHECK(status IN ('pending', 'accepted')),
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            """)
            self.db.commit(); self._migrate()

    def _fts5_available(self):
        """Return True when the bundled SQLite supports FTS5."""
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.symbiont_fts5_probe USING fts5(x)")
            self.db.execute("DROP TABLE IF EXISTS temp.symbiont_fts5_probe")
            return True
        except Exception:
            return False

    def _fts_rebuild(self):
        """Rebuild the FTS index from the canonical memories table."""
        if not self.fts_available:
            return
        self.db.execute("DELETE FROM memory_fts")
        self.db.execute(
            "INSERT INTO memory_fts(memory_id, text, kind, project, tags, metadata) "
            "SELECT m.memory_id, text, kind, COALESCE(project, ''), tags || ' ' || COALESCE(whole, ''), metadata "
            "FROM memories m LEFT JOIN thoughts t ON t.memory_id = m.memory_id"
        )

    def _read_old_latin(self):
        """«Mashina ne zavoditsya», сказанное раньше, чем Сим научился читать латиницу: один раз, пока таблицы понятого нет."""
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'thoughts'").fetchone() is None:
            self.db.execute("CREATE TABLE thoughts (memory_id TEXT PRIMARY KEY, whole TEXT NOT NULL, origin TEXT NOT NULL)")
            rows = self.db.execute("SELECT memory_id, text FROM memories WHERE source = 'human' AND text GLOB '*[a-z]*' "
                                   "AND NOT text GLOB '*[а-яА-Я]*'").fetchall()
            read = [(row["memory_id"], whole) for row in rows if (whole := _read_latin(row["text"]))]
            self.db.executemany("INSERT INTO thoughts (memory_id, whole, origin) VALUES (?, ?, '')", read)
            return bool(read)
        return False

    def _migrate(self):
        with self.lock:
            try: cols = {r["name"] for r in self.db.execute("PRAGMA table_info(memories)").fetchall()}
            except Exception: cols = set()
            if "recall_count" not in cols:
                try: self.db.execute("ALTER TABLE memories ADD COLUMN recall_count INTEGER NOT NULL DEFAULT 0")
                except Exception: pass
            if "last_recall" not in cols:
                try: self.db.execute("ALTER TABLE memories ADD COLUMN last_recall TEXT")
                except Exception: pass

            read_again = self._read_old_latin()
            self.fts_available = self._fts5_available()
            if self.fts_available:
                try:
                    self.db.execute(
                        "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
                        "memory_id UNINDEXED, text, kind, project, tags, metadata, "
                        "tokenize='unicode61 remove_diacritics 2'"
                        ")"
                    )
                    memory_count = int(self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
                    fts_count = int(self.db.execute("SELECT COUNT(*) FROM memory_fts").fetchone()[0])
                    if read_again or memory_count != fts_count:
                        self._fts_rebuild()
                except Exception:
                    self.fts_available = False
            self.db.commit()
        self._flush_journal_outbox()

    def _flush_journal_outbox(self, reconcile=False):
        """Deliver committed memory events; scan history only during recovery."""
        self.last_outbox_error = None
        with self.lock:
            pending = self.db.execute(
                "SELECT outbox_id, event_type, payload FROM journal_outbox "
                "WHERE delivered = 0 ORDER BY created_at, outbox_id"
            ).fetchall()
        if not pending:
            self._outbox_needs_reconcile = False
            return
        try:
            delivered = set()       # (событие, запись): одну запись и создают, и забывают
            if reconcile or self._outbox_needs_reconcile:
                valid, _ = self.journal.verify()
                if not valid:
                    raise ValueError("EventJournal integrity check failed")
                delivered = {
                    (event["type"], str(event["payload"].get("memory_id")))
                    for event in self.journal.all_events()
                    if event.get("type") in ("memory.created", "memory.forgotten")
                    and isinstance(event.get("payload"), dict)
                }
            with self.lock:
                for row in pending:
                    payload = json.loads(row["payload"])
                    receipt = (row["event_type"], str(payload.get("memory_id", "")))
                    if receipt not in delivered:
                        self.journal.append(row["event_type"], payload)
                        delivered.add(receipt)
                    self.db.execute(
                        "UPDATE journal_outbox SET delivered = 1 WHERE outbox_id = ?",
                        (row["outbox_id"],),
                    )
                self.db.commit()
            self._outbox_needs_reconcile = False
        except Exception as exc:
            self._outbox_needs_reconcile = True
            with self.lock:
                self.db.rollback()              # начатая и брошенная запись не дала бы запомнить следующее
            self.last_outbox_error = f"{type(exc).__name__}: {exc}"

    def journal_outbox_status(self):
        with self.lock:
            row = self.db.execute(
                "SELECT COUNT(*) AS pending FROM journal_outbox WHERE delivered = 0"
            ).fetchone()
        return {"pending": int(row["pending"]), "last_error": self.last_outbox_error}

    # The owner's rules are standing decisions, not experiences: they do not fade.
    # Принципы и предпочтения владельца, как и его правила, не угасают.
    NO_DECAY_KINDS = frozenset({"rule", "principle", "preference"})

    def _decay(self, row):
        # Вспоминания прибавляют вес, но не без конца: иначе через месяц разговоров
        # несколько частых записей перевесили бы любое точное совпадение.
        try: imp = float(row["importance"]); rc = min(float(row["recall_count"] or 0) * RECALL_BOOST, RECALL_LIMIT)
        except Exception: imp = float(row["importance"]); rc = 0.0
        try:
            if str(row["kind"]).lower() in self.NO_DECAY_KINDS:
                return max(0.0, imp + rc)
        except (IndexError, KeyError):
            pass
        age = seconds_ago(row["created_at"]) / 86400.0
        return max(0.0, imp + rc - age * DECAY_PER_DAY)

    def remember(self, text, kind="general", importance=5, project=None,
                 tags=None, source="internal", metadata=None, whole="", origin=""):
        """whole — мысль целиком, если сказано куском; origin — записи, без которых её не понять."""
        text = whole_text(text or "")
        if not text.strip(): raise ValueError("Пустая память")
        importance = max(1, min(10, int(importance)))
        mem_id = "mem-" + uuid.uuid4().hex; ts = now_iso()
        whole = whole or (_read_latin(text) if source in ("human", "mic") else "")
        tags_json = json.dumps(list(tags or []), ensure_ascii=False)
        metadata_json = json.dumps(dict(metadata or {}), ensure_ascii=False)
        with self.lock:
            try:
                self.db.execute("BEGIN")
                self.db.execute(
                    "INSERT INTO memories (memory_id, text, kind, importance, created_at, updated_at, source, project, tags, metadata, recall_count) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                    (mem_id, text.strip(), kind, importance, ts, ts, source, project, tags_json, metadata_json))
                if self.fts_available:
                    self.db.execute(
                        "INSERT INTO memory_fts(memory_id, text, kind, project, tags, metadata) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (mem_id, text.strip(), kind, project or "", f"{tags_json} {whole}".strip(), metadata_json))
                if whole:
                    self.db.execute("INSERT INTO thoughts (memory_id, whole, origin) VALUES (?, ?, ?)", (mem_id, whole, str(origin)))
                    self._wholes()[mem_id] = whole
                event_payload = {
                    "memory_id": mem_id, "kind": kind, "importance": importance
                }
                self.db.execute(
                    "INSERT INTO journal_outbox "
                    "(outbox_id, event_type, payload, created_at, delivered) "
                    "VALUES (?, ?, ?, ?, 0)",
                    (mem_id, "memory.created", json.dumps(event_payload, ensure_ascii=False), ts),
                )
                if source not in self.TRUSTED_SOURCES:
                    self.db.execute(
                        "INSERT INTO memory_review (memory_id, status, source, created_at, updated_at) "
                        "VALUES (?, 'pending', ?, ?, ?)",
                        (mem_id, str(source), ts, ts),
                    )
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        self._flush_journal_outbox()
        self._notify_record_listeners(mem_id)
        return mem_id

    def import_record(self, record, *, pending=True):
        """Import one canonical memory while preserving its identity and fields.

        Returns ``inserted``, ``already_exists``, ``conflict`` or ``forgotten``
        (the owner asked to forget it: a copy elsewhere does not bring it back). Recall
        counters are local usage statistics and are not part of conflict
        identity; all other persisted memory fields must match on a retry.
        """
        if isinstance(record, MemoryRecord):
            data = record.export()
        elif isinstance(record, dict):
            data = dict(record)
        else:
            raise TypeError("record must be MemoryRecord or dict")

        required = ("memory_id", "text", "kind", "importance", "created_at", "updated_at", "source")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError("Missing memory fields: " + ", ".join(missing))

        memory_id = data["memory_id"]
        text_value = data["text"]
        kind = data["kind"]
        source = data["source"]
        importance = data["importance"]
        created_at = data["created_at"]
        updated_at = data["updated_at"]
        project = data.get("project")
        tags = data.get("tags", [])
        metadata = data.get("metadata", {})
        recall_count = data.get("recall_count", 0)
        last_recall = data.get("last_recall")

        if not isinstance(memory_id, str) or not memory_id.strip():
            raise ValueError("Invalid memory_id")
        if not isinstance(text_value, str) or not text_value.strip():
            raise ValueError("Invalid memory text")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("Invalid memory kind")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Invalid memory source")
        if isinstance(importance, bool) or not isinstance(importance, int) or not 1 <= importance <= 10:
            raise ValueError("Invalid memory importance")
        if not isinstance(created_at, str) or not created_at.strip():
            raise ValueError("Invalid created_at")
        if not isinstance(updated_at, str) or not updated_at.strip():
            raise ValueError("Invalid updated_at")
        if project is not None and not isinstance(project, str):
            raise ValueError("Invalid memory project")
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise ValueError("Invalid memory tags")
        if not isinstance(metadata, dict):
            raise ValueError("Invalid memory metadata")
        if isinstance(recall_count, bool) or not isinstance(recall_count, int) or recall_count < 0:
            raise ValueError("Invalid recall_count")
        if last_recall is not None and not isinstance(last_recall, str):
            raise ValueError("Invalid last_recall")
        if not all(map(_is_moment, (created_at, updated_at, *([last_recall] if last_recall else [])))):
            raise ValueError("Invalid memory date")     # «ааа» вместо даты навсегда стало бы самым новым
        if max(map(len, (memory_id, kind, source, project or ""))) > 500:
            raise ValueError("Memory field is too long")

        tags_json = json.dumps(tags, ensure_ascii=False, sort_keys=True)
        metadata_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        values = (
            memory_id, text_value, kind, importance, created_at,
            updated_at, source, project, tags_json, metadata_json,
        )

        with self.lock:
            try:
                self.db.execute("BEGIN")
                if self.db.execute("SELECT 1 FROM journal_outbox WHERE outbox_id = ?",
                                   (self.FORGET + memory_id,)).fetchone():
                    self.db.commit()
                    return {"status": "forgotten", "memory_id": memory_id}
                existing = self.db.execute(
                    "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
                ).fetchone()
                if existing is not None:
                    existing_values = (
                        existing["memory_id"], existing["text"], existing["kind"],
                        int(existing["importance"]), existing["created_at"],
                        existing["updated_at"], existing["source"], existing["project"],
                        json.dumps(json.loads(existing["tags"]), ensure_ascii=False, sort_keys=True),
                        json.dumps(json.loads(existing["metadata"]), ensure_ascii=False, sort_keys=True),
                    )
                    self.db.commit()
                    return {"status": "already_exists" if existing_values == values else "conflict",
                            "memory_id": memory_id}

                self.db.execute(
                    "INSERT INTO memories (memory_id, text, kind, importance, created_at, updated_at, source, project, tags, metadata, recall_count, last_recall) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values + (recall_count, last_recall),
                )
                if self.fts_available:
                    self.db.execute(
                        "INSERT INTO memory_fts(memory_id, text, kind, project, tags, metadata) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (memory_id, text_value, kind, project or "", tags_json, metadata_json),
                    )
                event_payload = {"memory_id": memory_id, "kind": kind, "importance": importance}
                imported_at = now_iso()
                self.db.execute(
                    "INSERT INTO journal_outbox (outbox_id, event_type, payload, created_at, delivered) "
                    "VALUES (?, ?, ?, ?, 0)",
                    ("memory-import-" + uuid.uuid4().hex, "memory.created",
                     json.dumps(event_payload, ensure_ascii=False), imported_at),
                )
                if pending:
                    self.db.execute(
                        "INSERT INTO memory_review (memory_id, status, source, created_at, updated_at) "
                        "VALUES (?, 'pending', ?, ?, ?)",
                        (memory_id, source, imported_at, imported_at),
                    )
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

        self._flush_journal_outbox()
        self._notify_record_listeners(memory_id)
        return {"status": "inserted", "memory_id": memory_id}

    def get_by_id(self, memory_id):
        """Return one canonical memory without changing recall statistics."""
        if not memory_id:
            return None
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM memories WHERE memory_id = ?",
                (str(memory_id),),
            ).fetchone()
        return self._to_record(row) if row is not None else None

    def with_echoes(self, memory_ids):
        """Эти записи и их отголоски: ответ Сима на них, его цитаты и копии ночного разбора."""
        flat = lambda text: " ".join(str(text or "").split())
        with self.lock:
            told = [self._to_record(row) for memory_id in dict.fromkeys(map(str, memory_ids)) for row in
                    self.db.execute("SELECT * FROM memories WHERE memory_id = ?", (memory_id,)).fetchall()]
            own = [self._to_record(row) for row in self.db.execute(
                "SELECT * FROM memories WHERE source IN ('symbiont', 'night_worker')").fetchall()] if told else []
            replies = {row["to_id"] for record in told for row in self.db.execute(
                "SELECT to_id FROM links WHERE from_id = ? AND kind = 'reply'", (record.memory_id,)).fetchall()}
        copies = {flat(record.text[:150].lstrip("• ")) for record in told}
        quotes = []
        for record in told:
            text = flat(record.text).rstrip(" .,!?;:…")
            # Длинную запись Сим цитирует не целиком, короткую — до закрывающей кавычки.
            quotes.append(re.escape("«" + text[:100]) + ("" if len(text) > 100 else r"[ .,!?;:…]*»"))
            quotes += [re.escape("(то есть: " + flat(row["whole"])[:100]) for row in self._thoughts_from(record.memory_id)]
        quoted = re.compile("|".join(quotes)) if quotes else None
        echoes = [record for record in own if record.memory_id in replies
                  or (quoted.search(flat(record.text)) if record.source == "symbiont" else flat(record.text) in copies)]
        return list({record.memory_id: record for record in told + echoes}.values())

    def forget(self, memory_ids):
        """Удалить записи; каждое удаление — событие в журнале (Закон, ст. 8). Возвращает удалённое.

        Решает только владелец, поэтому снаружи сюда ведёт Symbiont.forget_memories. Запись не
        меняется (ст. 5), а уходит целиком: из памяти, поиска и связей. Журнал разговора остаётся:
        из него Сим учит слова владельца.
        """
        gone = []
        with self.lock:
            try:
                self.db.execute("BEGIN")
                for memory_id in dict.fromkeys(map(str, memory_ids)):
                    row = self.db.execute("SELECT * FROM memories WHERE memory_id = ?", (memory_id,)).fetchone()
                    if row is None:
                        continue
                    self.db.execute("DELETE FROM memories WHERE memory_id = ?", (memory_id,))
                    if self.fts_available:
                        self.db.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
                    self._lose_thoughts(memory_id)
                    self.db.execute("DELETE FROM links WHERE from_id = ? OR to_id = ?", (memory_id, memory_id))
                    self.db.execute("DELETE FROM memory_review WHERE memory_id = ?", (memory_id,))
                    self.db.execute(
                        "INSERT OR REPLACE INTO journal_outbox (outbox_id, event_type, payload, created_at, delivered) "
                        "VALUES (?, 'memory.forgotten', ?, ?, 0)",
                        (self.FORGET + memory_id,
                         json.dumps({"memory_id": memory_id, "kind": row["kind"]}, ensure_ascii=False), now_iso()))
                    gone.append(self._to_record(row))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        self._flush_journal_outbox()
        return gone

    def _wholes(self):
        """{номер записи: мысль целиком}."""
        if self._thoughts is None:
            self._thoughts = {row["memory_id"]: row["whole"] for row in self.db.execute("SELECT memory_id, whole FROM thoughts")}
        return self._thoughts

    def _thoughts_from(self, memory_id):
        """Мысли, которые без этой записи не понять."""
        return self.db.execute("SELECT t.memory_id, whole, tags, text FROM thoughts t LEFT JOIN memories m ON m.memory_id = t.memory_id "
                               "WHERE instr(origin, ?) OR t.memory_id = ?", (memory_id, memory_id)).fetchall()

    def understood_from(self, memory_ids):
        """Номера записей, понятых из этих."""
        with self.lock:
            return sorted({row["memory_id"] for number in memory_ids for row in self._thoughts_from(str(number))} - set(memory_ids))

    def _lose_thoughts(self, memory_id):
        """Забыли «Марина заболела» — «ей лучше» остаётся, но что это о Марине, Сим больше не знает."""
        for row in self._thoughts_from(memory_id):
            plain = _read_latin(row["text"] or "")
            self.db.execute("DELETE FROM thoughts WHERE memory_id = ?", (row["memory_id"],))
            if plain:
                self.db.execute("INSERT INTO thoughts (memory_id, whole, origin) VALUES (?, ?, '')", (row["memory_id"], plain))
            if self.fts_available:
                self.db.execute("UPDATE memory_fts SET tags = ? WHERE memory_id = ?",
                                (f"{row['tags'] or '[]'} {plain}".strip(), row["memory_id"]))
        self._thoughts = None

    def forgotten_ids(self):
        """Номера записей, которые владелец забыл."""
        with self.lock:
            rows = self.db.execute(
                "SELECT outbox_id FROM journal_outbox WHERE event_type = 'memory.forgotten'").fetchall()
        return {row["outbox_id"][len(self.FORGET):] for row in rows}

    def mark_recall(self, memory_id):
        with self.lock:
            try:
                with self.db:
                    self.db.execute("UPDATE memories SET recall_count = recall_count + 1, last_recall = ? WHERE memory_id = ?",
                                    (now_iso(), memory_id))
            except Exception: pass

    def link(self, from_id, to_id, kind, strength):
        with self.lock, self.db:
            # Memory integrity: a link may only join two existing canonical records.
            missing = [
                str(memory_id) for memory_id in (from_id, to_id)
                if self.db.execute(
                    "SELECT 1 FROM memories WHERE memory_id = ?", (str(memory_id),)
                ).fetchone() is None
            ]
            if missing:
                raise ValueError(
                    "link rejected: unknown memory_id " + ", ".join(missing)
                )
            self.db.execute("INSERT OR REPLACE INTO links (from_id, to_id, kind, strength, created_at) VALUES (?, ?, ?, ?, ?)",
                            (from_id, to_id, kind, float(strength), now_iso()))
        self._notify_link_listeners(from_id, to_id, kind)

    def links_of(self, mem_id):
        with self.lock:
            rows = self.db.execute("SELECT * FROM links WHERE from_id = ? OR to_id = ?", (mem_id, mem_id)).fetchall()
        return [dict(r) for r in rows]

    def _fts_query(self, query):
        # FTS5 MATCH is deliberately built from simple prefix tokens so normal
        # conversational text does not accidentally become FTS syntax.
        tokens = re.findall(r"[\w\u0400-\u04ff]{2,}", str(query).lower(), flags=re.UNICODE)
        terms = []
        for token in tokens[:12]:
            # Индекс различает «ё» и «е», а люди пишут и так и так: ищем оба написания.
            spellings = dict.fromkeys((token, token.replace("ё", "е")))
            stems = [self._search_stem(spelling) for spelling in spellings]
            terms.extend(f'"{stem}"*' for stem in stems)
            # Формы того же слова ищем и целиком. Основа «работ» находит и «работаю», и
            # «на работе», а точная форма поднимает нужное; «ребенок» находит «дети».
            terms.extend(f'"{form}"' for form in (*spellings, *word_forms.forms_of(token)))
        return " OR ".join(dict.fromkeys(terms))

    @staticmethod
    def _search_stem(token):
        """CD-10: основа слова для поиска — «кормом» ищет «корм*», «птичнике» — «птични*».

        Как в SCE (_stem): отрезать окончание, но не короче четырёх букв.
        """
        if len(token) < 5 or not token.isalpha():
            return token
        return token[:max(4, len(token) - 2)]

    def _ranking_boost(self, row, exact_query=""):
        kind = str(row["kind"] or "").lower()
        boost = 0.0
        if kind == "principle": boost += 4.0
        elif kind == "preference": boost += 2.5
        elif kind == "open_loop": boost += 3.0
        if exact_query and exact_query.lower() in str(row["text"]).lower():
            boost += 5.0
        # A recently recalled memory is more useful, but this stays below the
        # semantic-kind boosts so identity/open-loop memories remain visible.
        boost += min(float(row["recall_count"] or 0) * RECALL_BOOST, RECALL_LIMIT)
        return boost

    def search(self, query, limit=MAX_MEMORY_RESULTS, min_weight=DECAY_MIN_WEIGHT, mark=True,
               exclude_sources=(), exclude_questions=False, also=()):
        """Поиск. mark=False — только чтение: без отметки «вспоминалось» (для предпросмотров).

        Угасание меняет только порядок: запись, совпавшая со словами запроса, находится
        всегда, сколько бы ей ни было лет. min_weight отсекает лишь важные записи,
        добавленные без совпадения. exclude_sources — источники, которые не нужны.
        exclude_questions — без прежних вопросов и просьб владельца: «когда отпуск?» похоже на новый
        вопрос больше, чем сам ответ, и за год такие записи занимают все места. Если вместе с вопросом
        что-то рассказано («приехал Марек, что приготовить?»), запись остаётся.
        also — ещё слова для поиска: «Ольга», когда спросили про жену.

        Записи, которые подошли к вопросу хотя бы вполовину так же хорошо, как лучшая,
        идут раньше остальных, и только они отмечаются как вспомненные. Важная, но
        посторонняя запись может попасть в конец списка, но тяжелее от этого не станет.
        """
        skip_sources = {str(source) for source in exclude_sources}

        def unwanted(row):
            return ((skip_sources and str(row["source"] or "") in skip_sources)
                    or (exclude_questions and not news(row["text"])))

        fts_query = self._fts_query(" ".join((str(query), *also)))
        excluded = self.excluded_memory_ids()
        excluded_count = len(excluded)

        with self.lock:
            if self.fts_available and fts_query:
                rows = self.db.execute(
                    "SELECT m.*, bm25(memory_fts, 0.0, 6.0, 2.5, 1.5, 0.5) AS fts_score "
                    "FROM memory_fts JOIN memories m ON m.memory_id = memory_fts.memory_id "
                    "WHERE memory_fts MATCH ? ORDER BY fts_score LIMIT ?",
                    (fts_query, 500 + excluded_count),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM memories "
                    "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (500 + excluded_count,)
                ).fetchall()

        scored = []

        if self.fts_available and fts_query:
            # FTS remains the primary lexical retrieval path.
            rows = [row for row in rows if not unwanted(row)]
            candidate_rows = {row["memory_id"]: row for row in rows}

            # Persistent fallback candidates are added even when FTS returned
            # something. This prevents a weak lexical hit from hiding a highly
            # important memory whose wording differs from the query.
            with self.lock:
                fallback_rows = self.db.execute(
                    "SELECT * FROM memories "
                    "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (80 + excluded_count,)
                ).fetchall()

            for row in fallback_rows:
                candidate_rows.setdefault(row["memory_id"], row)

            # bm25 is negative and its scale depends on the size of the memory, so
            # it is compared with the best hit of this very search: 10 for the
            # best match, proportionally less for weaker ones.
            best_bm25 = max((-float(row["fts_score"] or 0.0) for row in rows), default=0.0)

            for row in candidate_rows.values():
                if "*" in excluded or row["memory_id"] in excluded:
                    continue
                if unwanted(row):
                    continue
                w = self._decay(row)
                matched = "fts_score" in row.keys()
                if not matched and w < min_weight:
                    continue

                raw_bm25 = float(row["fts_score"] or 0.0) if "fts_score" in row.keys() else 0.0

                # Fallback memories have no FTS score. They still participate
                # through decay, importance, memory kind and recall history.
                fts_score = 0.0
                if best_bm25 > 0.0:
                    fts_score = max(0.0, 10.0 * (-raw_bm25) / best_bm25)

                score = fts_score + w + self._ranking_boost(row, query)
                scored.append((matched and fts_score >= 5.0, score, row))

        else:
            for row in rows:
                if "*" in excluded or row["memory_id"] in excluded:
                    continue
                if unwanted(row):
                    continue
                w = self._decay(row)

                hay = (
                    str(row["text"]) + " "
                    + str(row["kind"]) + " "
                    + str(row["project"] or "") + " "
                    + str(row["tags"])
                ).lower()

                fts_score = sum(
                    2.0
                    for word in str(query).lower().split()
                    if len(word) >= 2 and word in hay
                )

                if fts_score <= 0:
                    continue

                score = fts_score + w + self._ranking_boost(row, query)
                scored.append((True, score, row))

        scored.sort(
            key=lambda x: (x[0], x[1], x[2]["updated_at"]),
            reverse=True,
        )

        out = []
        for fits, _, row in scored[:limit]:
            if mark and fits:
                self.mark_recall(row["memory_id"])
            out.append(self._to_record(row))

        return out

    def owner_lines(self, since, until, limit=400):
        """Что владелец говорил между двумя моментами, по порядку. Правила — не разговор."""
        excluded = self.excluded_memory_ids()
        if "*" in excluded:
            return []
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memories WHERE created_at >= ? AND created_at <= ? "
                "AND source = 'human' AND kind != 'rule' ORDER BY created_at, rowid LIMIT ?",
                (str(since), str(until), int(limit))).fetchall()
        return [self._to_record(row) for row in rows if row["memory_id"] not in excluded]

    def owner_later(self, words, since, limit=80):
        """Что владелец говорил после этого момента с теми же словами, самое похожее первым."""
        excluded = self.excluded_memory_ids()
        query = self._fts_query(" ".join(words))
        if "*" in excluded or not query:
            return []
        if not self.fts_available:
            return self.owner_lines(since, "9999", limit=limit * 5)
        with self.lock:
            rows = self.db.execute(
                "SELECT m.* FROM memory_fts JOIN memories m ON m.memory_id = memory_fts.memory_id "
                "WHERE memory_fts MATCH ? AND m.created_at > ? AND m.source = 'human' AND m.kind != 'rule' "
                "ORDER BY bm25(memory_fts, 0.0, 6.0, 2.5, 1.5, 0.5) LIMIT ?",
                (query, str(since), int(limit))).fetchall()
        return [self._to_record(row) for row in rows if row["memory_id"] not in excluded]

    def owner_about(self, groups, limit=60):
        """Что владелец говорил сразу обо всём этом. В группе слова, любого из которых достаточно, самое похожее первым.

        Одно и то же, сказанное сто раз, занимает одно место, последнее сказанное: иначе нужное до ответа не дойдёт.
        """
        excluded = self.excluded_memory_ids()
        spelled = [{form for word in words for form in (word, word.replace("ё", "е"), *word_forms.forms_of(word))
                    if re.fullmatch(r"[\w\u0400-\u04ff]+", form)} for words in groups]
        spelled = [set(forms) for forms in dict.fromkeys(map(frozenset, spelled))]
        if "*" in excluded or not self.fts_available or not spelled or not all(spelled) or len(spelled) > ABOUT_AT_ONCE:
            return []
        query = " AND ".join("(" + " OR ".join(f'"{form}"' for form in sorted(forms)) + ")" for forms in spelled)
        with self.lock:
            rows = self.db.execute(
                "SELECT m.* FROM memory_fts JOIN memories m ON m.memory_id = memory_fts.memory_id "
                "WHERE memory_fts MATCH ? AND m.source = 'human' AND m.kind NOT IN ('rule', 'open_loop') "
                "ORDER BY bm25(memory_fts, 0.0, 6.0, 2.5, 1.5, 0.5) LIMIT ?",
                (query, int(limit) * 8)).fetchall()
        told = {}
        for row in rows:
            key = " ".join(re.findall(r"\w+", str(row["text"]).lower()))
            if row["memory_id"] in excluded or key in told and told[key]["created_at"] >= row["created_at"]:
                continue
            told[key] = row
        return [self._to_record(row) for row in told.values() if news(row["text"])][:limit]

    def by_kind(self, kind, limit=20, min_weight=DECAY_MIN_WEIGHT):
        kind = str(kind).strip().lower()
        excluded = self.excluded_memory_ids()
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memories WHERE lower(kind) = ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (kind, max(1, int(limit)) * 4 + len(excluded))).fetchall()
        weighted = [(self._decay(r) + self._ranking_boost(r), r) for r in rows
                    if "*" not in excluded and r["memory_id"] not in excluded
                    and self._decay(r) >= min_weight]
        weighted.sort(key=lambda x: (x[0], x[1]["updated_at"]), reverse=True)
        return [self._to_record(r) for _, r in weighted[:limit]]

    def principles(self, limit=10):
        return self.by_kind("principle", limit=limit)

    def preferences(self, limit=10):
        return self.by_kind("preference", limit=limit)

    def open_loops(self, limit=10):
        return self.by_kind("open_loop", limit=limit)

    def important(self, limit=10, min_weight=DECAY_MIN_WEIGHT):
        excluded = self.excluded_memory_ids()
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memories ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (100 + len(excluded),),
            ).fetchall()
        weighted = [(self._decay(r), r) for r in rows
                    if "*" not in excluded and r["memory_id"] not in excluded
                    and self._decay(r) >= min_weight]
        weighted.sort(key=lambda x: x[0], reverse=True)
        return [self._to_record(r) for _, r in weighted[:limit]]

    def memories_today(self):
        today = datetime.now(timezone.utc).date().isoformat()
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories WHERE created_at LIKE ? ORDER BY created_at ASC", (today + "%",)).fetchall()
        excluded = self.excluded_memory_ids()
        return [self._to_record(r) for r in rows
                if "*" not in excluded and r["memory_id"] not in excluded]

    def all_memories(self, limit=500):
        with self.lock:
            if limit is None:
                rows = self.db.execute(
                    "SELECT * FROM memories ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM memories ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._to_record(r) for r in rows]

    def recall_identity(self) -> str:
        priority = {"principle": 4, "preference": 3, "open_loop": 2}
        excluded = self.excluded_memory_ids()
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memories "
                "WHERE kind IN ('principle','preference','open_loop','dialog','general','experience','ambient') "
                "AND COALESCE(source, '') != 'symbiont' "
                "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (80 + len(excluded),)).fetchall()
        rows = [row for row in rows if "*" not in excluded and row["memory_id"] not in excluded]
        if not rows: return "Пока нечего вспомнить о тебе."
        ranked = []
        for r in rows:
            weight = self._decay(r) + priority.get(str(r["kind"]).lower(), 0) * 2.0
            ranked.append((weight, r))
        ranked.sort(key=lambda x: (x[0], x[1]["updated_at"]), reverse=True)
        lines = ["Что я помню о тебе:"]
        for i, (_, r) in enumerate(ranked[:20], 1):
            sec = seconds_ago(r["created_at"])
            kind = str(r["kind"])
            flat = " ".join(str(r["text"] or "").split())
            if len(flat) > 160:
                flat = flat[:160].rstrip(" .,;:") + "…"
            lines.append(f"  [{i}] [{kind}] ({human_ago(sec)}) {flat}")
        return "\n".join(lines)

    def save_night_report(self, date, text):
        rid = "night-" + uuid.uuid4().hex
        with self.lock, self.db:
            self.db.execute("INSERT INTO night_reports (report_id, report_date, text, created_at) VALUES (?, ?, ?, ?)",
                            (rid, date, whole_text(text), now_iso()))
        return rid

    def last_night_report(self):
        with self.lock:
            row = self.db.execute("SELECT * FROM night_reports ORDER BY created_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def night_report_for_date(self, date):
        with self.lock:
            row = self.db.execute("SELECT * FROM night_reports WHERE report_date = ? ORDER BY created_at DESC LIMIT 1", (date,)).fetchone()
        return dict(row) if row else None

    def archived_count(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories").fetchall()
        return sum(1 for r in rows if self._decay(r) < DECAY_MIN_WEIGHT)

    def count(self):
        with self.lock: return int(self.db.execute("SELECT COUNT(*) AS a FROM memories").fetchone()["a"])

    def log_ambient(self, text):
        with self.lock, self.db:
            self.db.execute("INSERT INTO ambient_log (ambient_id, text, created_at) VALUES (?, ?, ?)",
                            ("amb-" + uuid.uuid4().hex, whole_text(text), now_iso()))

    def record_message(self, role, text):
        # «with self.db» откатывает неудачную запись. Без него половинка эмодзи из ответа модели оставляла базу
        # посреди записи, и следующая реплика владельца пропадала.
        with self.lock, self.db:
            self.db.execute("INSERT INTO conversations (message_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                            (uuid.uuid4().hex, role, whole_text(text), now_iso()))

    def conversation_after(self, row):
        """Разговор с этого места: [(номер строки, кто, текст, когда)]."""
        with self.lock:
            return [tuple(found) for found in self.db.execute(
                "SELECT rowid, role, text, created_at FROM conversations WHERE rowid > ? ORDER BY rowid",
                (int(row),)).fetchall()]

    def said_after(self, row):
        """Реплики владельца с этого места: [(номер строки, номер реплики, текст, когда)]."""
        with self.lock:
            return [tuple(found) for found in self.db.execute(
                "SELECT rowid, message_id, text, created_at FROM conversations "
                "WHERE rowid > ? AND role = 'human' ORDER BY rowid", (int(row),)).fetchall()]

    def said_since(self, moment):
        """Реплики владельца с этого времени (ISO, UTC): [(текст, когда)]."""
        with self.lock:
            return [tuple(found) for found in self.db.execute(
                "SELECT text, created_at FROM conversations WHERE role = 'human' AND created_at >= ? ORDER BY rowid",
                (str(moment),)).fetchall()]

    def said_text(self, message_id):
        """Текст реплики по её номеру или None."""
        with self.lock:
            row = self.db.execute("SELECT text FROM conversations WHERE message_id = ?", (str(message_id),)).fetchone()
        return row[0] if row else None

    def last_answer(self):
        """Последнее, что сказал Сим."""
        with self.lock:
            row = self.db.execute(
                "SELECT text FROM conversations WHERE role = 'symbiont' ORDER BY rowid DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def find_text(self, text):
        """Последняя запись владельца с этими словами. Многоточие в конце — текст был обрезан."""
        text = str(text or "").strip()
        same, value = ("text LIKE ? ESCAPE '\\'", re.sub(r"([%_\\])", r"\\\1", text[:-1]) + "%") if text.endswith("…") \
            else ("text = ?", text)
        with self.lock:
            row = self.db.execute(
                f"SELECT * FROM memories WHERE {same} AND source = 'human' ORDER BY created_at DESC LIMIT 1",
                (value,)).fetchone() if text else None
        return self._to_record(row) if row is not None else None

    def recent_dialogue(self, limit=10):
        with self.lock:
            rows = self.db.execute("SELECT role, text, created_at FROM conversations ORDER BY rowid DESC LIMIT ?", (limit * 2,)).fetchall()
        rows = list(reversed(rows)); lines = []
        for r in rows:
            if r["role"] == "human": lines.append(f"Владелец: {r['text'][:300]}")
            elif r["role"] == "symbiont": lines.append(f"Симбионт: {r['text'][:300]}")
        return "\n".join(lines)

    def recent_turns(self, limit=12):
        """Последние реплики разговора по порядку: [(human | symbiont, текст, когда)]."""
        with self.lock:
            rows = self.db.execute("SELECT role, text, created_at FROM conversations ORDER BY rowid DESC LIMIT ?",
                                   (int(limit),)).fetchall()
        return [(row["role"], row["text"], row["created_at"]) for row in reversed(rows)]

    def owner_messages(self, since=None, limit=2000):
        """CD-09: слова владельца из журнала разговора — [(created_at, text)] по времени.

        Только роль владельца: ответы Сима сюда не попадают.
        """
        with self.lock:
            if since:
                rows = self.db.execute(
                    "SELECT text, created_at FROM conversations WHERE role = 'human' "
                    "AND created_at >= ? ORDER BY rowid DESC LIMIT ?", (str(since), int(limit))).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT text, created_at FROM conversations WHERE role = 'human' "
                    "ORDER BY rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [(r["created_at"], r["text"]) for r in reversed(rows)]

    def _to_record(self, row):
        keys = row.keys()
        record = MemoryRecord(
            memory_id=row["memory_id"], text=row["text"], kind=row["kind"],
            importance=row["importance"], created_at=row["created_at"],
            updated_at=row["updated_at"], source=row["source"],
            project=row["project"], tags=json.loads(row["tags"]),
            metadata=json.loads(row["metadata"]),
            recall_count=int(row["recall_count"]) if "recall_count" in keys else 0,
            last_recall=row["last_recall"] if "last_recall" in keys else None)
        whole = self._wholes().get(record.memory_id)
        if whole:
            record.whole = whole
        return record

    def close(self):
        with self.lock: self.db.close()
