"""CognitiveStateError, CognitiveState (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import json
import math
import threading

from core.utils import atomic_write, clamp


class CognitiveStateError(ValueError):
    """Persisted cognitive state is malformed or outside its contract."""


class CognitiveState:
    DEFAULT = {"confidence": 0.5, "trust": 0.6, "caution": 0.4, "stress": 0.1,
               "interest": 0.5, "satisfaction": 0.5, "urgency": 0.0, "attachment": 0.5}

    def __init__(self, path):
        self.path = path; self.lock = threading.RLock(); self.data = self._load()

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
            for k, v in changes.items():
                if k in self.DEFAULT: self.data[k] = clamp(v)
            self.save(); return dict(self.data)

    def adapt_from_text(self, text):
        words = set(str(text).lower().split())
        with self.lock:
            s = self.data
            if words & {"устал", "тяжело", "проблема", "стресс", "бесит"}:
                s["stress"] = clamp(s["stress"] + 0.15); s["urgency"] = clamp(s["urgency"] + 0.1)
            if words & {"отлично", "круто", "работает", "успех"}:
                s["satisfaction"] = clamp(s["satisfaction"] + 0.15); s["confidence"] = clamp(s["confidence"] + 0.05)
            if words & {"интересно", "узнать", "почему"}:
                s["interest"] = clamp(s["interest"] + 0.1)
            self.save()
            return dict(s)
