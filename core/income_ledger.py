"""Income ledger: учёт реального дохода владельца (этап 1 черновика заработка).

Что делает модуль
-----------------
* Хранит записи о реальных деньгах, которые владелец получил за работу.
* Деньги — только целые центы + код валюты (никаких float).
* Запись появляется только с подтверждения владельца (предлагаемое
  дополнение Закона: «реальный доход записывается только с подтверждения
  владельца или проверенного платёжного сервиса»).
* Номер платежа (payment_ref) — ключ защиты от повтора: один и тот же
  платёж нельзя записать дважды.
* Считает доход по дням и проверяет порог этапа 1
  («две недели подряд средний доход не ниже 4 $ в день»).

Чего модуль НЕ делает
--------------------
* Не держит и не переводит деньги — только учёт.
* Не смешивается с SYM: Economy и IncomeLedger — разные хранилища.
* Не хранит текст клиента — только ссылку на Work (work_id).
* Не конвертирует валюты: порог считается в одной валюте.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from core.utils import atomic_write, now_iso
from core.provenance import guard

SCHEMA_VERSION = 1
CONFIRMED_BY_OWNER = "owner"
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_MAX_AMOUNT_CENTS = 10_000_000_00  # 10 млн в одной записи — явно ошибка ввода
_MAX_TEXT = 200
DEFAULT_THRESHOLD = {"cents": 400, "currency": "USD", "days": 14}  # цель этапа 1


class IncomeLedgerError(ValueError):
    """Неверная операция с журналом дохода."""


class IncomeLedgerStateError(RuntimeError):
    """Файл журнала дохода повреждён или имеет неверный формат."""


# ---------------------------------------------------------------- helpers

def parse_amount(text) -> int:
    """'4.50' или '4,50' -> 450 центов. Отрицательные и >2 знаков — ошибка."""
    if isinstance(text, bool) or text is None:
        raise IncomeLedgerError("Сумма не указана")
    raw = str(text).strip().replace(",", ".")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise IncomeLedgerError(f"Не похоже на сумму: {text!r}") from exc
    if not value.is_finite() or value <= 0:
        raise IncomeLedgerError("Сумма должна быть больше нуля")
    if value.as_tuple().exponent < -2:
        raise IncomeLedgerError("Не больше двух знаков после запятой")
    return _check_cents(int(value * 100))


def format_amount(cents: int, currency: str) -> str:
    """450, 'USD' -> '4.50 USD'."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d} {currency}"


def _check_cents(cents) -> int:
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise IncomeLedgerError("Сумма должна быть целым числом центов")
    if cents <= 0 or cents > _MAX_AMOUNT_CENTS:
        raise IncomeLedgerError("Сумма вне допустимого диапазона")
    return cents


def _check_currency(currency) -> str:
    if not isinstance(currency, str):
        raise IncomeLedgerError("Валюта — строка из трёх букв, например USD")
    code = currency.strip().upper()
    if not _CURRENCY_RE.match(code):
        raise IncomeLedgerError("Валюта — три латинские буквы, например USD или PLN")
    return code


def _check_text(value, field, required=False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise IncomeLedgerError(f"{field} должно быть строкой")
    value = value.strip()
    if required and not value:
        raise IncomeLedgerError(f"{field} обязательно")
    if len(value) > _MAX_TEXT:
        raise IncomeLedgerError(f"{field} длиннее {_MAX_TEXT} символов")
    return value


def _check_day(value) -> str:
    if value is None:
        return date.today().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError as exc:
            raise IncomeLedgerError("Дата в формате ГГГГ-ММ-ДД") from exc
    raise IncomeLedgerError("Дата в формате ГГГГ-ММ-ДД")


# ----------------------------------------------------------------- ledger

class IncomeLedger:
    """Журнал реального дохода владельца.

    path    — JSON-файл состояния (пишется атомарно).
    journal — необязательный EventJournal: каждая запись дохода
              дублируется событием ``income.recorded``.
    """

    def __init__(self, path, journal=None):
        self.path = Path(path)
        self.journal = journal
        self.lock = threading.RLock()
        self.entries = []          # список словарей, в порядке записи
        self._by_ref = {}          # payment_ref -> запись
        self.threshold = dict(DEFAULT_THRESHOLD)
        self.last_journal_error = None
        self._load()

    # ---------------------------------------------------------- storage

    def _load(self):
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise IncomeLedgerStateError(
                f"Не читается журнал дохода {self.path}"
            ) from exc
        if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
            raise IncomeLedgerStateError("Неизвестный формат журнала дохода")
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise IncomeLedgerStateError("В журнале дохода нет списка записей")

        loaded, by_ref, ids = [], {}, set()
        for item in entries:
            try:
                entry = self._validate_stored(item)
            except IncomeLedgerError as exc:
                raise IncomeLedgerStateError(f"Повреждённая запись дохода: {exc}") from exc
            if entry["payment_ref"] in by_ref or entry["entry_id"] in ids:
                raise IncomeLedgerStateError("Дубликат платежа в журнале дохода")
            by_ref[entry["payment_ref"]] = entry
            ids.add(entry["entry_id"])
            loaded.append(entry)
        threshold = data.get("threshold", DEFAULT_THRESHOLD)
        try:
            threshold = self._validate_threshold(threshold)
        except IncomeLedgerError as exc:
            raise IncomeLedgerStateError(f"Повреждён порог дохода: {exc}") from exc
        self.entries, self._by_ref, self.threshold = loaded, by_ref, threshold

    @staticmethod
    def _validate_threshold(value):
        if not isinstance(value, dict):
            raise IncomeLedgerError("порог не объект")
        days = value.get("days")
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 366:
            raise IncomeLedgerError("days — целое число от 1 до 366")
        return {
            "cents": _check_cents(value.get("cents")),
            "currency": _check_currency(value.get("currency")),
            "days": days,
        }

    @staticmethod
    def _validate_stored(item):
        if not isinstance(item, dict):
            raise IncomeLedgerError("запись не объект")
        if item.get("confirmed_by") != CONFIRMED_BY_OWNER:
            raise IncomeLedgerError("запись без подтверждения владельца")
        return {
            "entry_id": _check_text(item.get("entry_id"), "entry_id", required=True),
            "payment_ref": _check_text(item.get("payment_ref"), "payment_ref", required=True),
            "amount_cents": _check_cents(item.get("amount_cents")),
            "currency": _check_currency(item.get("currency")),
            "received_on": _check_day(item.get("received_on") or "invalid"),
            "work_id": _check_text(item.get("work_id"), "work_id"),
            "note": _check_text(item.get("note"), "note"),
            "confirmed_by": CONFIRMED_BY_OWNER,
            "recorded_at": _check_text(item.get("recorded_at"), "recorded_at", required=True),
        }

    def _save(self):
        state = {"schema": SCHEMA_VERSION, "entries": self.entries,
                 "threshold": self.threshold}
        atomic_write(self.path, json.dumps(state, ensure_ascii=False, indent=2))

    # ---------------------------------------------------------- writing

    def record_income(self, amount_cents, currency, payment_ref, *,
                      confirmed_by_owner=False, received_on=None,
                      work_id="", note=""):
        """Записать полученный доход. Возвращает копию записи.

        Повтор с тем же payment_ref и теми же данными ничего не меняет
        (идемпотентность). Тот же payment_ref с другими данными — ошибка.
        """
        guard("income.record")
        if confirmed_by_owner is not True:
            raise IncomeLedgerError(
                "Доход записывается только с подтверждения владельца"
            )
        entry = {
            "entry_id": uuid.uuid4().hex,
            "payment_ref": _check_text(payment_ref, "payment_ref", required=True),
            "amount_cents": _check_cents(amount_cents),
            "currency": _check_currency(currency),
            "received_on": _check_day(received_on),
            "work_id": _check_text(work_id, "work_id"),
            "note": _check_text(note, "note"),
            "confirmed_by": CONFIRMED_BY_OWNER,
            "recorded_at": now_iso(),
        }

        with self.lock:
            existing = self._by_ref.get(entry["payment_ref"])
            if existing is not None:
                same = all(existing[k] == entry[k] for k in
                           ("amount_cents", "currency", "received_on", "work_id"))
                if same:
                    return copy.deepcopy(existing)
                raise IncomeLedgerError(
                    f"Платёж {entry['payment_ref']} уже записан с другими данными"
                )

            self.entries.append(entry)
            self._by_ref[entry["payment_ref"]] = entry
            try:
                self._save()
            except Exception:
                # Откат в памяти: файл и память не должны расходиться.
                self.entries.pop()
                del self._by_ref[entry["payment_ref"]]
                raise
            self._journal(entry)
            return copy.deepcopy(entry)

    def _journal(self, entry):
        if self.journal is None:
            return
        payload = {k: entry[k] for k in
                   ("entry_id", "payment_ref", "amount_cents", "currency",
                    "received_on", "work_id")}
        try:
            self.journal.append("income.recorded", payload)
            self.last_journal_error = None
        except Exception as exc:
            # Доход уже сохранён; ошибку журнала видно в status().
            self.last_journal_error = f"{type(exc).__name__}: {exc}"

    def set_threshold(self, cents, currency, days=14):
        """Изменить цель (порог) дохода. Возвращает новый порог."""
        new = self._validate_threshold({"cents": cents, "currency": currency, "days": days})
        with self.lock:
            old = self.threshold
            self.threshold = new
            try:
                self._save()
            except Exception:
                self.threshold = old
                raise
            if self.journal is not None:
                try:
                    self.journal.append("income.threshold_set", dict(new))
                    self.last_journal_error = None
                except Exception as exc:
                    self.last_journal_error = f"{type(exc).__name__}: {exc}"
            return dict(new)

    # ---------------------------------------------------------- reading

    def daily_totals(self, currency):
        """{'2026-12-12': 450, ...} — сумма в центах по дням для одной валюты."""
        code = _check_currency(currency)
        totals = {}
        with self.lock:
            for e in self.entries:
                if e["currency"] == code:
                    totals[e["received_on"]] = totals.get(e["received_on"], 0) + e["amount_cents"]
        return totals

    def total(self, currency, start=None, end=None):
        """Сумма в центах за период [start, end] включительно."""
        start = _check_day(start) if start is not None else None
        end = _check_day(end) if end is not None else None
        return sum(
            cents for day, cents in self.daily_totals(currency).items()
            if (start is None or day >= start) and (end is None or day <= end)
        )

    def threshold_status(self, threshold_cents=None, currency=None, days=None, today=None):
        """Проверка порога этапа 1 (без аргументов — сохранённый порог).

        Порог пройден, если за последние ``days`` дней (включая сегодня)
        средний доход в день не ниже ``threshold_cents`` и журнал ведётся
        хотя бы ``days`` дней. Дни без дохода считаются как 0.
        """
        with self.lock:
            saved = dict(self.threshold)
        threshold_cents = _check_cents(saved["cents"] if threshold_cents is None else threshold_cents)
        code = _check_currency(saved["currency"] if currency is None else currency)
        days = saved["days"] if days is None else days
        if isinstance(days, bool) or not isinstance(days, int) or days < 1:
            raise IncomeLedgerError("days — целое число больше нуля")
        end = date.fromisoformat(_check_day(today))
        start = end - timedelta(days=days - 1)

        totals = self.daily_totals(code)
        window = [(start + timedelta(days=i)).isoformat() for i in range(days)]
        per_day = {d: totals.get(d, 0) for d in window}
        window_total = sum(per_day.values())
        average = window_total // days

        first_day = min(totals) if totals else None
        history_days = 0 if first_day is None else (end - date.fromisoformat(first_day)).days + 1
        enough_history = history_days >= days

        return {
            "currency": code,
            "threshold_cents": threshold_cents,
            "days": days,
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "window_total_cents": window_total,
            "average_cents": average,
            "days_meeting_threshold": sum(1 for c in per_day.values() if c >= threshold_cents),
            "history_days": max(history_days, 0),
            "enough_history": enough_history,
            "passed": enough_history and window_total >= threshold_cents * days,
            "per_day": per_day,
        }

    def status(self):
        with self.lock:
            currencies = sorted({e["currency"] for e in self.entries})
            return {
                "entries": len(self.entries),
                "threshold": dict(self.threshold),
                "totals_cents": {c: self.total(c) for c in currencies},
                "last_journal_error": self.last_journal_error,
            }

    def list_entries(self):
        with self.lock:
            return copy.deepcopy(self.entries)
