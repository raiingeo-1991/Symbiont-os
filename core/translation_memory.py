"""Память переводов из правок владельца (Закон, статья 18: мандат translation_memory).

Учится только на переводах, которые владелец проверил сам (verified_by=owner).
Хранит пары «фраза → проверенный перевод» по отдельным фразам:

* исходная фраза клиента хранится только как хеш (вместе с парой языков);
* фразы с цифрами, @, ссылками и слишком короткие или длинные не запоминаются —
  в них чаще всего личные данные (суммы, телефоны, адреса, номера документов);
* учимся, только если исходник и перевод разбились на одинаковое число фраз —
  иначе нельзя честно сопоставить фразу с её переводом.

Заказ переводится из памяти, только если ВСЕ его фразы уже есть в памяти.
Клиенту говорится: каждая фраза проверена человеком, текст целиком — нет.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

from core.utils import atomic_write, now_iso, quarantine_file

MAX_ENTRIES = 20000
MIN_CHARS = 2
MAX_CHARS = 300
SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")
UNSAFE = re.compile(r"\d|@|https?://|www\.|t\.me/", re.IGNORECASE)


def segments(text):
    """Текст → [(строка, [фразы])]. Пустые строки сохраняются для сборки."""
    out = []
    for line in str(text).replace("\r\n", "\n").split("\n"):
        parts = [p.strip() for p in SENTENCE_SPLIT.split(line.strip()) if p.strip()]
        out.append(parts)
    return out


def _flat(text):
    return [p for line in segments(text) for p in line]


def normalize(sentence):
    s = str(sentence).lower().replace("ё", "е")
    s = re.sub(r"[«»“”„\"']", "", s)
    return re.sub(r"\s+", " ", s).strip()


def eligible(sentence):
    s = str(sentence).strip()
    return MIN_CHARS <= len(s) <= MAX_CHARS and not UNSAFE.search(s) and any(ch.isalpha() for ch in s)


def key(src, dst, sentence):
    raw = f"{src}|{dst}|{normalize(sentence)}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class TranslationMemory:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.quarantined = None
        self.entries = self._load()

    def _load(self):
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            entries = data.get("entries") if isinstance(data, dict) else None
            if not isinstance(entries, dict):
                raise ValueError("entries")
            return {k: v for k, v in entries.items()
                    if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("t"), str)}
        except Exception:
            self.quarantined = str(quarantine_file(self.path))
            return {}

    def _save(self):
        atomic_write(self.path, json.dumps({"entries": self.entries}, ensure_ascii=False))

    def learn(self, src, dst, source_text, owner_translation):
        """Запомнить фразы проверенного владельцем перевода. Возвращает число новых пар."""
        source = _flat(source_text)
        target = _flat(owner_translation)
        if not source or len(source) != len(target):
            return 0
        added = 0
        with self.lock:
            for s, t in zip(source, target):
                if not eligible(s) or not eligible(t):
                    continue
                k = key(src, dst, s)
                entry = self.entries.get(k)
                if entry is None:
                    if len(self.entries) >= MAX_ENTRIES:
                        break
                    self.entries[k] = {"t": t, "n": 1, "at": now_iso()}
                    added += 1
                elif entry["t"] != t:
                    # Владелец перевёл ту же фразу иначе — верим последней правке.
                    self.entries[k] = {"t": t, "n": entry.get("n", 1) + 1, "at": now_iso()}
                else:
                    entry["n"] = entry.get("n", 1) + 1
            self._save()
        return added

    def lookup(self, src, dst, text):
        """Перевод целиком из памяти или None, если хоть одной фразы нет."""
        lines = segments(text)
        if not any(lines):
            return None
        out = []
        with self.lock:
            for parts in lines:
                translated = []
                for s in parts:
                    entry = self.entries.get(key(src, dst, s)) if eligible(s) else None
                    if entry is None:
                        return None
                    translated.append(entry["t"])
                out.append(" ".join(translated))
        return "\n".join(out)

    def forget_all(self):
        with self.lock:
            count = len(self.entries)
            self.entries = {}
            self._save()
            return count

    def status(self):
        with self.lock:
            return {"phrases": len(self.entries), "quarantined": self.quarantined}
