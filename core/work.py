"""Work — единица работы симбионта (этап 1 черновика заработка).

Одна единица для всего, что симбионт делает за ценность: заказ клиента,
действие квеста, задача соседу. На этапе 1 работает только режим
``with_owner``: каждый результат проверяет и одобряет владелец.

Цикл статусов
-------------
    created → in_progress → result_ready → verified → delivered → paid
                  ↑               ↘ rejected ↗ (доработка)
    любой незавершённый → cancelled | frozen

Правила, которые держит модуль
------------------------------
* «Проверена» — отдельный статус от «результат готов» (Закон, ст. 14).
  В режиме with_owner проверяет только владелец и только тот результат,
  хеш которого он видел.
* Текст клиента и результат лежат только в личной папке узла
  (``<root>/work_private/<work_id>/``). В состояние и в журнал попадают
  только хеши, виды работ, цены и статусы.
* Цена — целые центы + валюта. Оплата записывается через IncomeLedger
  с привязкой к work_id; Work сам денег не считает и не держит.
* Виды работы — только из списка, утверждённого владельцем.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from core.provenance import guard
from core.utils import atomic_write, now_iso, quarantine_file

SCHEMA_VERSION = 1

CREATED = "created"
IN_PROGRESS = "in_progress"
RESULT_READY = "result_ready"
VERIFIED = "verified"
DELIVERED = "delivered"
PAID = "paid"
REJECTED = "rejected"
CANCELLED = "cancelled"
FROZEN = "frozen"

STATUS_RU = {
    CREATED: "создана", IN_PROGRESS: "в работе", RESULT_READY: "результат готов",
    VERIFIED: "проверена", DELIVERED: "сдана", PAID: "оплачена",
    REJECTED: "отклонена", CANCELLED: "отменена", FROZEN: "заморожена",
}

FINAL = {PAID, CANCELLED}
TRANSITIONS = {
    CREATED: {IN_PROGRESS},
    IN_PROGRESS: {RESULT_READY},
    RESULT_READY: {VERIFIED, REJECTED, RESULT_READY},
    REJECTED: {IN_PROGRESS},
    VERIFIED: {DELIVERED},
    DELIVERED: {PAID},
    FROZEN: set(),
    PAID: set(),
    CANCELLED: set(),
}

MODE_WITH_OWNER = "with_owner"
MODE_WITHIN_RULES = "within_rules"          # этап 3: в границах правил, утверждённых владельцем
MODES = {MODE_WITH_OWNER, MODE_WITHIN_RULES}
ORIGINS = {"owner", "gateway"}              # gateway — заказ клиента через шлюз (этап 3)
DEFAULT_KINDS = ["translation"]
# Системные виды: их создаёт сам Сим по команде владельца (квест соседу).
SYSTEM_KINDS = ("quest_task",)

MAX_DATA_BYTES = 1_000_000                  # вход или результат — до 1 МБ
_MAX_TEXT = 200
_KIND_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_ID_RE = re.compile(r"^w[0-9a-f]{6}$")


class WorkError(ValueError):
    """Неверная операция с работой."""


class WorkIntegrityError(WorkError):
    """Private data on disk no longer matches its recorded hash."""


class WorkStateError(RuntimeError):
    """Файл состояния работ повреждён."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _text(value, field, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise WorkError(f"{field} должно быть строкой")
    value = value.strip()
    if required and not value:
        raise WorkError(f"{field} обязательно")
    if len(value) > _MAX_TEXT:
        raise WorkError(f"{field} длиннее {_MAX_TEXT} символов")
    return value


def _price(cents, currency):
    if cents is None and currency is None:
        return None
    if isinstance(cents, bool) or not isinstance(cents, int) or cents <= 0:
        raise WorkError("Цена — целое число центов больше нуля")
    if not isinstance(currency, str) or not _CURRENCY_RE.match(currency.strip().upper()):
        raise WorkError("Валюта — три латинские буквы, например PLN")
    return {"cents": cents, "currency": currency.strip().upper()}


def _read_data(source):
    """bytes/str/Path -> bytes с проверкой размера."""
    if isinstance(source, Path):
        if not source.is_file():
            raise WorkError(f"Файл не найден: {source}")
        if source.stat().st_size > MAX_DATA_BYTES:
            raise WorkError("Файл больше 1 МБ")
        data = source.read_bytes()
    elif isinstance(source, str):
        data = source.encode("utf-8")
    elif isinstance(source, bytes):
        data = source
    else:
        raise WorkError("Данные — текст, байты или путь к файлу")
    if not data.strip():
        raise WorkError("Данные пустые")
    if len(data) > MAX_DATA_BYTES:
        raise WorkError("Данные больше 1 МБ")
    return data


class WorkBoard:
    """Список работ узла. path — JSON состояния, private_dir — личные данные."""

    def __init__(self, path, journal=None, private_dir=None):
        self.path = Path(path)
        self.private_dir = Path(private_dir) if private_dir else self.path.parent / "work_private"
        self.journal = journal
        self.lock = threading.RLock()
        self.integrity_errors = []      # private files that failed their hash (moved aside)
        self.works = {}
        self.kinds = list(DEFAULT_KINDS)
        self.last_journal_error = None
        self._load()

    # ------------------------------------------------------------ storage

    def _load(self):
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise WorkStateError(f"Не читается состояние работ {self.path}") from exc
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
            raise WorkStateError("Неизвестный формат состояния работ")
        works, kinds = data.get("works"), data.get("kinds")
        if not isinstance(works, dict) or not isinstance(kinds, list):
            raise WorkStateError("В состоянии работ нет works/kinds")
        try:
            kinds = [self._kind_name(k) for k in kinds]
            for work_id, work in works.items():
                self._validate_stored(work_id, work)
        except WorkError as exc:
            raise WorkStateError(f"Повреждённая работа: {exc}") from exc
        self.works, self.kinds = works, kinds

    def _validate_stored(self, work_id, w):
        if not isinstance(w, dict) or w.get("work_id") != work_id or not _ID_RE.match(work_id):
            raise WorkError("неверный work_id")
        if w.get("status") not in STATUS_RU:
            raise WorkError("неизвестный статус")
        if w.get("mode") not in MODES or w.get("origin") not in ORIGINS:
            raise WorkError("неверный режим или источник")
        if not _KIND_RE.match(str(w.get("kind"))):
            raise WorkError("неверный вид работы")
        if not isinstance(w.get("input"), dict) or not w["input"].get("sha256"):
            raise WorkError("нет хеша входа")
        if w.get("price") is not None:
            _price(w["price"].get("cents"), w["price"].get("currency"))
        if w.get("status") in (VERIFIED, DELIVERED, PAID):
            proof = w.get("proof") or {}
            by = str(w.get("verified_by") or "")
            by_rules = by.startswith("rules:") and w.get("mode") == MODE_WITHIN_RULES \
                and bool(proof.get("checks"))
            if (by != "owner" and not by_rules) or not proof.get("result_sha256") \
                    or proof.get("verified_sha256") != proof.get("result_sha256"):
                raise WorkError("статус «проверена» без проверки владельца или правил")
        if w.get("status") == PAID and not w.get("payment_ref"):
            raise WorkError("оплачена без номера платежа")

    def _save(self):
        state = {"schema": SCHEMA_VERSION, "kinds": self.kinds, "works": self.works}
        atomic_write(self.path, json.dumps(state, ensure_ascii=False, indent=2))

    @contextmanager
    def _tx(self):
        """Любая ошибка внутри — память возвращается к состоянию до операции."""
        with self.lock:
            before = self._snapshot()
            try:
                yield
            except Exception:
                self.works, self.kinds = before
                raise

    def _commit(self, event_type, payload):
        """Сохранить на диск, затем записать событие в журнал."""
        self._save()
        if self.journal is not None:
            try:
                self.journal.append(event_type, payload)
                self.last_journal_error = None
            except Exception as exc:
                self.last_journal_error = f"{type(exc).__name__}: {exc}"

    def _snapshot(self):
        return copy.deepcopy(self.works), list(self.kinds)

    def _work_dir(self, work_id):
        return self.private_dir / work_id

    # ------------------------------------------------------------ kinds

    @staticmethod
    def _kind_name(kind):
        if not isinstance(kind, str) or not _KIND_RE.match(kind.strip().lower()):
            raise WorkError("Вид работы — латиницей, например translation")
        return kind.strip().lower()

    def approve_kind(self, kind):
        """Владелец добавляет вид работы в утверждённый список."""
        guard("work.kinds")
        kind = self._kind_name(kind)
        with self._tx():
            if kind in self.kinds:
                return list(self.kinds)
            self.kinds.append(kind)
            self._commit("work.kind_approved", {"kind": kind})
            return list(self.kinds)

    # ------------------------------------------------------------ lifecycle

    def create(self, kind, input_data, *, price_cents=None, currency=None,
               mode=MODE_WITH_OWNER, origin="owner", quest_id="", title="", assignee="self",
               rules_fingerprint="", meta=None):
        """Новая работа. input_data — текст, bytes или Path к файлу клиента.

        within_rules — только с отпечатком утверждённых правил (rules_fingerprint):
        решение «можно ли самому» принимают ServiceRules, а не WorkBoard.
        """
        if mode not in MODES:
            raise WorkError("Режим — with_owner или within_rules")
        if mode == MODE_WITHIN_RULES and not re.fullmatch(r"[0-9a-f]{12}", str(rules_fingerprint)):
            raise WorkError("Автономный режим — только по утверждённым правилам сервиса")
        if origin not in ORIGINS:
            raise WorkError("Источник работы — owner или gateway")
        meta = dict(meta or {})
        for key, value in meta.items():
            if not re.fullmatch(r"[a-z_]{1,20}", str(key)):
                raise WorkError("meta: ключи латиницей")
            meta[key] = _text(str(value), f"meta.{key}")
        kind = self._kind_name(kind)
        price = _price(price_cents, currency)
        title = _text(title, "title")
        quest_id = _text(quest_id, "quest_id")
        assignee = _text(assignee, "assignee", required=True)
        data = _read_data(input_data)

        with self.lock:
            if kind not in self.kinds and kind not in SYSTEM_KINDS:
                raise WorkError(f"Вид «{kind}» не утверждён. Утверди: работа виды добавить {kind}")
            work_id = self._new_id()
            folder = self._work_dir(work_id)
            folder.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(folder / "input", data)
            now = now_iso()
            work = {
                "work_id": work_id, "origin": origin, "quest_id": quest_id,
                "kind": kind, "title": title, "mode": mode,
                "input": {"ref": f"work_private/{work_id}/input", "sha256": sha256_bytes(data),
                          "bytes": len(data)},
                "assignee": assignee, "status": CREATED,
                "proof": {}, "verified_by": "",
                "price": price, "reward_sym_milli": 0, "contributions": [],
                "payment_ref": "", "reject_reasons": [],
                "rules_fingerprint": rules_fingerprint if mode == MODE_WITHIN_RULES else "",
                "meta": meta,
                "created_at": now, "updated_at": now,
                "history": [{"status": CREATED, "at": now}],
            }
            try:
                with self._tx():
                    self.works[work_id] = work
                    self._commit("work.created", {
                        "work_id": work_id, "kind": kind, "origin": origin, "mode": mode,
                        "input_sha256": work["input"]["sha256"], "price": price,
                    })
            except Exception:
                shutil.rmtree(folder, ignore_errors=True)
                raise
            return copy.deepcopy(work)

    # ------------------------------------------------------------ journal reconciliation

    def journal_missing(self):
        """IS-006: works that exist but whose «work.created» never reached the journal.

        Read-only: compares the works on disk with the journal file itself, so it
        also sees failures from before a restart (last_journal_error is lost then).
        """
        path = getattr(self.journal, "path", None)
        if path is None:
            return None                                   # no journal attached: nothing to compare
        recorded = set()
        try:
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    if '"work.created"' not in line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("type") == "work.created":
                        recorded.add((event.get("payload") or {}).get("work_id"))
        except FileNotFoundError:
            pass
        with self.lock:
            return sorted(wid for wid in self.works if wid not in recorded)

    def backfill_journal(self, *, confirmed_by_owner=False):
        """Owner decision: write the missing «work.created» events now, marked as late.
        Append-only: nothing already in the journal is changed."""
        if not confirmed_by_owner:
            raise WorkError("Дописать журнал может только владелец")
        guard("work.journal")
        missing = self.journal_missing() or []
        written = 0
        for wid in missing:
            work = self.works[wid]
            self.journal.append("work.created", {
                "work_id": wid, "kind": work["kind"], "origin": work["origin"], "mode": work["mode"],
                "input_sha256": work["input"]["sha256"], "price": work["price"],
                "backfilled": True, "created_at": work["created_at"],
            })
            written += 1
        return written

    def _new_id(self):
        for _ in range(100):
            work_id = "w" + uuid.uuid4().hex[:6]
            if work_id not in self.works and not self._work_dir(work_id).exists():
                return work_id
        raise WorkError("Не удалось выдать номер работы")

    def get(self, work_id):
        with self.lock:
            return copy.deepcopy(self._get(work_id))

    def _get(self, work_id):
        work = self.works.get(str(work_id).strip().lower())
        if work is None:
            raise WorkError(f"Нет работы {work_id}")
        return work

    def _move(self, work, new_status, extra_payload=None):
        old = work["status"]
        if new_status not in TRANSITIONS.get(old, set()):
            raise WorkError(f"Нельзя из «{STATUS_RU[old]}» в «{STATUS_RU[new_status]}»")
        now = now_iso()
        work["status"] = new_status
        work["updated_at"] = now
        work["history"].append({"status": new_status, "at": now})
        payload = {"work_id": work["work_id"], "from": old, "to": new_status}
        payload.update(extra_payload or {})
        return payload

    def start(self, work_id):
        with self._tx():
            work = self._get(work_id)
            payload = self._move(work, IN_PROGRESS)
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def submit_result(self, work_id, result_data, produced_by="owner"):
        """Положить результат. Можно заменить, пока владелец не проверил.

        produced_by — кто сделал: "owner" или "llm:<модель>" для черновика.
        Кто бы ни сделал, клиенту результат уходит только после verify().
        """
        produced_by = _text(produced_by, "produced_by", required=True)
        data = _read_data(result_data)
        digest = sha256_bytes(data)
        with self._tx():
            work = self._get(work_id)
            payload = self._move(work, RESULT_READY, {"result_sha256": digest,
                                                      "produced_by": produced_by})
            atomic_write_bytes(self._work_dir(work["work_id"]) / "result", data)
            # Если сохранение состояния упадёт, файл результата останется, но
            # статус откатится — повторная сдача просто перезапишет файл.
            work["proof"] = {"result_sha256": digest, "result_bytes": len(data), "checks": [],
                             "produced_by": produced_by}
            work["verified_by"] = ""
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def verify(self, work_id, *, confirmed_by_owner=False, seen_sha256=""):
        """Владелец подтверждает, что проверил именно этот результат."""
        if confirmed_by_owner is not True:
            raise WorkError("Проверить результат в режиме with_owner может только владелец")
        guard("work.verify")
        with self._tx():
            work = self._get(work_id)
            current = work.get("proof", {}).get("result_sha256")
            if not current or seen_sha256 != current:
                raise WorkError("Результат изменился после просмотра — посмотри ещё раз")
            data = self.read_result(work["work_id"])
            if sha256_bytes(data) != current:
                raise WorkError("Файл результата не совпадает с хешем — проверка невозможна")
            payload = self._move(work, VERIFIED, {"result_sha256": current, "verified_by": "owner"})
            work["verified_by"] = "owner"
            work["proof"]["verified_sha256"] = current
            work["proof"]["checks"] = ["owner_review"]
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def verify_by_rules(self, work_id, *, rules_fingerprint, checks):
        """Автономная проверка: результат прошёл проверки из утверждённых правил."""
        checks = [_text(c, "check", required=True) for c in (checks or [])]
        if not checks:
            raise WorkError("Без проверок автономно подтвердить нельзя")
        with self._tx():
            work = self._get(work_id)
            if work["mode"] != MODE_WITHIN_RULES:
                raise WorkError("Эта работа требует проверки владельцем")
            if work.get("rules_fingerprint") != rules_fingerprint:
                raise WorkError("Правила изменились после создания работы — нужна проверка владельцем")
            current = work.get("proof", {}).get("result_sha256")
            data = self.read_result(work["work_id"])
            if not current or sha256_bytes(data) != current:
                raise WorkError("Файл результата не совпадает с хешем")
            payload = self._move(work, VERIFIED, {"result_sha256": current,
                                                  "verified_by": f"rules:{rules_fingerprint}",
                                                  "checks": checks})
            work["verified_by"] = f"rules:{rules_fingerprint}"
            work["proof"]["verified_sha256"] = current
            work["proof"]["checks"] = checks
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def escalate(self, work_id, reason=""):
        """Автономно не получилось — работа переходит к владельцу (with_owner).

        Объяснение составляет код, и длинное не должно помешать передаче: раньше заказ с сорока числами застревал.
        """
        reason = str(reason or "").strip()
        reason = _text(reason if len(reason) <= _MAX_TEXT else reason[:_MAX_TEXT - 1] + "…", "reason")
        with self._tx():
            work = self._get(work_id)
            if work["mode"] == MODE_WITH_OWNER:
                return copy.deepcopy(work)
            if work["status"] in FINAL or work["status"] in (VERIFIED, DELIVERED):
                raise WorkError("Работа уже подтверждена или закрыта")
            work["mode"] = MODE_WITH_OWNER
            work["updated_at"] = now_iso()
            work["history"].append({"status": work["status"], "at": work["updated_at"],
                                    "reason": f"передана владельцу: {reason}"})
            self._commit("work.escalated", {"work_id": work["work_id"], "reason": reason})
            return copy.deepcopy(work)

    def reject(self, work_id, reason=""):
        """Владелец вернул на доработку."""
        reason = _text(reason, "reason")
        with self._tx():
            work = self._get(work_id)
            payload = self._move(work, REJECTED)
            work["reject_reasons"].append({"at": now_iso(), "reason": reason})
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def deliver(self, work_id):
        with self._tx():
            work = self._get(work_id)
            payload = self._move(work, DELIVERED)
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def mark_paid(self, work_id, payment_ref, income_ledger):
        """Отметить оплату. Платёж должен уже быть в IncomeLedger с этим work_id."""
        payment_ref = _text(payment_ref, "payment_ref", required=True)
        with self._tx():
            work = self._get(work_id)
            entry = next((e for e in income_ledger.list_entries()
                          if e["payment_ref"] == payment_ref), None)
            if entry is None:
                raise WorkError(f"Платёж {payment_ref} не записан в журнале дохода")
            if entry["work_id"] != work["work_id"]:
                raise WorkError(f"Платёж {payment_ref} относится к другой работе")
            payload = self._move(work, PAID, {"payment_ref": payment_ref,
                                              "amount_cents": entry["amount_cents"],
                                              "currency": entry["currency"]})
            work["payment_ref"] = payment_ref
            self._commit("work.status", payload)
            return copy.deepcopy(work)

    def cancel(self, work_id, reason=""):
        return self._stop(work_id, CANCELLED, reason)

    def freeze(self, work_id, reason=""):
        return self._stop(work_id, FROZEN, reason)

    def _stop(self, work_id, status, reason):
        reason = _text(reason, "reason")
        with self._tx():
            work = self._get(work_id)
            if work["status"] in FINAL or work["status"] == FROZEN:
                raise WorkError(f"Работа уже {STATUS_RU[work['status']]}")
            old = work["status"]
            now = now_iso()
            work["status"] = status
            work["updated_at"] = now
            work["history"].append({"status": status, "at": now, "reason": reason})
            self._commit("work.status", {"work_id": work["work_id"], "from": old, "to": status})
            return copy.deepcopy(work)

    # ------------------------------------------------------------ private data

    def read_input(self, work_id):
        return self._read_private(work_id, "input")

    def read_result(self, work_id):
        return self._read_private(work_id, "result")

    def private_path(self, work_id, name):
        if name not in ("input", "result"):
            raise WorkError("input или result")
        return self._work_dir(self._get(work_id)["work_id"]) / name

    def _read_private(self, work_id, name):
        """Read the client's text (only if it still matches its hash) or the result.

        The client's text is never edited by anyone, so a mismatch means the
        file went bad on disk: it is moved aside (never overwritten), recorded
        for the immune system and refused loudly — a damaged client text is
        never translated or learned from in silence. The result is different:
        the owner edits it by hand on purpose («работа правка»), and verify /
        deliver already refuse a result that does not match its hash.
        """
        path = self.private_path(work_id, name)
        if not path.exists():
            raise WorkError(f"Нет данных {name} (удалены или ещё не созданы)")
        data = path.read_bytes()
        work = self._get(work_id)
        expected = work.get("input", {}).get("sha256") if name == "input" else None
        if expected and sha256_bytes(data) != expected:
            kept = quarantine_file(path)
            problem = {"work_id": work["work_id"], "name": name, "at": now_iso(), "kept_as": kept.name}
            with self.lock:
                self.integrity_errors.append(problem)
                del self.integrity_errors[:-50]
            try:
                if self.journal is not None:
                    self.journal.append("work.private_corrupt", problem)
            except Exception:
                pass
            raise WorkIntegrityError(f"Данные {name} работы {work['work_id']} не совпадают с хешем — "
                                     f"файл отложен как {kept.name}")
        return data

    def purge_private(self, work_id):
        """Удалить текст клиента и результат у завершённой работы. Хеши остаются."""
        with self.lock:
            work = self._get(work_id)
            if work["status"] not in FINAL:
                raise WorkError("Данные удаляются только у оплаченной или отменённой работы")
            shutil.rmtree(self._work_dir(work["work_id"]), ignore_errors=True)
        with self._tx():
            work = self._get(work_id)
            work["input"]["purged_at"] = now_iso()
            self._commit("work.private_purged", {"work_id": work["work_id"]})
            return copy.deepcopy(work)

    # ------------------------------------------------------------ reading

    def list(self, include_finished=False):
        with self.lock:
            items = [copy.deepcopy(w) for w in self.works.values()
                     if include_finished or w["status"] not in FINAL]
        return sorted(items, key=lambda w: w["created_at"])

    def status(self):
        with self.lock:
            counts = {}
            for w in self.works.values():
                counts[w["status"]] = counts.get(w["status"], 0) + 1
            return {"works": len(self.works), "by_status": counts, "kinds": list(self.kinds),
                    "last_journal_error": self.last_journal_error}


def atomic_write_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
