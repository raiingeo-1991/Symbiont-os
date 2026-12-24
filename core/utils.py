"""Small pure helpers shared by the Symbiont core (extracted from symbiont_core.py)."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List


def now_iso(): return datetime.now(timezone.utc).isoformat()

def unix_time(): return time.time()

def parse_iso(s):
    try: return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception: return datetime.now(timezone.utc)

def seconds_ago(iso_str):
    try: return (datetime.now(timezone.utc) - parse_iso(iso_str)).total_seconds()
    except Exception: return 0.0

def human_ago(sec):
    if sec < 60: return f"{int(sec)} сек назад"
    if sec < 3600: return f"{int(sec / 60)} мин назад"
    if sec < 86400: return f"{int(sec / 3600)} ч назад"
    return f"{int(sec / 86400)} дн назад"

def canonical_json(v): return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def digest(v): return hashlib.sha256(canonical_json(v).encode("utf-8")).hexdigest()

def atomic_write(path: Path, data: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    tmp.replace(path)
    # Persist the directory entry update where the platform supports it.
    directory_fd = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        directory_fd = os.open(str(path.parent), flags)
        os.fsync(directory_fd)
    except OSError:
        # Some Android/filesystem combinations do not expose directory fsync.
        pass
    finally:
        if directory_fd is not None:
            os.close(directory_fd)

def whole_text(text) -> str:
    """Без обломков букв. Терминал мог стереть от «й» один байт из двух: на экране его нет, а записать нельзя."""
    return str(text).encode("utf-8", "ignore").decode("utf-8")


def erase_whole_letters(stream=None):
    """Чтобы Backspace стирал русскую букву целиком: Ubuntu внутри Windows запускается без этого признака."""
    try:
        import termios
        place = (stream or sys.stdin).fileno()
        mode = termios.tcgetattr(place)
        whole = getattr(termios, "IUTF8", 0o40000 if sys.platform.startswith(("linux", "android")) else 0)
        if whole and not mode[0] & whole:
            mode[0] |= whole
            termios.tcsetattr(place, termios.TCSANOW, mode)
    except Exception:
        pass                # не терминал или другая система: обломки всё равно уберёт whole_text


def clean_input(raw: str) -> str:
    raw = whole_text(raw).strip()
    while raw.startswith(">"): raw = raw[1:].strip()
    low = raw.lower()
    if low.startswith("sym>"): raw = raw[4:].strip()
    elif low.startswith("sym "): raw = raw[4:].strip()
    elif low == "sym": raw = ""
    return raw

def terminal_safe(text: str) -> str:
    """Текст от клиентов и моделей — для показа владельцу в терминале.

    Управляющие символы (ESC-последовательности очищают экран или подделывают
    строки) и символы смены направления текста (U+202E и т. п. переставляют
    буквы на экране) заменяются на «�». Переносы строк и табуляция остаются.
    """
    import unicodedata
    out = []
    for ch in str(text):
        if ch in "\n\t":
            out.append(ch)
        elif unicodedata.category(ch) == "Cc" or ch in _BIDI_CONTROLS:
            out.append("\ufffd")
        else:
            out.append(ch)
    return "".join(out)


_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
                           "\u2066\u2067\u2068\u2069")


def clamp(v, lo=0.0, hi=1.0): return max(lo, min(hi, float(v)))

def broadcast_targets() -> List[str]:
    out = {"<broadcast>", "255.255.255.255"}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]; s.close()
        parts = ip.split(".")
        if len(parts) == 4: out.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
    except Exception: pass
    return list(out)


def quarantine_file(path: Path) -> Path:
    """Move a damaged file aside instead of overwriting it; return its new path.

    The original bytes are kept next to the file as <name>.corrupt-<UTC time>,
    so nothing the owner had is silently destroyed.
    """
    path = Path(path)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    os.replace(path, target)
    return target


def sqlite_quick_check(path: Path):
    """Return None if an existing SQLite file passes quick_check, else a short reason.

    Opens the database read-only; never creates or changes it.
    """
    import sqlite3
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = connection.execute("PRAGMA quick_check").fetchall()
        finally:
            connection.close()
    except sqlite3.DatabaseError as exc:
        return f"{type(exc).__name__}: {exc}"
    result = [str(row[0]) for row in rows]
    return None if result == ["ok"] else "; ".join(result[:3])
