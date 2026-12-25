"""Мандаты автономии — Закон, статья 18.

Симбионт действует сам только в границах мандата, который утвердил владелец.
Мандат = один вид действий + суточный лимит + срок + отпечаток SHA-256.
Каждое действие сначала учитывается и записывается в журнал событием
``autonomy.action`` со ссылкой на мандат и его отпечаток, и только потом
выполняется: если журнал недоступен, действие не выполняется (fail closed).

Чего здесь нет намеренно:

* Симбионт не может создать, утвердить, продлить или расширить мандат сам —
  утверждение требует ``confirmed_by_owner=True`` (команда владельца).
* Видов мандатов ровно три (статья 18 версии 1.1). Новый вид — только новой
  версией Закона. Жёсткое ядро (Закон, разрешения, защита, память, свой код,
  деньги, экстренное) мандатом не разрешается: таких видов просто нет.
* Стоп-кран останавливает все мандаты сразу; снова включает только владелец.

``check_journal`` — проверка Закона LAW-AUT-1 по журналу, только чтение.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from core.utils import atomic_write, now_iso, quarantine_file
from core.provenance import guard

# вид → (лимит по умолчанию в сутки, наибольший лимит, что делает)
KINDS = {
    "translation_memory": (30, 200, "перевод заказа из фраз, которые владелец уже проверил"),
    "client_replies": (100, 500, "ответы клиентам о цене, языках, оплате и сроках по правилам сервиса"),
    "night_review": (1, 1, "ночной разбор дня по расписанию: отчёт и задачи для владельца"),
}
DEFAULT_DAYS = 30
MAX_DAYS = 90

EVENT_APPROVED = "autonomy.mandate.approved"
EVENT_REVOKED = "autonomy.mandate.revoked"
EVENT_STOPPED = "autonomy.stopped"
EVENT_STARTED = "autonomy.started"
EVENT_ACTION = "autonomy.action"


class MandateError(ValueError):
    """Неверный мандат или запрещённое изменение."""


def _today():
    return datetime.now(timezone.utc).date()


def fingerprint(mandate):
    """SHA-256 полей мандата: изменение любого снимает утверждение."""
    core = {"kind": mandate["kind"], "daily_limit": int(mandate["daily_limit"]),
            "expires_on": str(mandate["expires_on"])}
    raw = json.dumps(core, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class MandateBook:
    def __init__(self, path, journal=None, today=_today):
        self.path = Path(path)
        self.journal = journal
        self.today = today
        self.lock = threading.RLock()
        self.quarantined = None
        self.data = self._load()

    # ------------------------------------------------------------ storage

    @staticmethod
    def _empty():
        return {"mandates": {}, "stopped": False, "stop_reason": "", "usage": {}}

    def _load(self):
        if not self.path.exists():
            return self._empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("mandates"), dict):
                raise MandateError("неверный файл мандатов")
            for kind in data["mandates"]:
                if kind not in KINDS:
                    raise MandateError(f"неизвестный вид мандата {kind}")
            out = self._empty()
            out.update({k: data[k] for k in out if k in data})
            return out
        except Exception:
            # Испорченный файл — ни одного мандата: автономии нет, пока владелец не утвердит заново.
            self.quarantined = str(quarantine_file(self.path))
            return self._empty()

    def _save(self, data):
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
        self.data = data

    def _journal(self, event_type, payload):
        if self.journal is None:
            raise MandateError("журнал недоступен — без записи в журнал автономии нет")
        self.journal.append(event_type, payload)

    # ------------------------------------------------------------ owner

    def configure(self, kind, daily_limit=None, days=DEFAULT_DAYS):
        """Задать мандат (без утверждения). Любое изменение снимает утверждение."""
        guard("mandate.configure")
        if kind not in KINDS:
            raise MandateError(f"нет такого вида мандата: {kind}. Виды: {', '.join(KINDS)}")
        default, maximum, _ = KINDS[kind]
        limit = default if daily_limit is None else daily_limit
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
            raise MandateError(f"лимит для {kind}: от 1 до {maximum} в сутки")
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
            raise MandateError(f"срок: от 1 до {MAX_DAYS} дней")
        with self.lock:
            data = copy.deepcopy(self.data)
            data["mandates"][kind] = {
                "kind": kind, "daily_limit": limit,
                "expires_on": (self.today() + timedelta(days=days)).isoformat(),
                "configured_at": now_iso(), "approved": None,
            }
            self._save(data)
            return copy.deepcopy(data["mandates"][kind])

    def approve(self, kind, *, confirmed_by_owner=False):
        guard("mandate.approve")
        if confirmed_by_owner is not True:
            raise MandateError("Мандат утверждает только владелец")
        with self.lock:
            data = copy.deepcopy(self.data)
            mandate = data["mandates"].get(kind)
            if mandate is None:
                raise MandateError(f"мандат {kind} не задан: мандат настроить {kind}")
            if date.fromisoformat(mandate["expires_on"]) < self.today():
                raise MandateError("срок мандата уже прошёл — задай заново")
            fp = fingerprint(mandate)
            self._journal(EVENT_APPROVED, {"kind": kind, "fingerprint": fp,
                                           "daily_limit": mandate["daily_limit"],
                                           "expires_on": mandate["expires_on"]})
            mandate["approved"] = {"fingerprint": fp, "at": now_iso()}
            self._save(data)
            return copy.deepcopy(mandate)

    def revoke(self, kind):
        guard("mandate.revoke")
        with self.lock:
            data = copy.deepcopy(self.data)
            if kind not in data["mandates"]:
                raise MandateError(f"мандата {kind} нет")
            data["mandates"].pop(kind)
            self._journal(EVENT_REVOKED, {"kind": kind})
            self._save(data)

    def stop(self, reason=""):
        with self.lock:
            data = copy.deepcopy(self.data)
            data["stopped"], data["stop_reason"] = True, str(reason or "стоп-кран владельца")[:200]
            self._journal(EVENT_STOPPED, {"reason": data["stop_reason"]})
            self._save(data)

    def start(self, *, confirmed_by_owner=False):
        if confirmed_by_owner is not True:
            raise MandateError("Снова включает только владелец")
        guard("mandate.start")
        with self.lock:
            data = copy.deepcopy(self.data)
            data["stopped"], data["stop_reason"] = False, ""
            self._journal(EVENT_STARTED, {})
            self._save(data)

    # ------------------------------------------------------------ Симбионт

    def authorize(self, kind):
        """(можно ли, почему нет). Только проверка, без учёта действия."""
        with self.lock:
            if kind not in KINDS:
                return False, "такого вида мандата нет в Законе"
            if self.data.get("stopped"):
                return False, "стоп-кран: " + (self.data.get("stop_reason") or "")
            mandate = self.data["mandates"].get(kind)
            if mandate is None:
                return False, "мандата нет"
            approved = mandate.get("approved") or {}
            if approved.get("fingerprint") != fingerprint(mandate):
                return False, "мандат не утверждён"
            today = self.today()
            if date.fromisoformat(mandate["expires_on"]) < today:
                return False, "срок мандата истёк"
            usage = self.data["usage"].get(kind) or {}
            used = usage.get("count", 0) if usage.get("date") == today.isoformat() else 0
            if used >= int(mandate["daily_limit"]):
                return False, "суточный лимит исчерпан"
            return True, ""

    def use(self, kind, detail=None):
        """Учесть и записать действие ПЕРЕД его выполнением. (можно ли, почему нет).

        Сначала растёт счётчик (лимит нельзя обойти повтором), затем запись в
        журнал. Журнал не принял событие — счётчик откатывается, действия нет.
        """
        with self.lock:
            ok, why = self.authorize(kind)
            if not ok:
                return False, why
            mandate = self.data["mandates"][kind]
            today = self.today().isoformat()
            before = copy.deepcopy(self.data)
            data = copy.deepcopy(self.data)
            usage = data["usage"].get(kind) or {}
            count = usage.get("count", 0) if usage.get("date") == today else 0
            data["usage"][kind] = {"date": today, "count": count + 1}
            self._save(data)
            try:
                self._journal(EVENT_ACTION, {"kind": kind, "fingerprint": fingerprint(mandate),
                                             "n": count + 1, "detail": dict(detail or {})})
            except Exception as exc:
                self._save(before)
                return False, f"журнал не принял действие: {type(exc).__name__}"
            return True, ""

    def status(self):
        with self.lock:
            today = self.today()
            out = {"stopped": bool(self.data.get("stopped")),
                   "stop_reason": self.data.get("stop_reason", ""),
                   "quarantined": self.quarantined, "mandates": []}
            for kind, (default, maximum, what) in KINDS.items():
                mandate = self.data["mandates"].get(kind)
                ok, why = self.authorize(kind)
                usage = self.data["usage"].get(kind) or {}
                used = usage.get("count", 0) if usage.get("date") == today.isoformat() else 0
                out["mandates"].append({
                    "kind": kind, "what": what, "configured": mandate is not None,
                    "daily_limit": mandate["daily_limit"] if mandate else None,
                    "expires_on": mandate["expires_on"] if mandate else None,
                    "approved": bool(mandate and (mandate.get("approved") or {}).get("fingerprint")
                                     == fingerprint(mandate)),
                    "active": ok, "reason": why, "used_today": used,
                })
            return out


def check_journal(events):
    """LAW-AUT-1 по журналу: (нарушения, число автономных действий). Только чтение."""
    approved = {}          # вид → (отпечаток, лимит, срок)
    stopped = False
    counts = {}
    problems = []
    actions = 0
    for event in events:
        kind_of = event.get("type")
        payload = event.get("payload") or {}
        if kind_of == EVENT_APPROVED:
            approved[payload.get("kind")] = (payload.get("fingerprint"), payload.get("daily_limit"),
                                             payload.get("expires_on"))
        elif kind_of == EVENT_REVOKED:
            approved.pop(payload.get("kind"), None)
        elif kind_of == EVENT_STOPPED:
            stopped = True
        elif kind_of == EVENT_STARTED:
            stopped = False
        elif kind_of == EVENT_ACTION:
            actions += 1
            kind = payload.get("kind")
            day = str(event.get("time", ""))[:10]
            where = f"{event.get('event_id', '?')[:8]} ({kind})"
            if kind not in KINDS:
                problems.append(f"{where}: вида нет в Законе")
                continue
            if stopped:
                problems.append(f"{where}: действие при включённом стоп-кране")
            mandate = approved.get(kind)
            if mandate is None:
                problems.append(f"{where}: действие без утверждённого мандата")
                continue
            fp, limit, expires_on = mandate
            if payload.get("fingerprint") != fp:
                problems.append(f"{where}: отпечаток не совпадает с утверждённым мандатом")
            if expires_on and day > str(expires_on):
                problems.append(f"{where}: мандат истёк {expires_on}")
            counts[(kind, day)] = counts.get((kind, day), 0) + 1
            if isinstance(limit, int) and counts[(kind, day)] > limit:
                problems.append(f"{where}: превышен суточный лимит {limit}")
    return problems, actions
