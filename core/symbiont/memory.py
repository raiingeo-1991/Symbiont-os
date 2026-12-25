"""Память Сима: запись, печать и целостность памяти, чужие записи, Memory V2.

Вынесено из class Symbiont (symbiont_core.py) без изменения поведения.
Symbiont наследует MemoryMixin, поэтому self здесь — это сам Symbiont.
"""
from __future__ import annotations

import json

from core import provenance, word_forms
from core.memory_record import SHOWN
from core.symbiont import _core


class MemoryMixin:
    def _guard_memory_store(self, path):
        """Refuse to start with an empty memory the journal says once existed."""
        path = _core.Path(path)
        if not path.exists() or path.stat().st_size == 0:
            if any(e.get("type") == "memory.created" for e in self.journal.all_events()):
                raise _core.StartupIntegrityError(
                    "memory.sqlite3 is missing or empty, but EventJournal records "
                    "saved memories; refusing to start with an empty memory"
                )
            return
        problem = _core.sqlite_quick_check(path)
        if problem:
            raise _core.StartupIntegrityError(
                "memory.sqlite3 failed SQLite integrity check: " + problem
            )

    def remember(self, text, kind="general", importance=5, tags=None, **understood):
        """understood — whole и origin: мысль целиком и записи, из которых она понята."""
        provenance.guard("memory.owner_words")      # запись будет «со слов владельца»; чужое пишется со своим источником
        # An owner's rule ("если …, то …") is kept as a rule: it does not fade like memories.
        if (kind == "general" and _core.local_reasoning_engine is not None
                and _core.local_reasoning_engine.is_rule_statement(word_forms.from_latin(text))):
            kind, importance = "rule", max(int(importance), 10)
        return self.memory.remember(text=text, kind=kind, importance=importance,
                                    tags=tags, source="human", **understood)

    def _memory_seal_attested(self):
        """Was memory ever sealed? The journal and the SIS-anchored immune memory say.

        A deleted seal file must read as an alarm, not as "never sealed".
        """
        if getattr(self, "_memory_seal_seen", False):
            return True
        found = False
        journal = getattr(self, "journal", None)
        if journal is not None:
            try:
                found = any(
                    event.get("type") == "security.memory_integrity.sealed"
                    for event in journal.all_events()
                )
            except Exception:
                found = False
        immune = getattr(self, "immune_memory", None)
        if not found and immune is not None:
            try:
                found = any(
                    item.get("source_event_type") == "security.memory_integrity.sealed"
                    for item in immune.list_evidence()
                )
            except Exception:
                found = False
        if found:
            self._memory_seal_seen = True
        return found

    def seal_memory_integrity(self, allow_broken=False):
        """Owner: seal memory fingerprints with the SIS-derived key."""
        provenance.guard("memory.seal")
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        result = integrity.seal(allow_broken=allow_broken)
        # security.* events become immune evidence with a SIS anchor, so the
        # fact "memory was sealed" itself cannot be quietly removed.
        self.journal.append("security.memory_integrity.sealed", {
            "actor": "owner_shell",
            "sealed_records": result["sealed_records"],
            "sealed_ledger_lines": result["sealed_ledger_lines"],
            "manifest_sha256": result["manifest_sha256"],
            "resealed_over_broken": result["resealed_over_broken"],
            "resealed_forged": result["resealed_forged"],
        })
        self._memory_seal_seen = True
        self.memory_integrity_status = integrity.baseline_status()
        return result

    def _memory_integrity_status(self):
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            return {"status": "UNAVAILABLE", "valid": None}
        try:
            status = integrity.baseline_status()
            self._tampered_ids = frozenset(status.get("changed") or ())
            return status
        except Exception as exc:
            return {
                "status": "ERROR",
                "valid": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
            }

    # Записи, чей текст сменили в обход Сима: в ответы не идут, но не стираются (Закон, ст. 6).
    _tampered_ids = frozenset()

    def _untrusted_memory_ids(self):
        return set(self.memory_integrity.pending_ids()) | self._tampered_ids

    def remember_shown(self, text):
        """Текст, который владелец вставил: его можно найти и пересказать, но это не речь владельца и не его правило."""
        provenance.guard("memory.heard")
        return self.memory.remember(text, kind="dialog", importance=5, source=SHOWN)

    def remember_heard(self, text):
        """Владелец сказал «да, запомни»: чужие слова становятся воспоминанием, но не его речью."""
        provenance.guard("memory.heard")
        memory_id = self.memory.remember(text, kind="ambient", importance=4, source="mic")
        self.confirm_memory(memory_id)
        self.mind.build_links(memory_id, text)
        return memory_id

    def forget_memories(self, memory_ids):
        """Владелец сказал «да, удали» (Закон, статья 8). Возвращает удалённые записи.

        Вместе с записью уходят её отголоски: ответ Сима на неё, цитаты и копии ночного разбора.
        Журнал разговора, понятия и связи SCE остаются: из них Сим учит слова владельца.
        """
        provenance.guard("memory.forget")
        records = self.memory.with_echoes(memory_ids)
        # Сначала решение владельца, потом удаление: пропажа без такого решения — тревога (ст. 6).
        if self.memory_integrity is not None:
            self.memory_integrity.forget(records)
        understood = self.memory.understood_from([record.memory_id for record in records])
        gone = self.memory.forget([record.memory_id for record in records])
        self.memory_integrity_status = self._memory_integrity_status()
        ids = [record.memory_id for record in gone]
        self.mind.let_go(ids, understood)
        if self.sce is not None:
            self.sce.store.silence(ids)
        if self.memory_v2 is not None and self.memory_v2.enabled:
            try:
                self.memory_v2.rebuild()
            except Exception as exc:
                self.memory_v2_error = f"rebuild: {type(exc).__name__}: {exc}"
        return gone

    def _import_external_memory(self, record):
        """A record from another device waits for the owner's confirmation."""
        self._integrity_untrusted.active = True
        try:
            return self.memory.import_record(record, pending=True)
        finally:
            self._integrity_untrusted.active = False

    # ------------------------------------------------ поиск по смыслу (карта слов)

    @property
    def _meaning_config(self):
        return self.root / "meaning.json"

    def _attach_meaning(self, path):
        from core.meaning import MeaningIndex, WordMap
        words = WordMap(path)
        self._detach_meaning()
        index = MeaningIndex(words, self.memory, self.mind.aliases)
        self.memory.add_record_listener(index.add)
        self.mind.meaning = index
        self.meaning_error = None
        return index

    def _detach_meaning(self):
        index = getattr(self.mind, "meaning", None)
        self.mind.meaning = None
        if index is not None:
            self.memory.remove_record_listener(index.add)
            index.words.close()

    # Где карта оказывается, если скачать её, как написано в QUICKSTART.
    MEANING_FILES = ("~/vec/natasha/data/emb/navec_news_v1_1B_250K_300d_100q.tar",
                     "~/vec/navec_news_v1_1B_250K_300d_100q.tar")

    def _restore_meaning(self):
        """При запуске: карта, которую владелец включил, или та, что лежит на обычном месте.

        Поиск по смыслу включён всегда, пока карта есть и владелец сам его не выключил. После
        переезда прежний путь не подходит, поэтому обычное место проверяется и тогда.
        """
        self.meaning_error = None
        chosen = None
        if self._meaning_config.exists():
            try:
                saved = json.loads(self._meaning_config.read_text(encoding="utf-8"))
                if saved.get("off"):
                    return
                chosen = saved["file"]
            except Exception as exc:
                self.meaning_error = f"не прочитал, какая карта слов выбрана ({type(exc).__name__})"
        # SYMBIONT_WORD_MAP — своё место для карты; пустое значение — не искать её самому.
        place = _core.os.environ.get("SYMBIONT_WORD_MAP")
        names = self.MEANING_FILES if place is None else [place] if place.strip() else []
        usual = [path for path in (_core.Path(name).expanduser() for name in names) if path.is_file()]
        for path in ([chosen] if chosen else []) + usual:
            try:
                self._attach_meaning(path)
                return
            except Exception as exc:
                self.meaning_error = f"карта слов не загрузилась ({exc}); ищу только по словам"

    def meaning_enable(self, path):
        """Владелец даёт файл карты слов; память при этом никуда не отправляется."""
        provenance.guard("memory.meaning")
        path = _core.Path(path).expanduser().resolve()
        index = self._attach_meaning(path)
        _core.atomic_write(self._meaning_config, json.dumps({"file": str(path)}, ensure_ascii=False))
        self.journal.append("memory.meaning.enabled", {"map": index.words.name, "words": len(index.words)})
        return self.meaning_status()

    def meaning_disable(self):
        provenance.guard("memory.meaning")
        was = self.mind.meaning is not None
        self._detach_meaning()
        # Запоминаем именно отказ: иначе при следующем запуске карта включилась бы сама.
        _core.atomic_write(self._meaning_config, json.dumps({"off": True}))
        self.meaning_error = None
        if was:
            self.journal.append("memory.meaning.disabled", {})
        return was

    def meaning_status(self):
        status = {"enabled": self.mind.meaning is not None, "error": self.meaning_error,
                  "map": None, "words": 0, "file": None, "indexed": 0}
        index = self.mind.meaning
        if index is not None:       # не «if index»: пустой, ещё не прочитанный указатель — тоже включён
            status.update(map=index.words.name, words=len(index.words), file=str(index.words.path),
                          indexed=len(index))
        return status

    def memory_integrity_pending(self):
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        return integrity.pending()

    def confirm_memory(self, memory_id):
        """Owner: «да, это моя память»."""
        provenance.guard("memory.confirm")
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        record = self.memory.get_by_id(str(memory_id))
        status = integrity.confirm_pending(memory_id)
        self.memory_integrity_status = status
        if record is not None:
            self.mind.aliases.add(record)
        # A pending record was deliberately excluded from the disposable V2
        # index. Add it only after the owner has confirmed the canonical record.
        memory_v2 = getattr(self, "memory_v2", None)
        if record is not None and memory_v2 is not None and memory_v2.enabled:
            try:
                memory_v2.index_record(record)
                memory_v2.adapter.index_links()
                memory_v2.build_experience_graph()
                self.memory_v2_error = None
            except Exception as exc:
                # Owner approval is canonical; a disposable shadow-index error
                # must not reverse or obscure the completed trust decision.
                self.memory_v2_error = f"owner_confirm_index: {type(exc).__name__}: {exc}"
                try:
                    self.journal.append(
                        "memory.v2.owner_confirm_index_failed",
                        {"memory_id": str(memory_id), "error_type": type(exc).__name__},
                    )
                except Exception:
                    pass
        self.journal.append("security.memory_integrity.owner_confirmed", {
            "memory_id": str(memory_id),
            "actor": "owner_shell",
        })
        return status

    def upgrade_memory_integrity_baseline(self):
        """Owner-triggered move from a legacy baseline; the old file is archived."""
        provenance.guard("memory.seal")
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        result = integrity.upgrade_baseline()
        self.memory_integrity_status = integrity.baseline_status()
        self.journal.append("security.memory_integrity.baseline_upgraded", {
            "memory_count": result.get("memory_count", 0),
            "version": result.get("version"),
            "actor": "owner_shell",
        })
        return self.memory_integrity_status

    def create_memory_integrity_baseline(self):
        """Owner-triggered, write-once enrollment of current MemoryVault state."""
        provenance.guard("memory.seal")
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        result = integrity.create_baseline()
        self.memory_integrity_status = integrity.baseline_status()
        self.journal.append("security.memory_integrity.baseline_created", {
            "memory_count": result.get("memory_count", 0),
            "version": result.get("version"),
            "actor": "owner_shell",
        })
        return self.memory_integrity_status

    def memory_v2_preview(self, question=None, limit=8):
        """Что сделал бы Memory V2 с настоящей памятью — только чтение, ничего не пишет.

        Строит временный индекс в памяти процесса; хранилище не меняется, отметки
        «вспоминалось» не ставятся. Нужен, чтобы решить о включении на данных.
        """
        from datetime import datetime, timezone
        from core.memory_v2_runtime import MemoryV2Runtime, vault_importance
        runtime = MemoryV2Runtime(self.memory, enabled=True, shadow=True)
        refreshed = runtime.refresh()
        records = self.memory.all_memories()
        own = [r for r in records if (r.source or "") == "symbiont" and (r.kind or "") == "dialog"]
        out = {"records": len(records), "own_replies": len(own), "indexed": refreshed.get("indexed", 0),
               "added": [], "generalizations": [], "fading": []}
        if question:
            base = self.memory.search(question, limit=_core.MAX_MEMORY_RESULTS, mark=False)
            seen = {str(m.memory_id) for m in base}
            free = max(0, _core.MAX_MEMORY_RESULTS - len(base))
            extra = runtime.search_records(question, limit=free * 3, exclude_ids=seen, mark_recall=False)
            out["found"] = [m.text for m in base]
            out["added"] = [m.text for m in extra[:free]]
        # all_memories отдаёт сначала новое, а перемены видны только от старого к новому.
        owner_texts = [r.text for r in reversed(records) if (r.source or "") != "symbiont" and r.text]
        reflection = runtime.reflect(owner_texts)
        consolidated = runtime.consolidate(reflection)
        if consolidated is not None:
            out["generalizations"] = [c.content for c in consolidated.accepted][:limit]
        now = datetime.now(timezone.utc)
        scored = []
        for r in records:
            try:
                created = datetime.fromisoformat(str(r.created_at).replace("Z", "+00:00"))
                age = max(0.0, (now - created).total_seconds())
            except Exception:
                age = 0.0
            res = runtime.decay_score(importance=vault_importance(r.importance), activation=1.0,
                                      age_seconds=age, recall_count=int(getattr(r, "recall_count", 0) or 0))
            scored.append((res.priority, r))
        scored.sort(key=lambda item: item[0])
        out["fading"] = [(round(p, 2), r.text, r.importance, r.source) for p, r in scored[:limit]]
        return out
