"""Профиль владельца: то, что Сим знает о человеке со слов самого человека.

- Хранится в symbiont_data/owner.json; не угасает, как обычная память.
- Каждое сохранение и удаление пишется в журнал (без самих ответов).
- Исправленное значение не теряется молча: прежнее уходит в историю файла.
- «Забыть» удаляет пункт совсем, вместе с его историей.
- Повреждённый файл не перезаписывается, а откладывается в карантин.
- Владелец всегда может посмотреть и убрать любой пункт (Закон, ст. 8).
"""

import json
import threading
from pathlib import Path

from core.provenance import guard
from core.utils import atomic_write, now_iso, quarantine_file

PROFILE_VERSION = 1

# Порядок полей = порядок вопросов знакомства и строк в «обо мне».
FIELDS = (
    ("name", "Имя"),
    ("address", "Обращение"),
    ("age", "Возраст"),
    ("occupation", "Занятие"),
    ("routine", "Распорядок"),
    ("help_with", "С чем помогать"),
    ("answer_length", "Длина ответов"),
    ("tone", "Тон"),
    ("disturb", "Когда беспокоить"),
    ("values", "Что важно"),
    ("forbidden", "Чего делать нельзя"),
    ("about", "Ещё о себе"),
)
FIELD_LABELS = dict(FIELDS)
FIELD_ORDER = [key for key, _ in FIELDS]

LENGTH_LABELS = {"short": "коротко", "detailed": "подробно", "any": "по ситуации"}
TONE_LABELS = {"warm": "тепло", "business": "по-деловому"}
ADULT_AGE = 18


class OwnerProfileError(ValueError):
    pass


class OwnerProfile:
    def __init__(self, path, journal=None):
        self.path = Path(path)
        self.journal = journal
        self.lock = threading.RLock()
        self.quarantined = None
        self.data = self._load()

    # ------------------------------------------------------------ storage

    def _empty(self):
        return {"version": PROFILE_VERSION, "fields": {}, "history": [],
                "onboarded_at": None, "updated_at": None}

    def _load(self):
        with self.lock:
            if not self.path.exists():
                return self._empty()
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("fields", {}), dict):
                    raise OwnerProfileError("owner profile must be a JSON object")
                data = self._empty()
                data.update(raw)
                return data
            except Exception:
                # Never overwrite what the owner told us; keep the damaged file aside.
                self.quarantined = str(quarantine_file(self.path))
                self._event("owner.profile.quarantined", {"file": self.quarantined})
                return self._empty()

    def _save(self):
        atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def _event(self, kind, payload):
        if self.journal is None:
            return
        try:
            self.journal.append(kind, payload)
        except Exception:
            pass

    # ------------------------------------------------------------ reading

    def get(self, key, default=None):
        value = self.data["fields"].get(key)
        return default if value in (None, "") else value

    def fields(self):
        return {k: self.data["fields"][k] for k in FIELD_ORDER if self.get(k) is not None}

    def is_onboarded(self):
        return bool(self.data.get("onboarded_at"))

    def name(self):
        return self.get("name")

    def is_adult(self):
        """True / False по сказанному возрасту, None если возраст не назван."""
        age = self.get("age")
        if age is None:
            return None
        try:
            return int(age) >= ADULT_AGE
        except (TypeError, ValueError):
            return None

    def display(self, key):
        value = self.get(key)
        if value is None:
            return None
        if key == "answer_length":
            return LENGTH_LABELS.get(value, str(value))
        if key == "tone":
            return TONE_LABELS.get(value, str(value))
        return str(value)

    def summary_lines(self):
        """[(номер, ключ, подпись, значение)] — для «обо мне» и итога знакомства."""
        lines = []
        for key in FIELD_ORDER:
            shown = self.display(key)
            if shown is not None:
                lines.append((len(lines) + 1, key, FIELD_LABELS[key], shown))
        return lines

    def prompt_text(self):
        """Короткий блок для LLM: только то, что владелец сказал сам."""
        parts = []
        for key in ("name", "address", "age", "occupation", "routine", "help_with",
                    "answer_length", "tone", "disturb", "values", "forbidden", "about"):
            shown = self.display(key)
            if shown is not None:
                parts.append(f"• {FIELD_LABELS[key]}: {shown}")
        return "\n".join(parts)

    # ------------------------------------------------------------ writing

    def update(self, values, source="owner_onboarding", complete=False):
        """Сохранить сказанное владельцем. Возвращает список изменённых полей."""
        guard("owner.profile")
        changed = []
        with self.lock:
            stamp = now_iso()
            for key, value in values.items():
                if key not in FIELD_LABELS:
                    raise OwnerProfileError(f"unknown owner field: {key}")
                if value in (None, ""):
                    continue
                old = self.data["fields"].get(key)
                if old == value:
                    continue
                if old not in (None, ""):
                    self.data["history"].append({"field": key, "old": old, "at": stamp,
                                                 "reason": "replaced"})
                self.data["fields"][key] = value
                changed.append(key)
            if complete:
                self.data["onboarded_at"] = self.data.get("onboarded_at") or stamp
            if changed or complete:
                self.data["updated_at"] = stamp
                self._save()
        if changed or complete:
            self._event("owner.profile.updated",
                        {"fields": changed, "source": source, "complete": bool(complete)})
        return changed

    def remove(self, key, reason="owner_request"):
        """Забыть пункт по просьбе владельца (Закон, ст. 8).

        Значение и его прежние версии удаляются из файла совсем; в журнале
        остаётся только факт удаления и имя поля, без содержимого.
        """
        guard("owner.profile")
        with self.lock:
            if key not in FIELD_LABELS or self.get(key) is None:
                return False
            self.data["fields"].pop(key, None)
            self.data["history"] = [h for h in self.data["history"] if h.get("field") != key]
            self.data["updated_at"] = now_iso()
            self._save()
        self._event("owner.profile.field_removed", {"field": key, "reason": reason})
        return True
