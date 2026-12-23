"""SCE: хранилище знаний с историей, которая только дополняется.

- Каждое изменение — событие в файле JSONL, связанное хешем с предыдущим.
- Текущее состояние восстанавливается проигрыванием событий.
- Удалять и переписывать события нельзя: «история не переписывается
  задним числом» (SCE, раздел 10). Отзыв вывода — тоже событие.
- Повреждённый файл не перезаписывается: хранилище отказывается открываться.
  Исключение — сбой питания посреди записи: недописанный хвост без перевода
  строки откладывается в файл *.torn-<время> и отрезается; всё, что было
  записано целиком, сохраняется.
- Несколько экземпляров (процессов) могут писать в один файл: запись идёт под
  файловой блокировкой, и перед записью экземпляр догоняет чужие события.
- В общий EventJournal (если подключён) уходят только идентификаторы
  и статусы, без текста утверждений.

Цепочка хешей ловит случайную порчу и правку отдельных строк. Того, кто
пересчитает все хеши заново, она не остановит: для этого нужна подпись
ключом узла или якорь последнего хеша вне файла (следующий этап).
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import hashlib
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

try:  # Linux, Android/Termux
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

from core.sce.knowledge import (
    Check,
    Evidence,
    KnowledgeError,
    KnowledgeRecord,
    evaluate,
    is_downgrade,
    _STRENGTH,
)
from core.utils import canonical_json, digest, now_iso

STORE_VERSION = "SCE-STORE/1"
GENESIS = "0" * 64

# Пространства событий модулей SCE поверх знаний: отделения, сценарии,
# стратегии, эксперименты, предложения владельцу, настройки. Хранилище только
# хранит их по порядку; состояние каждый модуль выводит сам из своей истории.
AUX_PREFIXES = ("section", "scenario", "strategy", "experiment", "proposal", "config", "thought")


class SCEStoreError(RuntimeError):
    """Файл знаний повреждён или не читается."""


def _relation_key(relation: str, condition: str = "") -> str:
    """Ключ связи: одна и та же связь при разных условиях — разные связи."""
    return f"{relation} | при: {condition}" if condition else relation


def link_title(store: "KnowledgeStore", link: Dict[str, Any]) -> str:
    a = store.concepts[link["a"]]["name"]
    b = store.concepts[link["b"]]["name"]
    cond = f" (при: {link['condition']})" if link.get("condition") else ""
    return f"{a} — {link['relation']} — {b}{cond}"


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _stable_id(prefix: str, content: str, taken) -> str:
    """Id из содержимого: одинаковые данные дают одинаковые id, а значит и
    одинаковый порядок обдумывания (раньше он зависел от случайного uuid).
    При совпадении с уже занятым id — случайный, как раньше."""
    candidate = f"{prefix}-{hashlib.sha256(content.encode('utf-8')).hexdigest()[:12]}"
    return _new_id(prefix) if candidate in taken else candidate


class KnowledgeStore:
    def __init__(
        self,
        path: Path,
        journal_hook: Optional[Callable[[str, Dict[str, Any]], Any]] = None,
    ):
        self.path = Path(path)
        self.journal_hook = journal_hook
        self.lock = threading.RLock()
        self.records: Dict[str, KnowledgeRecord] = {}
        # Понятия и связи (SCE v0.1, раздел 3). Связь опирается на запись
        # знания «A связано с B»: её вердикт и история — это история связи.
        self.concepts: Dict[str, Dict[str, Any]] = {}
        self.concept_by_key: Dict[str, str] = {}
        self.links: Dict[str, Dict[str, Any]] = {}
        self.link_by_triple: Dict[tuple, str] = {}
        self.links_by_concept: Dict[str, List[str]] = {}
        self.texts: Dict[str, str] = {}      # источник наблюдения (id памяти) -> его текст
        self.ingested: Dict[str, str] = {}   # источник (например, id памяти) -> отпечаток
        self.aux: Dict[str, List[Dict[str, Any]]] = {p: [] for p in AUX_PREFIXES}
        self._seq = 0
        self._last_hash = GENESIS
        self._size = 0                 # сколько байт файла уже проиграно
        self.recovered_torn_tail: Optional[Path] = None
        with self.lock, self._file_lock():
            self._load()

    # ------------------------------------------------------------ storage

    @contextlib.contextmanager
    def _file_lock(self):
        """Межпроцессная блокировка на время чтения хвоста и записи."""
        if fcntl is None:
            yield
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(self.path.name + ".lock")
        with open(lock_path, "a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def _consume(self, data: bytes, base: int, first_line: int) -> Optional[int]:
        """Проиграть целые строки из data (начиная со смещения base в файле).

        Возвращает смещение недописанного хвоста (байты после последнего
        перевода строки) или None, если хвоста нет.
        """
        pos = 0
        number = first_line
        while pos < len(data):
            nl = data.find(b"\n", pos)
            if nl == -1:
                self._lines = number
                return base + pos
            raw = data[pos:nl]
            pos = nl + 1
            number += 1
            if raw.strip():
                try:
                    event = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise SCEStoreError(f"Строка {number}: не JSON") from exc
                if not isinstance(event, dict):
                    raise SCEStoreError(f"Строка {number}: не событие")
                body = {k: event.get(k) for k in ("version", "seq", "at", "type", "data", "prev")}
                if event.get("prev") != self._last_hash or digest(body) != event.get("hash"):
                    raise SCEStoreError(f"Строка {number}: цепочка хешей нарушена")
                if event.get("seq") != self._seq + 1:
                    raise SCEStoreError(f"Строка {number}: нарушен порядок событий")
                try:
                    self._apply(event["type"], event["data"], at=event.get("at", ""), seq=event["seq"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise SCEStoreError(f"Строка {number}: событие не применяется") from exc
                self._seq = event["seq"]
                self._last_hash = event["hash"]
            self._size = base + pos
        self._lines = number
        return None

    def _load(self) -> None:
        self._lines = 0
        if not self.path.exists():
            return
        try:
            data = self.path.read_bytes()
        except OSError as exc:
            raise SCEStoreError(f"Не читается {self.path}") from exc
        torn_at = self._consume(data, 0, 0)
        if torn_at is not None:
            # Сбой посреди записи: хвост без перевода строки никогда не был
            # подтверждён записью. Сохраняем его отдельно и отрезаем.
            stamp = int(time.time() * 1000)
            torn_path = self.path.with_name(f"{self.path.name}.torn-{stamp}")
            torn_path.write_bytes(data[torn_at:])
            os.truncate(self.path, torn_at)
            self._size = torn_at
            self.recovered_torn_tail = torn_path

    def _catch_up(self) -> None:
        """Проиграть события, которые дописал другой экземпляр."""
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            size = 0
        if size == self._size:
            return
        if size < self._size:
            raise SCEStoreError("Файл знаний стал короче: его изменили снаружи")
        with self.path.open("rb") as fh:
            fh.seek(self._size)
            data = fh.read()
        if self._consume(data, self._size, self._lines) is not None:
            raise SCEStoreError("В конце файла недописанная строка от другого писателя")

    def refresh(self) -> None:
        """Подтянуть изменения, сделанные другими экземплярами."""
        with self.lock, self._file_lock():
            self._catch_up()

    def _append(self, event_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
        with self._file_lock():
            self._catch_up()
            body = {
                "version": STORE_VERSION,
                "seq": self._seq + 1,
                "at": now_iso(),
                "type": event_type,
                "data": data,
                "prev": self._last_hash,
            }
            event = dict(body, hash=digest(body))
            line = (canonical_json(event) + "\n").encode("utf-8")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("ab") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
                self._size = fh.tell()
            self._lines += 1
            self._seq = body["seq"]
            self._last_hash = event["hash"]
            return event

    def _emit(self, event_type: str, data: Dict[str, Any]) -> None:
        """Записать событие, применить его и сообщить в журнал (без текста)."""
        event = self._append(event_type, data)
        self._apply(event_type, data, at=event["at"], seq=event["seq"])
        # В общий журнал ядра — только то, что важно владельцу: пересмотры
        # выводов, отзывы, предложения и изменения настроек. Остальное живёт
        # в собственном хранилище SCE и не раздувает журнал ядра.
        prefix = event_type.split(".", 1)[0]
        important = (
            prefix in ("proposal", "config")
            or event_type == "record.retracted"
            or (event_type == "verdict.changed" and data.get("revision"))
        )
        if self.journal_hook is not None and important:
            safe = {"record_id": data.get("record_id") or data.get("record", {}).get("record_id")}
            for key in ("from", "to", "priority", "proposal_id", "decision", "key"):
                if key in data:
                    safe[key] = data[key]
            if event_type == "verdict.changed":
                safe["reason"] = data["reason"]   # машинный код причины, не текст
            try:
                self.journal_hook(f"sce.{event_type}", safe)
            except Exception:
                pass  # журнал вспомогательный; хранилище знаний — источник истины
        return event

    # ------------------------------------------------------------ replay

    def _apply(self, event_type: str, data: Dict[str, Any], at: str = "", seq: int = 0) -> None:
        prefix = event_type.split(".", 1)[0]
        if prefix in AUX_PREFIXES:
            if not isinstance(data, dict):
                raise KnowledgeError("данные события должны быть словарём")
            self.aux[prefix].append({"seq": seq, "at": at, "type": event_type, "data": data})
            return
        if event_type == "record.created":
            record = KnowledgeRecord.from_dict(data["record"]).validate()
            if record.record_id in self.records:
                raise KnowledgeError("record_id уже существует")
            self.records[record.record_id] = record
            return
        if event_type == "cycle.ran":
            return
        if event_type == "concept.created":
            c = dict(data["concept"])
            c["descriptions"] = []
            c.setdefault("origin", "observation")
            c.setdefault("members", [])
            c["names"] = [c["name"]]
            if c["concept_id"] in self.concepts or c["key"] in self.concept_by_key:
                raise KnowledgeError("понятие уже существует")
            self.concepts[c["concept_id"]] = c
            self.concept_by_key[c["key"]] = c["concept_id"]
            return
        if event_type == "concept.described":
            d = dict(data["description"])
            self.concepts[data["concept_id"]]["descriptions"].append(d)
            if d.get("source_ref"):
                self.texts.setdefault(d["source_ref"], d["text"])
            return
        if event_type == "concept.renamed":
            c = self.concepts[data["concept_id"]]
            c["name"] = data["name"]
            c["names"].append(data["name"])
            return
        if event_type == "link.created":
            link = dict(data["link"])
            if link["record_id"] not in self.records:
                raise KnowledgeError("связь без записи знания")
            link.setdefault("condition", "")
            link.setdefault("parents", [])
            link.setdefault("origin", "observation")
            triple = (link["a"], _relation_key(link["relation"], link["condition"]), link["b"])
            if triple in self.link_by_triple:
                raise KnowledgeError("связь уже существует")
            self.links[link["link_id"]] = link
            self.link_by_triple[triple] = link["link_id"]
            for cid in (link["a"], link["b"]):
                self.links_by_concept.setdefault(cid, []).append(link["link_id"])
            return
        if event_type == "observation.ingested":
            self.ingested[data["source_ref"]] = data["fingerprint"]
            return
        record = self.records[data["record_id"]]
        if at:
            record.updated_at = at
        if event_type == "evidence.added":
            record.evidence.append(Evidence(**data["evidence"]).validate())
        elif event_type == "check.added":
            record.checks.append(Check(**data["check"]).validate())
        elif event_type == "missing.added":
            record.missing.append(data["text"])
        elif event_type == "missing.resolved":
            record.missing = [m for m in record.missing if m != data["text"]]
        elif event_type == "alternative.added":
            record.alternatives.append(data["text"])
        elif event_type == "falsifier.added":
            record.falsifiers.append(data["text"])
        elif event_type == "unverifiable.set":
            record.unverifiable = True
        elif event_type == "record.retracted":
            record.retracted = True
        elif event_type == "research.opened":
            record.research_open = True
            record.research_priority = int(data["priority"])
            record.research_question = data.get("question", "")
        elif event_type == "research.closed":
            record.research_open = False
        elif event_type == "verdict.changed":
            record.status = data["to"]
            record.reason = data["reason"]
            if data.get("revision"):
                record.revisions += 1
            if _STRENGTH.get(data["to"], 0) > _STRENGTH.get(record.best_status, 0):
                record.best_status = data["to"]
        else:
            raise KnowledgeError(f"Неизвестное событие {event_type}")

    # ------------------------------------------------------------ evaluation

    def _reevaluate(self, record_id: str) -> KnowledgeRecord:
        record = self.records[record_id]
        result = evaluate(record)
        if result.status != record.status or result.reason != record.reason:
            self._emit("verdict.changed", {
                "record_id": record_id,
                "from": record.status,
                "to": result.status,
                "reason": result.reason,
                "revision": is_downgrade(record.best_status, result.status),
            })
        return record

    # ------------------------------------------------------------ public API

    def create(
        self,
        statement: str,
        subject: str,
        *,
        kind: str = "claim",
        quantifier: str = "SOME",
        causal: bool = False,
        context: Optional[Dict[str, str]] = None,
        alternatives: Iterable[str] = (),
        falsifiers: Iterable[str] = (),
        missing: Iterable[str] = (),
    ) -> KnowledgeRecord:
        with self.lock:
            now = now_iso()
            record = KnowledgeRecord(
                record_id=_new_id("k"),
                statement=statement,
                subject=subject,
                kind=kind,
                quantifier=quantifier,
                causal=causal,
                context=dict(context or {}),
                alternatives=list(alternatives),
                falsifiers=list(falsifiers),
                missing=list(missing),
                created_at=now,
                updated_at=now,
            ).validate()
            self._emit("record.created", {"record": record.to_dict()})
            return self._reevaluate(record.record_id)

    def get(self, record_id: str) -> KnowledgeRecord:
        with self.lock:
            if record_id not in self.records:
                # Запись мог создать другой экземпляр: подтянуть и проверить ещё раз.
                self.refresh()
            if record_id not in self.records:
                raise KeyError(record_id)
            return self.records[record_id]

    def find(self, subject: Optional[str] = None, status: Optional[str] = None) -> List[KnowledgeRecord]:
        with self.lock:
            out = list(self.records.values())
        if subject is not None:
            out = [r for r in out if r.subject == subject]
        if status is not None:
            out = [r for r in out if r.status == status]
        return out

    def add_evidence(
        self,
        record_id: str,
        relation: str,
        source_id: str,
        *,
        root_source_id: Optional[str] = None,
        source_kind: str = "observation",
        authenticated: bool = True,
        verified: bool = True,
        scope_match: bool = True,
        note: str = "",
        observed_at: str = "",
    ) -> KnowledgeRecord:
        with self.lock:
            self.get(record_id)
            evidence = Evidence(
                evidence_id=_new_id("e"),
                relation=relation,
                source_id=source_id,
                root_source_id=root_source_id or source_id,
                source_kind=source_kind,
                authenticated=authenticated,
                verified=verified,
                scope_match=scope_match,
                note=note,
                observed_at=observed_at or now_iso(),
            ).validate()
            self._emit("evidence.added", {"record_id": record_id, "evidence": evidence.__dict__.copy()})
            return self._reevaluate(record_id)

    def add_check(
        self,
        record_id: str,
        description: str,
        passed: bool,
        *,
        scope: str = "",
        simulated: bool = False,
    ) -> KnowledgeRecord:
        with self.lock:
            self.get(record_id)
            check = Check(
                check_id=_new_id("c"),
                description=description,
                passed=passed,
                scope=scope,
                simulated=simulated,
                at=now_iso(),
            ).validate()
            self._emit("check.added", {"record_id": record_id, "check": check.__dict__.copy()})
            return self._reevaluate(record_id)

    def _add_text(self, event_type: str, record_id: str, text: str) -> KnowledgeRecord:
        with self.lock:
            self.get(record_id)
            if not isinstance(text, str) or not text.strip():
                raise KnowledgeError("текст не может быть пустым")
            self._emit(event_type, {"record_id": record_id, "text": text.strip()})
            return self._reevaluate(record_id)

    def add_missing(self, record_id: str, text: str) -> KnowledgeRecord:
        return self._add_text("missing.added", record_id, text)

    def resolve_missing(self, record_id: str, text: str) -> KnowledgeRecord:
        return self._add_text("missing.resolved", record_id, text)

    def add_alternative(self, record_id: str, text: str) -> KnowledgeRecord:
        return self._add_text("alternative.added", record_id, text)

    def add_falsifier(self, record_id: str, text: str) -> KnowledgeRecord:
        return self._add_text("falsifier.added", record_id, text)

    def mark_unverifiable(self, record_id: str, reason: str) -> KnowledgeRecord:
        with self.lock:
            self.get(record_id)
            self._emit("unverifiable.set", {"record_id": record_id, "reason": reason})
            return self._reevaluate(record_id)

    def retract(self, record_id: str, reason: str) -> KnowledgeRecord:
        """Отозвать вывод. Запись и её история остаются."""
        with self.lock:
            self.get(record_id)
            self._emit("record.retracted", {"record_id": record_id, "reason": reason})
            return self._reevaluate(record_id)

    def open_research(self, record_id: str, question: str = "", priority: int = 2) -> KnowledgeRecord:
        if priority not in (0, 1, 2):
            raise KnowledgeError("priority: 0 — Закон и безопасность, 1 — владелец, 2 — остальное")
        with self.lock:
            self.get(record_id)
            self._emit("research.opened", {"record_id": record_id, "question": question, "priority": priority})
            return self._reevaluate(record_id)

    def close_research(self, record_id: str, reason: str) -> KnowledgeRecord:
        with self.lock:
            self.get(record_id)
            self._emit("research.closed", {"record_id": record_id, "reason": reason})
            return self._reevaluate(record_id)

    # ------------------------------------------------------------ concepts and links

    def concept(self, key: str, name: str, *, origin: str = "observation",
                members: Iterable[str] = ()) -> Dict[str, Any]:
        """Понятие по ключу; создаётся при первом упоминании.

        origin — откуда понятие: из наблюдения или из закономерности (тогда
        members — понятия, из которых оно сложилось)."""
        key = (key or "").strip()
        name = (name or "").strip()
        if not key or not name:
            raise KnowledgeError("у понятия должны быть ключ и имя")
        with self.lock:
            existing = self.concept_by_key.get(key)
            if existing is None:
                self.refresh()
                existing = self.concept_by_key.get(key)
            if existing is not None:
                return self.concepts[existing]
            concept_id = _stable_id("concept", "concept|" + key, self.concepts)
            self._emit("concept.created", {"concept": {
                "concept_id": concept_id, "key": key, "name": name, "created_at": now_iso(),
                "origin": origin, "members": sorted(members),
            }})
            return self.concepts[concept_id]

    def silence(self, source_refs: Iterable[str]) -> None:
        """Владелец забыл эти записи памяти: их больше не цитируем.

        Понятия, связи и история остаются: на них держится мышление без модели."""
        gone = {str(ref) for ref in source_refs}
        with self.lock:
            for ref in gone:
                self.texts.pop(ref, None)
            for concept in self.concepts.values():
                concept["descriptions"] = [d for d in concept["descriptions"] if d.get("source_ref") not in gone]

    def rename_concept(self, concept_id: str, name: str) -> None:
        """Новое имя понятия. Прежние имена остаются в истории."""
        name = (name or "").strip()
        if not name:
            raise KnowledgeError("пустое имя")
        with self.lock:
            if concept_id not in self.concepts:
                raise KeyError(concept_id)
            self._emit("concept.renamed", {"concept_id": concept_id, "name": name,
                                           "previous": self.concepts[concept_id]["name"]})

    def describe_concept(self, concept_id: str, text: str, source_ref: str, *, kind: str = "observation") -> None:
        """Ещё одно описание понятия. Противоречащие описания хранятся рядом."""
        with self.lock:
            if concept_id not in self.concepts:
                raise KeyError(concept_id)
            text = (text or "").strip()
            if not text:
                raise KnowledgeError("пустое описание")
            if any(d["text"] == text and d["source_ref"] == source_ref
                   for d in self.concepts[concept_id]["descriptions"]):
                return
            self._emit("concept.described", {"concept_id": concept_id, "description": {
                "text": text[:500], "source_ref": source_ref, "kind": kind, "at": now_iso(),
            }})

    def link(
        self,
        a_id: str,
        relation: str,
        b_id: str,
        *,
        causal: bool = False,
        alternatives: Iterable[str] = (),
        falsifiers: Iterable[str] = (),
        condition: str = "",
        parents: Iterable[str] = (),
        origin: str = "observation",
        directed: bool = False,
    ) -> Dict[str, Any]:
        """Связь между понятиями; создаётся как гипотеза с собственной историей.

        condition — при каких условиях связь верна (уточнённая связь);
        parents — из каких связей она родилась; origin — как появилась:
        observation (наблюдение), reasoning:<стратегия>, refinement (уточнение
        противоречия), pattern (закономерность)."""
        relation = (relation or "").strip()
        if not relation:
            raise KnowledgeError("у связи должно быть название")
        with self.lock:
            for cid in (a_id, b_id):
                if cid not in self.concepts:
                    raise KeyError(cid)
            if a_id == b_id:
                raise KnowledgeError("понятие не связывается само с собой")
            if not causal and not directed:  # у симметричной связи порядок не важен
                a_id, b_id = sorted((a_id, b_id))
            condition = (condition or "").strip()
            key = _relation_key(relation, condition)
            existing = self.link_by_triple.get((a_id, key, b_id))
            if existing is not None:
                return self.links[existing]
            parents = [p for p in parents if p in self.links]
            a, b = self.concepts[a_id], self.concepts[b_id]
            record = self.create(
                f"{a['name']} — {relation} — {b['name']}" + (f" (при: {condition})" if condition else ""),
                f"link:{a['key']}|{key}|{b['key']}",
                kind="hypothesis",
                causal=causal,
                alternatives=alternatives,
                falsifiers=falsifiers,
                context={"condition": condition, "origin": origin} if condition else {"origin": origin},
            )
            link_id = _stable_id("link", f"link|{a['key']}|{key}|{b['key']}", self.links)
            self._emit("link.created", {"link": {
                "link_id": link_id, "a": a_id, "b": b_id, "relation": relation,
                "causal": causal, "record_id": record.record_id, "created_at": now_iso(),
                "condition": condition, "parents": parents, "origin": origin,
                "directed": bool(directed or causal),
            }})
            return self.links[link_id]

    def emit(self, event_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Записать событие модуля SCE (отделения, сценарии, стратегии…)."""
        prefix = str(event_type).split(".", 1)[0]
        if prefix not in AUX_PREFIXES:
            raise KnowledgeError(f"неизвестное пространство событий: {prefix}")
        if not isinstance(data, dict):
            raise KnowledgeError("данные события должны быть словарём")
        canonical_json(data)  # должно сериализоваться
        with self.lock:
            return self._emit(event_type, data)

    def events(self, prefix: str) -> List[Dict[str, Any]]:
        with self.lock:
            self.refresh()
            return list(self.aux.get(prefix, []))

    def mark_ingested(self, source_ref: str, fingerprint: str) -> None:
        with self.lock:
            if self.ingested.get(source_ref) == fingerprint:
                return
            self._emit("observation.ingested", {"source_ref": source_ref, "fingerprint": fingerprint})

    def note_cycle(self, record_id: str, status: str, questions: List[str]) -> None:
        with self.lock:
            self._emit("cycle.ran", {"record_id": record_id, "status": status, "open_questions": len(questions)})

    def history(self, record_id: str) -> List[Dict[str, Any]]:
        """Все события по записи, в порядке появления."""
        out = []
        if not self.path.exists():
            return out
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            data = event["data"]
            rid = data.get("record_id") or data.get("record", {}).get("record_id")
            if rid == record_id:
                out.append({"seq": event["seq"], "at": event["at"], "type": event["type"], "data": data})
        return out

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            counts: Dict[str, int] = {}
            for record in self.records.values():
                counts[record.status] = counts.get(record.status, 0) + 1
            return {
                "version": STORE_VERSION,
                "records": len(self.records),
                "events": self._seq,
                "by_status": counts,
                "research_open": sum(1 for r in self.records.values() if r.research_open),
                "concepts": len(self.concepts),
                "links": len(self.links),
                "observations": len(self.ingested),
            }
