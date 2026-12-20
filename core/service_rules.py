"""Правила сервиса (этап 3): что Сим может делать сам, без проверки владельца.

Файл ``service_rules.json`` в папке данных. Правила вступают в силу только
после «да» владельца: при утверждении запоминается хеш содержимого, и любая
правка снимает утверждение — автономная работа останавливается, пока
владелец не утвердит заново (как с Законом).

* стоп-кран: ``stopped`` — одна команда останавливает всю автономную работу;
* виды работ, языки, максимальная длина для автономного перевода;
* цены в целых центах и дневные лимиты (всего и на одного клиента);
* текст об оплате (как платить владельцу) и предупреждение о машинном переводе.

Правила только описывают границы. Деньги Сим не держит и не принимает: оплату
подтверждает владелец (журнал дохода).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from pathlib import Path

from core.utils import atomic_write, now_iso, quarantine_file
from core.provenance import guard as _provenance_guard

SCHEMA = 1
LANG_CODES = ("ru", "ka", "az", "tr", "en", "pl")
DEFAULTS = {
    "kinds": ["translation"],
    # Отсортировано так же, как _check сохраняет списки: иначе после перезапуска
    # отпечаток правил другой и утверждение владельца молча снимается.
    "languages": sorted(LANG_CODES),
    "autonomous": True,                 # короткие переводы — сам
    "autonomous_max_chars": 300,
    "currency": "PLN",
    "price_min_cents": 1000,            # минимальная цена заказа
    "price_per_1000_chars_cents": 2000,
    "machine_discount_percent": 50,     # машинный перевод дешевле проверенного
    "daily_limit_orders": 20,           # автономных заказов в день, всего
    "daily_limit_per_client": 3,
    "max_order_chars": 20000,
    "payment_instructions": "",         # пишет владелец сам, в Termux — не в чате
    "machine_notice": "Это машинный перевод без проверки человеком.",
    "checked_notice": "Перевод проверит человек, знающий оба языка.",
    "stopped": False,
}
EDITABLE = {k for k in DEFAULTS if k != "stopped"}
INT_FIELDS = {"autonomous_max_chars", "price_min_cents", "price_per_1000_chars_cents",
              "machine_discount_percent", "daily_limit_orders", "daily_limit_per_client",
              "max_order_chars"}
LIMITS = {"autonomous_max_chars": (20, 5000), "price_min_cents": (0, 1_000_000),
          "price_per_1000_chars_cents": (0, 1_000_000), "machine_discount_percent": (0, 100),
          "daily_limit_orders": (0, 1000), "daily_limit_per_client": (0, 100),
          "max_order_chars": (100, 200_000)}


class ServiceRulesError(ValueError):
    pass


def _digest(rules: dict) -> str:
    body = {k: rules[k] for k in sorted(DEFAULTS) if k != "stopped"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class ServiceRules:
    def __init__(self, path, journal=None):
        self.path = Path(path)
        self.journal = journal
        self.lock = threading.RLock()
        self.rules = copy.deepcopy(DEFAULTS)
        self.approved = None            # {"sha256": ..., "at": ...}
        self.load_error = None
        self.quarantined = None         # damaged rules file kept aside, for the owner
        self._load()

    # ------------------------------------------------------------ storage

    def _load(self):
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("schema") != SCHEMA:
                raise ServiceRulesError("неизвестная версия правил")
            rules = copy.deepcopy(DEFAULTS)
            for key, value in (data.get("rules") or {}).items():
                if key in DEFAULTS:
                    rules[key] = self._check(key, value)
            self.rules = rules
            approved = data.get("approved")
            self.approved = approved if isinstance(approved, dict) else None
        except Exception as exc:
            # Повреждённые правила = никакой автономии, пока владелец не разберётся.
            # Испорченный файл откладывается, а не затирается следующей записью.
            self.load_error = f"{type(exc).__name__}: {exc}"
            try:
                self.quarantined = str(quarantine_file(self.path))
            except OSError:
                self.quarantined = str(self.path)
            self._event("service.rules.quarantined", {"error": self.load_error[:200],
                                                      "kept_as": Path(self.quarantined).name})
            self.rules = copy.deepcopy(DEFAULTS)
            self.rules["stopped"] = True
            self.approved = None

    def _save(self):
        atomic_write(self.path, json.dumps({"schema": SCHEMA, "rules": self.rules,
                                            "approved": self.approved},
                                           ensure_ascii=False, indent=2))

    def _event(self, kind, payload):
        if self.journal is None:
            return
        try:
            self.journal.append(kind, payload)
        except Exception:
            pass

    # ------------------------------------------------------------ validation

    @staticmethod
    def _check(key, value):
        if key in INT_FIELDS:
            if isinstance(value, bool):
                raise ServiceRulesError(f"{key} — целое число")
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ServiceRulesError(f"{key} — целое число")
            lo, hi = LIMITS[key]
            if not lo <= value <= hi:
                raise ServiceRulesError(f"{key} — от {lo} до {hi}")
            return value
        if key in ("autonomous", "stopped"):
            if isinstance(value, str):
                low = value.strip().lower()
                if low in ("да", "yes", "true", "1", "вкл", "on"):
                    return True
                if low in ("нет", "no", "false", "0", "выкл", "off"):
                    return False
            if isinstance(value, bool):
                return value
            raise ServiceRulesError(f"{key} — да или нет")
        if key == "currency":
            code = str(value).strip().upper()
            if not re.fullmatch(r"[A-Z]{3}", code):
                raise ServiceRulesError("валюта — три буквы, например PLN")
            return code
        if key in ("kinds", "languages"):
            items = value if isinstance(value, list) else re.split(r"[,\s]+", str(value))
            items = [str(i).strip().lower() for i in items if str(i).strip()]
            if key == "languages":
                bad = [i for i in items if i not in LANG_CODES]
                if bad:
                    raise ServiceRulesError(f"неизвестные языки: {', '.join(bad)} (есть: {', '.join(LANG_CODES)})")
            elif any(not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", i) for i in items):
                raise ServiceRulesError("виды работ — латиницей, например translation")
            if not items:
                raise ServiceRulesError(f"{key} не может быть пустым")
            return sorted(set(items))
        if key in ("payment_instructions", "machine_notice", "checked_notice"):
            text = str(value).strip()
            if len(text) > 500:
                raise ServiceRulesError(f"{key} — не длиннее 500 символов")
            return text
        raise ServiceRulesError(f"неизвестное правило {key}")

    # ------------------------------------------------------------ owner actions

    def set(self, key, value):
        """Изменить правило. Любое изменение снимает утверждение."""
        _provenance_guard("service.rules_set")  # prices and payment instructions
        if key not in EDITABLE:
            raise ServiceRulesError(f"Нет такого правила: {key}. Есть: {', '.join(sorted(EDITABLE))}")
        with self.lock:
            new = self._check(key, value)
            if self.rules.get(key) == new:
                return self.rules[key]
            self.rules[key] = new
            was = self.is_approved()
            self.approved = None
            self._save()
        self._event("service.rules.changed", {"key": key, "approval_dropped": was})
        return new

    def approve(self, *, confirmed_by_owner=False):
        _provenance_guard("service.rules_approve")
        if confirmed_by_owner is not True:
            raise ServiceRulesError("Правила утверждает только владелец")
        with self.lock:
            if not self.rules["payment_instructions"]:
                raise ServiceRulesError("Сначала напиши, как клиенту платить: "
                                        "сервис настроить payment_instructions <текст>")
            self.approved = {"sha256": _digest(self.rules), "at": now_iso()}
            self._save()
        self._event("service.rules.approved", {"sha256": self.approved["sha256"]})
        return self.approved

    def stop(self, reason=""):
        with self.lock:
            self.rules["stopped"] = True
            self._save()
        self._event("service.stopped", {"reason": str(reason)[:200]})

    def start(self):
        _provenance_guard("service.start")
        with self.lock:
            if self.load_error:
                raise ServiceRulesError("Файл правил был повреждён — проверь и утверди заново")
            self.rules["stopped"] = False
            self._save()
        self._event("service.started", {})

    # ------------------------------------------------------------ reading

    def is_approved(self):
        return bool(self.approved) and self.approved.get("sha256") == _digest(self.rules)

    def fingerprint(self):
        return _digest(self.rules)[:12]

    def get(self):
        with self.lock:
            return copy.deepcopy(self.rules)

    def accepting(self):
        """Принимать заказы вообще: правила утверждены и стоп-кран не нажат."""
        return self.is_approved() and not self.rules["stopped"] and not self.load_error

    def price_cents(self, chars, machine):
        r = self.rules
        price = max(r["price_min_cents"], -(-chars * r["price_per_1000_chars_cents"] // 1000))
        if machine:
            price = price * (100 - r["machine_discount_percent"]) // 100
        return max(price, 1)

    def autonomous_allowed(self, *, kind, chars, today_total, today_client):
        """(можно ли самому, причина если нет)."""
        r = self.rules
        if not self.accepting():
            return False, "правила не утверждены или стоп-кран"
        if not r["autonomous"]:
            return False, "автономная работа выключена в правилах"
        if kind not in r["kinds"]:
            return False, f"вид {kind} не разрешён"
        if chars > r["autonomous_max_chars"]:
            return False, f"текст длиннее {r['autonomous_max_chars']} символов — нужна проверка человеком"
        if today_total >= r["daily_limit_orders"]:
            return False, "дневной лимит автономных заказов исчерпан"
        if today_client >= r["daily_limit_per_client"]:
            return False, "дневной лимит для этого клиента исчерпан"
        return True, ""
