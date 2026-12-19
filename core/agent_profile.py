"""Agent profile: name, aliases, style, role and traits (extracted from symbiont_core.py)."""

from __future__ import annotations

from pathlib import Path
import json
import math
import threading

from core.utils import atomic_write, clamp, quarantine_file


class AgentProfile:
    STYLES = {
        "short": "Отвечай очень кратко. Одно-два предложения.",
        "warm": "Отвечай тепло, по-человечески. Как друг.",
        "direct": "Отвечай прямо. Без смягчений.",
        "mentor": "Отвечай как наставник. Задавай вопросы.",
        "listener": "Больше слушай. Задавай уточняющие вопросы.",
    }
    ROLES = {
        "ANALYST": "Ты аналитик. Разбираешь, находишь закономерности.",
        "RESEARCHER": "Ты исследователь. Ищешь информацию, проверяешь факты.",
        "HELPER": "Ты помощник. Решаешь практические задачи.",
        "COURIER": "Ты курьер. Передаёшь информацию и квесты между узлами.",
        "LISTENER": "Ты слушатель. Слушаешь и запоминаешь.",
    }

    def __init__(self, path: Path):
        self.path = path; self.lock = threading.RLock(); self.quarantined = None
        self.data = self._load()

    @classmethod
    def _default(cls):
        return {"name": "Сим", "aliases": ["сим", "symb", "sym", "часы", "очки"],
                "style": "warm", "role": "ANALYST", "traits": {}}

    @classmethod
    def _validate_data(cls, data):
        if not isinstance(data, dict):
            raise ValueError("agent profile must be a JSON object")

        result = cls._default()
        result.update(data)

        name = result.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 30:
            raise ValueError("agent profile name must be a non-empty string of at most 30 characters")

        aliases = result.get("aliases")
        if (not isinstance(aliases, list)
                or any(not isinstance(alias, str) or not alias.strip() or len(alias) > 20
                       for alias in aliases)):
            raise ValueError("agent profile aliases must be a list of non-empty strings of at most 20 characters")

        style = result.get("style")
        if not isinstance(style, str) or style not in cls.STYLES:
            raise ValueError("agent profile style is not supported")

        role = result.get("role")
        if not isinstance(role, str) or role not in cls.ROLES:
            raise ValueError("agent profile role is not supported")

        traits = result.get("traits")
        if not isinstance(traits, dict):
            raise ValueError("agent profile traits must be an object")
        normalized_traits = {}
        for key, value in traits.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("agent profile trait names must be non-empty strings")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"agent profile trait {key!r} must be a finite number between 0 and 1")
            number = float(value)
            if not math.isfinite(number) or not 0.0 <= number <= 1.0:
                raise ValueError(f"agent profile trait {key!r} must be a finite number between 0 and 1")
            normalized_traits[key] = number
        result["traits"] = normalized_traits
        return result

    def _load(self):
        with self.lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    return self._validate_data(raw)
                except Exception:
                    # Keep the owner's damaged profile; never overwrite it silently.
                    self.quarantined = str(quarantine_file(self.path))
            default = self._default()
            atomic_write(self.path, json.dumps(default, ensure_ascii=False, indent=2))
            return default

    def save(self):
        with self.lock:
            self.data = self._validate_data(self.data)
            atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def name(self): return self.data.get("name", "Сим")
    def aliases(self): return list(self.data.get("aliases", []))
    def style(self): return self.data.get("style", "warm")
    def role(self): return self.data.get("role", "ANALYST")
    def traits(self): return dict(self.data.get("traits", {}))

    def set_name(self, name):
        name = name.strip()
        if not name: raise ValueError("Имя пустое.")
        self.data["name"] = name[:30]; self.save(); return self.data["name"]

    def add_alias(self, alias):
        alias = alias.strip().lower()
        if not alias: raise ValueError("Алиас пустой.")
        a = set(self.data.get("aliases", [])); a.add(alias[:20])
        self.data["aliases"] = sorted(a); self.save(); return list(self.data["aliases"])

    def set_style(self, style):
        style = style.strip().lower()
        if style not in self.STYLES: raise ValueError(f"Стиль: {', '.join(self.STYLES.keys())}")
        self.data["style"] = style; self.save(); return style

    def set_role(self, role):
        role = role.strip().upper()
        if role not in self.ROLES: raise ValueError(f"Роль: {', '.join(self.ROLES.keys())}")
        self.data["role"] = role; self.save(); return role

    def set_trait(self, name, value):
        name = name.strip().lower()
        if not name: raise ValueError("Параметр пустой.")
        try: v = clamp(float(value) / 100.0)
        except Exception: v = 0.5
        self.data.setdefault("traits", {})[name] = v
        self.save(); return v

    def adjust_trait(self, name, delta):
        name = name.strip().lower()
        if not name: raise ValueError("Параметр пустой.")
        cur = float(self.data.get("traits", {}).get(name, 0.5))
        try: d = float(delta) / 100.0
        except Exception: d = 0.0
        self.data.setdefault("traits", {})[name] = clamp(cur + d)
        self.save(); return self.data["traits"][name]

    def traits_prompt(self):
        t = self.data.get("traits", {})
        if not t: return ""
        return "Параметры характера: " + ", ".join(f"{k}={int(v*100)}%" for k, v in t.items()) + "."

    def style_prompt(self): return self.STYLES.get(self.data.get("style", "warm"), "")
    def role_prompt(self): return self.ROLES.get(self.data.get("role", "ANALYST"), "")
