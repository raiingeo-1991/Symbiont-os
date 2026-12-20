"""CognitiveStateError, CognitiveState (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import json
import math
import re
import threading
import time

from core.utils import atomic_write, clamp


class CognitiveStateError(ValueError):
    """Persisted cognitive state is malformed or outside its contract."""


class CognitiveState:
    DEFAULT = {"confidence": 0.5, "trust": 0.6, "caution": 0.4, "stress": 0.1,
               "interest": 0.5, "satisfaction": 0.5, "urgency": 0.0, "attachment": 0.5}
    # CD-09: собственное состояние Сима само возвращается к норме.
    # За RELAX_HALF_LIFE_HOURS отклонение от нормы уменьшается вдвое.
    RELAX_HALF_LIFE_HOURS = 12.0
    WORD = re.compile(r"[a-zа-яё]+", re.IGNORECASE)
    # Чувства владельца («устал», «бесит») больше не меняют состояние Сима:
    # их понимает core.empathy. Здесь — только то, что касается дела.
    PROBLEM_WORDS = {"проблема", "проблемы", "авария", "аварии", "срочно", "сломалось",
                     "сломался", "сломалась", "ошибка", "ошибки"}
    SUCCESS_WORDS = {"работает", "заработало", "получилось", "успех"}
    INTEREST_WORDS = {"интересно", "узнать", "почему"}

    def __init__(self, path):
        self.path = path; self.lock = threading.RLock(); self.data = self._load()
        try:
            self._touched = self.path.stat().st_mtime
        except OSError:
            self._touched = time.time()

    def relax(self, now=None):
        """Вернуть состояние к норме на столько, сколько прошло времени."""
        now = time.time() if now is None else float(now)
        with self.lock:
            hours = max(0.0, (now - self._touched) / 3600.0)
            if hours < 0.01:
                return dict(self.data)
            factor = 0.5 ** (hours / self.RELAX_HALF_LIFE_HOURS)
            for key, default in self.DEFAULT.items():
                self.data[key] = clamp(default + (float(self.data[key]) - default) * factor)
            self._touched = now
            return dict(self.data)

    @classmethod
    def _validated_values(cls, values):
        if not isinstance(values, dict):
            raise CognitiveStateError("CognitiveState must be a JSON object")

        # Preserve fields owned by newer versions without interpreting them.
        # Only fields in DEFAULT are part of this version's cognitive contract.
        result = dict(values)
        for key, default in cls.DEFAULT.items():
            if key not in result:
                result[key] = default
            value = result[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise CognitiveStateError(
                    f"CognitiveState field {key!r} must be a finite number"
                )
            value = float(value)
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise CognitiveStateError(
                    f"CognitiveState field {key!r} must be between 0 and 1"
                )
            result[key] = value
        return result

    def _load(self):
        if not self.path.exists():
            return dict(self.DEFAULT)
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise CognitiveStateError(
                f"Unable to read persisted CognitiveState: {type(exc).__name__}: {exc}"
            ) from exc
        return self._validated_values(values)

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def update(self, **changes):
        with self.lock:
            self.relax()
            for k, v in changes.items():
                if k in self.DEFAULT: self.data[k] = clamp(v)
            self.save(); return dict(self.data)

    def adapt_from_text(self, text):
        low = str(text).lower().replace("ё", "е")
        words = set(self.WORD.findall(low))
        broken = "не работает" in low or "не заработал" in low
        with self.lock:
            self.relax()
            s = self.data
            if words & self.PROBLEM_WORDS or broken:
                s["urgency"] = clamp(s["urgency"] + 0.1); s["caution"] = clamp(s["caution"] + 0.05)
            if words & self.SUCCESS_WORDS and not broken:
                s["satisfaction"] = clamp(s["satisfaction"] + 0.15); s["confidence"] = clamp(s["confidence"] + 0.05)
            if words & self.INTEREST_WORDS:
                s["interest"] = clamp(s["interest"] + 0.1)
            self.save()
            return dict(s)
