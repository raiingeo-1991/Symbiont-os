"""Small pure helpers shared by the Symbiont core (extracted from symbiont_core.py)."""

from __future__ import annotations

import hashlib
import json
import os
import socket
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

def clean_input(raw: str) -> str:
    raw = raw.strip()
    while raw.startswith(">"): raw = raw[1:].strip()
    low = raw.lower()
    if low.startswith("sym>"): raw = raw[4:].strip()
    elif low.startswith("sym "): raw = raw[4:].strip()
    elif low == "sym": raw = ""
    return raw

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
