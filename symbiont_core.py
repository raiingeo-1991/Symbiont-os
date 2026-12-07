#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SYMBIONT CORE v11.0
Симбиоз и Мир.
"""

from __future__ import annotations

import base64
import copy
from collections import deque
import hashlib
import hmac
import json
import math
import os
import secrets
import socket
import struct
import sqlite3
import threading
import time
import urllib.request
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

try:
    from local_reasoning_adapter import infer_rule_state, rule_subject, state_subject
except Exception:
    infer_rule_state = None

try:
    from core.continuity.shadow import ContinuityShadow
    from core.continuity.body import BodyIdentity
    from core.sss.sis_witness import PersistentWitness
except Exception:
    ContinuityShadow = None
    BodyIdentity = None
    PersistentWitness = None

try:
    from core.sss.immune_memory import ImmuneMemory
except Exception:
    ImmuneMemory = None

try:
    from core.sss.sis_integrity import SISIntegrity
except Exception:
    SISIntegrity = None

try:
    from experiments.active_immunity.immune_cycle import ImmuneCycle
except Exception:
    ImmuneCycle = None

try:
    from core.security import SMSA, get_secure_settlement
except Exception:
    SMSA = None
    get_secure_settlement = None

try:
    from core.memory_v2_runtime import MemoryV2Runtime
except Exception:
    MemoryV2Runtime = None

try:
    from core.memory_integrity import MemoryIntegrity
except Exception:
    MemoryIntegrity = None

try:
    from core.lifecycle import BackgroundLifecycle
except Exception:
    BackgroundLifecycle = None

try:
    from core.node_identity import NodeIdentity, get_node_identity
except Exception:
    NodeIdentity = None
    get_node_identity = None

try:
    from core.crypto_protocol import SCP1
except Exception:
    SCP1 = None

try:
    from core.node_handshake import NodeHandshake
except Exception:
    NodeHandshake = None

try:
    from core.security_bootstrap import SecurityBootstrap
except Exception:
    SecurityBootstrap = None

try:
    from core.scp1_zerotrust import get_scp1_zerotrust
except Exception:
    get_scp1_zerotrust = None

try:
    from core.peer_security import get_peer_security
except Exception:
    get_peer_security = None

try:
    from tsk import TrustedSecurityKernel, TSKError
except Exception:
    TrustedSecurityKernel = None
    TSKError = Exception

SMSA_PERMISSION_MAP = {
    "microphone": "microphone.listen",
    "camera": "camera.read",
    "sensor_read": "sensor.read",
    "location_read": "location.read",
    "network_send": "network.send",
    "network_receive": "network.receive",
    "payment_execute": "payment.execute",
    "file_write": "file.write",
    "external_ai": "external_ai.call",
    "task_execution": "task.execute",
    # ambient_listen is an internal Listener control, not microphone access.
}
try:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from core.body import get_body
    BODY = get_body()
except Exception:
    BODY = None

CORE_VERSION = "11.0"

try:
    from core.llm_openai import OpenAIProvider
except Exception:
    OpenAIProvider = None
ROOT_DIR = Path("symbiont_data")
MAX_MEMORY_RESULTS = 12
DEFAULT_FOOD_BUDGET = 10.0
CURRENCY = "SYM"
DECAY_PER_DAY = 0.15
DECAY_MIN_WEIGHT = 1.5
RECALL_BOOST = 0.3
DEFAULT_LLM_URL = "http://localhost:11434"
DEFAULT_LLM_MODEL = "llama3.2"
LISTEN_MIN_LENGTH = 4
LISTEN_DEBOUNCE_SEC = 0.5
P2P_UDP_PORT = 50999
P2P_TCP_PORT = 51000
P2P_BROADCAST_INTERVAL = 5.0
P2P_PEER_TIMEOUT = 30.0
BATTERY_MIN = 15.0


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


# ============================================================
# RECOVERY PHRASE
# ============================================================

WORDLIST = [
    "alpha","beacon","cipher","delta","echo","forge","gamma","helix",
    "ion","jade","kernel","lunar","mirror","nova","orbit","prism",
    "quantum","ridge","signal","torch","umbra","vector","wave","xenon",
    "yield","zenith","anchor","bridge","crystal","dawn","ember","flux",
    "grove","harbor","iris","jewel","keystone","lattice","moss","nexus",
    "oak","pulse","quill","raven","stone","tide","unity","vale",
    "willow","axiom","blade","coral","drift","eagle","frost","glow",
    "haze","ivory","kite","loom","mint","north","opal","pine",
    "quartz","reef","sage","thorn","ultra","vortex","wind","xray",
    "yarn","zinc","arc","bolt","cove","dune","edge","fern",
    "gale","hill","isle","knoll","lake","mesa","nest","oasis",
    "peak","quarry","summit","trail",
]

def generate_recovery_phrase(words=12):
    chosen = [secrets.choice(WORDLIST) for _ in range(max(8, words))]
    raw = " ".join(chosen)
    chk = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4]
    return f"{raw} {chk}"

def validate_recovery_phrase(phrase):
    parts = phrase.strip().lower().split()
    if len(parts) < 9: return False
    body, chk = " ".join(parts[:-1]), parts[-1]
    expected = hashlib.sha256(body.encode("utf-8")).hexdigest()[:4]
    return hmac.compare_digest(expected, chk)

def derive_master_seed(phrase, owner_salt="symbiont-v11"):
    normalized = " ".join(phrase.strip().lower().split())
    salt = (owner_salt + "|identity").encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", normalized.encode("utf-8"), salt, 120_000, dklen=32)

def derive_identity(master_seed):
    def h(label):
        return hmac.new(master_seed, label.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "symbiont_id": "sym-" + h("node_id")[:16],
        "public_key": h("public_key"),
        "secret_key": h("secret_key"),
    }


# ============================================================
# EVENT JOURNAL
# ============================================================

class EventJournal:
    """Append-only hash-chained journal that fails closed on corruption.

    The hash chain detects accidental/tamper changes only when the attacker
    cannot rewrite the complete chain. It is not a signature or trust anchor.
    """

    GENESIS_HASH = "0" * 64

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self._listeners = []
        self._listener_error_count = 0
        self._last_listener_error = None
        self._integrity_error = None
        self._verified_stat = None
        self._event_count = 0
        self._last_event_hash = self._last_hash()

    def add_listener(self, listener, replay_existing=False):
        """Register an observer, optionally replaying verified history."""
        with self.lock:
            if replay_existing:
                valid, _ = self.verify()
                if not valid:
                    raise ValueError(
                        "Core EventJournal integrity check failed; refusing replay"
                    )
                for event in self.all_events():
                    listener(event)

            if listener not in self._listeners:
                self._listeners.append(listener)
            return listener

    def remove_listener(self, listener):
        """Unregister an observer; return whether it was registered."""
        with self.lock:
            try:
                self._listeners.remove(listener)
            except ValueError:
                return False
            return True

    def _read_verified_events(self):
        events = []
        previous = self.GENESIS_HASH
        if not self.path.exists():
            return events
        with self.path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise ValueError(
                        f"Malformed EventJournal line {line_number}"
                    ) from exc
                if not isinstance(event, dict):
                    raise ValueError(f"Invalid EventJournal record at line {line_number}")
                if event.get("previous") != previous:
                    raise ValueError(f"EventJournal chain break at line {line_number}")
                saved_hash = event.get("hash")
                unsigned = dict(event)
                unsigned.pop("hash", None)
                if not isinstance(saved_hash, str) or digest(unsigned) != saved_hash:
                    raise ValueError(f"EventJournal hash mismatch at line {line_number}")
                previous = saved_hash
                events.append(event)
        return events

    def _last_hash(self):
        try:
            events = self._read_verified_events()
            self._event_count = len(events)
            self._verified_stat = self._stat_signature()
        except (OSError, ValueError) as exc:
            self._integrity_error = f"{type(exc).__name__}: {exc}"
            return self.GENESIS_HASH
        return events[-1].get("hash", self.GENESIS_HASH) if events else self.GENESIS_HASH

    def _stat_signature(self):
        try:
            stat = self.path.stat()
            # Detect ordinary in-place rewrites even when size and mtime are restored.
            return (
                stat.st_dev,
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                getattr(stat, "st_ctime_ns", int(stat.st_ctime * 1_000_000_000)),
            )
        except FileNotFoundError:
            return (0, 0)

    def _process_lock(self, exclusive=True):
        """Return an OS-level lock context for cooperating processes."""
        class _Lock:
            def __init__(self, path, exclusive):
                self.path = path
                self.exclusive = exclusive
                self.stream = None
            def __enter__(self):
                if fcntl is not None:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self.stream = self.path.open("a+")
                    mode = fcntl.LOCK_EX if self.exclusive else fcntl.LOCK_SH
                    fcntl.flock(self.stream.fileno(), mode)
                return self
            def __exit__(self, exc_type, exc, tb):
                if self.stream is not None:
                    try:
                        fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
                    finally:
                        self.stream.close()
        return _Lock(self.path.with_suffix(self.path.suffix + ".lock"), exclusive)

    def append(self, event_type, payload):
        with self.lock, self._process_lock(exclusive=True):
            # Refresh from disk while holding the process lock. This prevents
            # two independent Core processes from appending the same predecessor.
            current_stat = self._stat_signature()
            if self._integrity_error is not None or self._verified_stat != current_stat:
                try:
                    events = self._read_verified_events()
                    self._last_event_hash = events[-1]["hash"] if events else self.GENESIS_HASH
                    self._event_count = len(events)
                    self._verified_stat = self._stat_signature()
                    self._integrity_error = None
                except (OSError, ValueError) as exc:
                    self._integrity_error = f"{type(exc).__name__}: {exc}"
                    raise ValueError(
                        "EventJournal is corrupt; append disabled: " + self._integrity_error
                    ) from exc
            event = {
                "event_id": uuid.uuid4().hex,
                "time": now_iso(),
                "type": event_type,
                "payload": payload,
                "previous": self._last_event_hash,
            }
            event["hash"] = digest(event)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(canonical_json(event) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

            self._last_event_hash = event["hash"]
            self._event_count += 1
            self._verified_stat = self._stat_signature()
            for listener in tuple(self._listeners):
                try:
                    listener(event)
                except Exception as exc:
                    self._listener_error_count += 1
                    self._last_listener_error = {
                        "listener": getattr(listener, "__qualname__", type(listener).__name__),
                        "event_id": event.get("event_id"),
                        "event_type": event.get("type"),
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    }
            return event

    def verify(self):
        with self.lock, self._process_lock(exclusive=False):
            current_stat = self._stat_signature()
            if (
                self._integrity_error is None
                and self._verified_stat == current_stat
            ):
                return True, self._event_count
            try:
                events = self._read_verified_events()
            except (OSError, ValueError) as exc:
                self._integrity_error = f"{type(exc).__name__}: {exc}"
                return False, 0
            self._integrity_error = None
            self._event_count = len(events)
            self._last_event_hash = events[-1]["hash"] if events else self.GENESIS_HASH
            self._verified_stat = self._stat_signature()
            return True, self._event_count

    def all_events(self):
        with self.lock, self._process_lock(exclusive=False):
            try:
                events = self._read_verified_events()
            except (OSError, ValueError) as exc:
                self._integrity_error = f"{type(exc).__name__}: {exc}"
                raise ValueError(
                    "EventJournal integrity check failed; refusing partial history"
                ) from exc
            self._integrity_error = None
            self._event_count = len(events)
            self._last_event_hash = events[-1]["hash"] if events else self.GENESIS_HASH
            self._verified_stat = self._stat_signature()
            return events


# ============================================================
# LLM
# ============================================================

class LLMProvider:
    name = "base"
    def is_available(self): return False
    def chat(self, messages, timeout=60.0): return None
    def list_models(self): return []


class OllamaProvider(LLMProvider):
    name = "ollama"
    def __init__(self, url=DEFAULT_LLM_URL, model=DEFAULT_LLM_MODEL):
        self.url = url.rstrip("/"); self.model = model

    def _post(self, path, payload, timeout):
        try:
            req = urllib.request.Request(self.url + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception: return None

    def _get(self, path, timeout=5.0):
        try:
            req = urllib.request.Request(self.url + path, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception: return None

    def is_available(self): return self._get("/api/tags", timeout=3.0) is not None

    def list_models(self):
        d = self._get("/api/tags")
        if not d: return []
        return [m.get("name", "?") for m in d.get("models", [])]

    def chat(self, messages, timeout=60.0):
        payload = {"model": self.model, "messages": messages, "stream": False}
        d = self._post("/api/chat", payload, timeout)
        if not d: return None
        return d.get("message", {}).get("content", "")


# ============================================================
# AGENT PROFILE
# ============================================================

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
        self.path = path; self.lock = threading.RLock(); self.data = self._load()

    def _default(self):
        return {"name": "Сим", "aliases": ["сим", "symb", "sym", "часы", "очки"],
                "style": "warm", "role": "ANALYST", "traits": {}}

    def _load(self):
        with self.lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    base = self._default(); base.update(raw); return base
                except Exception: pass
            default = self._default()
            atomic_write(self.path, json.dumps(default, ensure_ascii=False, indent=2))
            return default

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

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


# ============================================================
# IDENTITY
# ============================================================

class IdentityError(RuntimeError):
    """Identity is damaged or cannot be safely loaded."""


class Identity:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.data = None
        self.recovery_phrase = None
        self._load_or_create()

    @staticmethod
    def _validate_data(data):
        if not isinstance(data, dict) or data.get("version") != 1:
            raise IdentityError("Unsupported or invalid identity format")
        for key in ("symbiont_id", "public_key", "created_at"):
            value = data.get(key)
            if not isinstance(value, str) or not value.strip():
                raise IdentityError(f"Missing or invalid identity field: {key}")
        if not data["symbiont_id"].startswith("sym-"):
            raise IdentityError("Invalid symbiont_id")
        public_key = data["public_key"]
        if (len(public_key) != 64 or
                any(c not in "0123456789abcdefABCDEF" for c in public_key)):
            raise IdentityError("Invalid identity public_key")

    def _load_or_create(self):
        with self.lock:
            marker = self.path.with_name(self.path.name + ".restore.pending")
            if marker.exists():
                raise IdentityError(
                    "Interrupted Identity recovery detected; "
                    "run explicit recovery with --restore"
                )

            secret_path = self.path.with_name("secret.key")
            if self.path.exists():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._validate_data(data)
                    secret = secret_path.read_text(encoding="utf-8").strip()
                    if (len(secret) != 64 or
                            any(c not in "0123456789abcdefABCDEF" for c in secret)):
                        raise ValueError("Invalid secret.key format")
                except Exception as exc:
                    raise IdentityError(
                        "Existing Identity is damaged or incomplete; "
                        f"refusing to create a replacement: {exc}"
                    ) from exc
                self.data = data
                return

            if secret_path.exists():
                raise IdentityError(
                    "secret.key exists without identity.json; "
                    "refusing to overwrite possible identity data"
                )
            self._create()

    @staticmethod
    def _commit_recovery(path, data, secret_key):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        secret_path = path.with_name("secret.key")
        marker = path.with_name(path.name + ".restore.pending")
        identity_tmp = path.with_name(path.name + ".restore.tmp")
        secret_tmp = secret_path.with_name("secret.key.restore.tmp")

        def stage(target, content):
            with target.open("w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())

        stage(identity_tmp, json.dumps(data, ensure_ascii=False, indent=2))
        stage(secret_tmp, secret_key)
        atomic_write(marker, json.dumps({
            "operation": "identity_recovery",
            "status": "in_progress",
        }))

        # If either replacement fails, the marker keeps normal startup closed.
        os.replace(secret_tmp, secret_path)
        os.replace(identity_tmp, path)
        marker.unlink()

        try:
            directory_fd = os.open(
                str(path.parent),
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass

    @classmethod
    def restore_at_path(cls, path, phrase):
        if not validate_recovery_phrase(phrase):
            return False
        ids = derive_identity(derive_master_seed(phrase))
        data = {
            "version": 1,
            "symbiont_id": ids["symbiont_id"],
            "public_key": ids["public_key"],
            "created_at": now_iso(),
            "restored_at": now_iso(),
        }
        cls._validate_data(data)
        cls._commit_recovery(Path(path), data, ids["secret_key"])
        return True

    def _create(self):
        phrase = generate_recovery_phrase(12)
        ids = derive_identity(derive_master_seed(phrase))
        self.data = {
            "version": 1,
            "symbiont_id": ids["symbiont_id"],
            "public_key": ids["public_key"],
            "created_at": now_iso(),
        }
        self.recovery_phrase = phrase
        self._save()
        atomic_write(self.path.with_name("secret.key"), ids["secret_key"])

    def _save(self):
        atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def restore_from_phrase(self, phrase):
        with self.lock:
            if not self.restore_at_path(self.path, phrase):
                return False
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            self.recovery_phrase = None
            return True

    def secret_key(self):
        p = self.path.with_name("secret.key")
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""

    def id(self): return self.data["symbiont_id"]
    def public_key(self): return self.data.get("public_key", "")

    def sign(self, payload):
        clean = {k: v for k, v in payload.items() if k != "signature"}
        raw = canonical_json(clean).encode("utf-8")
        return hmac.new(self.secret_key().encode("utf-8"), raw, hashlib.sha256).hexdigest()

    def verify(self, payload, signature, public_key):
        return bool(signature) and len(signature) >= 32


# ============================================================
# DEVICES
# ============================================================

class DeviceRegistry:
    def __init__(self, path, symbiont_id, inactive_threshold=300.0):
        self.path = path; self.symbiont_id = symbiont_id
        self.inactive_threshold = inactive_threshold
        self.lock = threading.RLock(); self.data = self._load()

    def _default(self):
        did = uuid.uuid4().hex[:10]
        return {"this_device_id": did, "primary_device_id": did,
                "devices": {did: {"label": "primary-init", "first_seen": now_iso(), "last_seen": now_iso()}},
                "last_owner_activity": unix_time(), "auto_handover_enabled": True}

    def _load(self):
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                base = self._default(); base.update(d)
                if base["this_device_id"] not in base.get("devices", {}):
                    base.setdefault("devices", {})[base["this_device_id"]] = {
                        "label": "restored", "first_seen": now_iso(), "last_seen": now_iso()}
                return base
            except Exception: pass
        return self._default()

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def touch_owner(self):
        with self.lock: self.data["last_owner_activity"] = unix_time(); self.save()

    def idle_seconds(self):
        with self.lock: return unix_time() - float(self.data.get("last_owner_activity", unix_time()))

    def owner_inactive(self): return self.idle_seconds() >= self.inactive_threshold
    def this_device(self): return self.data["this_device_id"]
    def primary_device(self): return self.data.get("primary_device_id", self.data["this_device_id"])
    def is_primary(self): return self.this_device() == self.primary_device()

    def owner_handover(self, target):
        with self.lock:
            if target not in self.data.get("devices", {}):
                return False, f"Устройство {target} неизвестно"
            old = self.data["primary_device_id"]; self.data["primary_device_id"] = target
            self.data["last_owner_activity"] = unix_time(); self.save()
            return True, f"Primary: {old} → {target}"

    def register_device(self, did, label=""):
        with self.lock:
            devs = self.data.setdefault("devices", {})
            if did not in devs:
                devs[did] = {"label": label or did, "first_seen": now_iso(), "last_seen": now_iso()}
            else:
                devs[did]["last_seen"] = now_iso()
                if label: devs[did]["label"] = label
            self.save()

    def status(self):
        with self.lock:
            return {"this_device": self.this_device(), "primary_device": self.primary_device(),
                    "is_primary": self.is_primary(), "idle_sec": round(self.idle_seconds(), 1),
                    "inactive": self.owner_inactive(), "devices": list(self.data.get("devices", {}).keys())}


# ============================================================
# MEMORY
# ============================================================

@dataclass
class MemoryRecord:
    memory_id: str; text: str; kind: str; importance: int
    created_at: str; updated_at: str; source: str = "internal"
    project: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    recall_count: int = 0
    last_recall: Optional[str] = None

    def export(self): return asdict(self)


class MemoryVault:
    def __init__(self, path, journal):
        self.path = path; self.journal = journal; self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._outbox_needs_reconcile = True
        self._initialize()

    def _initialize(self):
        with self.lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY, text TEXT NOT NULL, kind TEXT NOT NULL,
                    importance INTEGER NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, source TEXT NOT NULL, project TEXT,
                    tags TEXT NOT NULL, metadata TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_m_kind ON memories(kind);
                CREATE INDEX IF NOT EXISTS idx_m_imp ON memories(importance);
                CREATE INDEX IF NOT EXISTS idx_m_created ON memories(created_at);
                CREATE TABLE IF NOT EXISTS links (
                    from_id TEXT NOT NULL, to_id TEXT NOT NULL, kind TEXT NOT NULL,
                    strength REAL NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY (from_id, to_id, kind)
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    message_id TEXT PRIMARY KEY, role TEXT NOT NULL,
                    text TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS night_reports (
                    report_id TEXT PRIMARY KEY, report_date TEXT NOT NULL,
                    text TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ambient_log (
                    ambient_id TEXT PRIMARY KEY, text TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS journal_outbox (
                    outbox_id TEXT PRIMARY KEY, event_type TEXT NOT NULL,
                    payload TEXT NOT NULL, created_at TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0
                );
            """)
            self.db.commit(); self._migrate()

    def _fts5_available(self):
        """Return True when the bundled SQLite supports FTS5."""
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.symbiont_fts5_probe USING fts5(x)")
            self.db.execute("DROP TABLE IF EXISTS temp.symbiont_fts5_probe")
            return True
        except Exception:
            return False

    def _fts_rebuild(self):
        """Rebuild the FTS index from the canonical memories table."""
        if not self.fts_available:
            return
        self.db.execute("DELETE FROM memory_fts")
        self.db.execute(
            "INSERT INTO memory_fts(memory_id, text, kind, project, tags, metadata) "
            "SELECT memory_id, text, kind, COALESCE(project, ''), tags, metadata FROM memories"
        )

    def _migrate(self):
        with self.lock:
            try: cols = {r["name"] for r in self.db.execute("PRAGMA table_info(memories)").fetchall()}
            except Exception: cols = set()
            if "recall_count" not in cols:
                try: self.db.execute("ALTER TABLE memories ADD COLUMN recall_count INTEGER NOT NULL DEFAULT 0")
                except Exception: pass
            if "last_recall" not in cols:
                try: self.db.execute("ALTER TABLE memories ADD COLUMN last_recall TEXT")
                except Exception: pass

            self.fts_available = self._fts5_available()
            if self.fts_available:
                try:
                    self.db.execute(
                        "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
                        "memory_id UNINDEXED, text, kind, project, tags, metadata, "
                        "tokenize='unicode61 remove_diacritics 2'"
                        ")"
                    )
                    memory_count = int(self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
                    fts_count = int(self.db.execute("SELECT COUNT(*) FROM memory_fts").fetchone()[0])
                    if memory_count != fts_count:
                        self._fts_rebuild()
                except Exception:
                    self.fts_available = False
            self.db.commit()
        self._flush_journal_outbox()

    def _flush_journal_outbox(self, reconcile=False):
        """Deliver committed memory events; scan history only during recovery."""
        self.last_outbox_error = None
        with self.lock:
            pending = self.db.execute(
                "SELECT outbox_id, event_type, payload FROM journal_outbox "
                "WHERE delivered = 0 ORDER BY created_at, outbox_id"
            ).fetchall()
        if not pending:
            self._outbox_needs_reconcile = False
            return
        try:
            existing_memory_ids = set()
            if reconcile or self._outbox_needs_reconcile:
                valid, _ = self.journal.verify()
                if not valid:
                    raise ValueError("EventJournal integrity check failed")
                existing_memory_ids = {
                    str(event.get("payload", {}).get("memory_id"))
                    for event in self.journal.all_events()
                    if event.get("type") == "memory.created"
                    and isinstance(event.get("payload"), dict)
                }
            with self.lock:
                for row in pending:
                    payload = json.loads(row["payload"])
                    memory_id = str(payload.get("memory_id", ""))
                    if memory_id not in existing_memory_ids:
                        self.journal.append(row["event_type"], payload)
                        existing_memory_ids.add(memory_id)
                    self.db.execute(
                        "UPDATE journal_outbox SET delivered = 1 WHERE outbox_id = ?",
                        (row["outbox_id"],),
                    )
                self.db.commit()
            self._outbox_needs_reconcile = False
        except Exception as exc:
            self._outbox_needs_reconcile = True
            self.last_outbox_error = f"{type(exc).__name__}: {exc}"

    def journal_outbox_status(self):
        with self.lock:
            row = self.db.execute(
                "SELECT COUNT(*) AS pending FROM journal_outbox WHERE delivered = 0"
            ).fetchone()
        return {"pending": int(row["pending"]), "last_error": self.last_outbox_error}

    def _decay(self, row):
        try: imp = float(row["importance"]); rc = float(row["recall_count"] or 0) * RECALL_BOOST
        except Exception: imp = float(row["importance"]); rc = 0.0
        age = seconds_ago(row["created_at"]) / 86400.0
        return max(0.0, imp + rc - age * DECAY_PER_DAY)

    def remember(self, text, kind="general", importance=5, project=None,
                 tags=None, source="internal", metadata=None):
        if not text or not text.strip(): raise ValueError("Пустая память")
        importance = max(1, min(10, int(importance)))
        mem_id = "mem-" + uuid.uuid4().hex; ts = now_iso()
        tags_json = json.dumps(list(tags or []), ensure_ascii=False)
        metadata_json = json.dumps(dict(metadata or {}), ensure_ascii=False)
        with self.lock:
            try:
                self.db.execute("BEGIN")
                self.db.execute(
                    "INSERT INTO memories (memory_id, text, kind, importance, created_at, updated_at, source, project, tags, metadata, recall_count) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                    (mem_id, text.strip(), kind, importance, ts, ts, source, project, tags_json, metadata_json))
                if self.fts_available:
                    self.db.execute(
                        "INSERT INTO memory_fts(memory_id, text, kind, project, tags, metadata) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (mem_id, text.strip(), kind, project or "", tags_json, metadata_json))
                event_payload = {
                    "memory_id": mem_id, "kind": kind, "importance": importance
                }
                self.db.execute(
                    "INSERT INTO journal_outbox "
                    "(outbox_id, event_type, payload, created_at, delivered) "
                    "VALUES (?, ?, ?, ?, 0)",
                    (mem_id, "memory.created", json.dumps(event_payload, ensure_ascii=False), ts),
                )
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        self._flush_journal_outbox()
        return mem_id

    def import_record(self, record):
        """Import one canonical memory while preserving its identity and fields.

        Returns ``inserted``, ``already_exists`` or ``conflict``. Recall
        counters are local usage statistics and are not part of conflict
        identity; all other persisted memory fields must match on a retry.
        """
        if isinstance(record, MemoryRecord):
            data = record.export()
        elif isinstance(record, dict):
            data = dict(record)
        else:
            raise TypeError("record must be MemoryRecord or dict")

        required = ("memory_id", "text", "kind", "importance", "created_at", "updated_at", "source")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError("Missing memory fields: " + ", ".join(missing))

        memory_id = data["memory_id"]
        text_value = data["text"]
        kind = data["kind"]
        source = data["source"]
        importance = data["importance"]
        created_at = data["created_at"]
        updated_at = data["updated_at"]
        project = data.get("project")
        tags = data.get("tags", [])
        metadata = data.get("metadata", {})
        recall_count = data.get("recall_count", 0)
        last_recall = data.get("last_recall")

        if not isinstance(memory_id, str) or not memory_id.strip():
            raise ValueError("Invalid memory_id")
        if not isinstance(text_value, str) or not text_value.strip():
            raise ValueError("Invalid memory text")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("Invalid memory kind")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Invalid memory source")
        if isinstance(importance, bool) or not isinstance(importance, int) or not 1 <= importance <= 10:
            raise ValueError("Invalid memory importance")
        if not isinstance(created_at, str) or not created_at.strip():
            raise ValueError("Invalid created_at")
        if not isinstance(updated_at, str) or not updated_at.strip():
            raise ValueError("Invalid updated_at")
        if project is not None and not isinstance(project, str):
            raise ValueError("Invalid memory project")
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise ValueError("Invalid memory tags")
        if not isinstance(metadata, dict):
            raise ValueError("Invalid memory metadata")
        if isinstance(recall_count, bool) or not isinstance(recall_count, int) or recall_count < 0:
            raise ValueError("Invalid recall_count")
        if last_recall is not None and not isinstance(last_recall, str):
            raise ValueError("Invalid last_recall")

        tags_json = json.dumps(tags, ensure_ascii=False, sort_keys=True)
        metadata_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        values = (
            memory_id, text_value, kind, importance, created_at,
            updated_at, source, project, tags_json, metadata_json,
        )

        with self.lock:
            try:
                self.db.execute("BEGIN")
                existing = self.db.execute(
                    "SELECT * FROM memories WHERE memory_id = ?", (memory_id,)
                ).fetchone()
                if existing is not None:
                    existing_values = (
                        existing["memory_id"], existing["text"], existing["kind"],
                        int(existing["importance"]), existing["created_at"],
                        existing["updated_at"], existing["source"], existing["project"],
                        json.dumps(json.loads(existing["tags"]), ensure_ascii=False, sort_keys=True),
                        json.dumps(json.loads(existing["metadata"]), ensure_ascii=False, sort_keys=True),
                    )
                    self.db.commit()
                    return {"status": "already_exists" if existing_values == values else "conflict",
                            "memory_id": memory_id}

                self.db.execute(
                    "INSERT INTO memories (memory_id, text, kind, importance, created_at, updated_at, source, project, tags, metadata, recall_count, last_recall) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values + (recall_count, last_recall),
                )
                if self.fts_available:
                    self.db.execute(
                        "INSERT INTO memory_fts(memory_id, text, kind, project, tags, metadata) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (memory_id, text_value, kind, project or "", tags_json, metadata_json),
                    )
                event_payload = {"memory_id": memory_id, "kind": kind, "importance": importance}
                self.db.execute(
                    "INSERT INTO journal_outbox (outbox_id, event_type, payload, created_at, delivered) "
                    "VALUES (?, ?, ?, ?, 0)",
                    ("memory-import-" + uuid.uuid4().hex, "memory.created",
                     json.dumps(event_payload, ensure_ascii=False), now_iso()),
                )
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

        self._flush_journal_outbox()
        return {"status": "inserted", "memory_id": memory_id}

    def get_by_id(self, memory_id):
        """Return one canonical memory without changing recall statistics."""
        if not memory_id:
            return None
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM memories WHERE memory_id = ?",
                (str(memory_id),),
            ).fetchone()
        return self._to_record(row) if row is not None else None

    def mark_recall(self, memory_id):
        with self.lock:
            try:
                self.db.execute("UPDATE memories SET recall_count = recall_count + 1, last_recall = ? WHERE memory_id = ?",
                                (now_iso(), memory_id))
                self.db.commit()
            except Exception: pass

    def link(self, from_id, to_id, kind, strength):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO links (from_id, to_id, kind, strength, created_at) VALUES (?, ?, ?, ?, ?)",
                            (from_id, to_id, kind, float(strength), now_iso()))
            self.db.commit()

    def links_of(self, mem_id):
        with self.lock:
            rows = self.db.execute("SELECT * FROM links WHERE from_id = ? OR to_id = ?", (mem_id, mem_id)).fetchall()
        return [dict(r) for r in rows]

    def _fts_query(self, query):
        # FTS5 MATCH is deliberately built from simple prefix tokens so normal
        # conversational text does not accidentally become FTS syntax.
        import re
        tokens = re.findall(r"[\w\u0400-\u04ff]{2,}", str(query).lower(), flags=re.UNICODE)
        return " OR ".join(f'"{t}"*' for t in tokens[:12])

    def _ranking_boost(self, row, exact_query=""):
        kind = str(row["kind"] or "").lower()
        boost = 0.0
        if kind == "principle": boost += 4.0
        elif kind == "preference": boost += 2.5
        elif kind == "open_loop": boost += 3.0
        if exact_query and exact_query.lower() in str(row["text"]).lower():
            boost += 5.0
        # A recently recalled memory is more useful, but this stays below the
        # semantic-kind boosts so identity/open-loop memories remain visible.
        boost += min(float(row["recall_count"] or 0) * RECALL_BOOST, 3.0)
        return boost

    def search(self, query, limit=MAX_MEMORY_RESULTS, min_weight=DECAY_MIN_WEIGHT):
        fts_query = self._fts_query(query)

        with self.lock:
            if self.fts_available and fts_query:
                rows = self.db.execute(
                    "SELECT m.*, bm25(memory_fts, 0.0, 6.0, 2.5, 1.5, 0.5) AS fts_score "
                    "FROM memory_fts JOIN memories m ON m.memory_id = memory_fts.memory_id "
                    "WHERE memory_fts MATCH ? ORDER BY fts_score LIMIT 500",
                    (fts_query,),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM memories "
                    "ORDER BY importance DESC, updated_at DESC LIMIT 500"
                ).fetchall()

        scored = []

        if self.fts_available and fts_query:
            # FTS remains the primary lexical retrieval path.
            candidate_rows = {row["memory_id"]: row for row in rows}

            # Persistent fallback candidates are added even when FTS returned
            # something. This prevents a weak lexical hit from hiding a highly
            # important memory whose wording differs from the query.
            with self.lock:
                fallback_rows = self.db.execute(
                    "SELECT * FROM memories "
                    "ORDER BY importance DESC, updated_at DESC LIMIT 80"
                ).fetchall()

            for row in fallback_rows:
                candidate_rows.setdefault(row["memory_id"], row)

            for row in candidate_rows.values():
                w = self._decay(row)
                if w < min_weight:
                    continue

                raw_bm25 = float(row["fts_score"] or 0.0) if "fts_score" in row.keys() else 0.0

                # Fallback memories have no FTS score. They still participate
                # through decay, importance, memory kind and recall history.
                fts_score = max(
                    0.0,
                    min(10.0, (-raw_bm25) * 1_000_000.0),
                )

                score = fts_score + w + self._ranking_boost(row, query)
                scored.append((score, row))

        else:
            for row in rows:
                w = self._decay(row)
                if w < min_weight:
                    continue

                hay = (
                    str(row["text"]) + " "
                    + str(row["kind"]) + " "
                    + str(row["project"] or "") + " "
                    + str(row["tags"])
                ).lower()

                fts_score = sum(
                    2.0
                    for word in str(query).lower().split()
                    if len(word) >= 2 and word in hay
                )

                if fts_score <= 0:
                    continue

                score = fts_score + w + self._ranking_boost(row, query)
                scored.append((score, row))

        scored.sort(
            key=lambda x: (x[0], x[1]["updated_at"]),
            reverse=True,
        )

        out = []
        for _, row in scored[:limit]:
            self.mark_recall(row["memory_id"])
            out.append(self._to_record(row))

        return out

    def by_kind(self, kind, limit=20, min_weight=DECAY_MIN_WEIGHT):
        kind = str(kind).strip().lower()
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memories WHERE lower(kind) = ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (kind, max(1, int(limit)) * 4)).fetchall()
        weighted = [(self._decay(r) + self._ranking_boost(r), r) for r in rows if self._decay(r) >= min_weight]
        weighted.sort(key=lambda x: (x[0], x[1]["updated_at"]), reverse=True)
        return [self._to_record(r) for _, r in weighted[:limit]]

    def principles(self, limit=10):
        return self.by_kind("principle", limit=limit)

    def preferences(self, limit=10):
        return self.by_kind("preference", limit=limit)

    def open_loops(self, limit=10):
        return self.by_kind("open_loop", limit=limit)

    def important(self, limit=10, min_weight=DECAY_MIN_WEIGHT):
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories ORDER BY importance DESC, updated_at DESC LIMIT 100").fetchall()
        weighted = [(self._decay(r), r) for r in rows if self._decay(r) >= min_weight]
        weighted.sort(key=lambda x: x[0], reverse=True)
        return [self._to_record(r) for _, r in weighted[:limit]]

    def memories_today(self):
        today = datetime.now(timezone.utc).date().isoformat()
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories WHERE created_at LIKE ? ORDER BY created_at ASC", (today + "%",)).fetchall()
        return [self._to_record(r) for r in rows]

    def all_memories(self, limit=500):
        with self.lock:
            if limit is None:
                rows = self.db.execute(
                    "SELECT * FROM memories ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM memories ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._to_record(r) for r in rows]

    def recall_identity(self) -> str:
        priority = {"principle": 4, "preference": 3, "open_loop": 2}
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM memories "
                "WHERE kind IN ('principle','preference','open_loop','dialog','general','experience','ambient') "
                "ORDER BY importance DESC, updated_at DESC LIMIT 80").fetchall()
        if not rows: return "Пока нечего вспомнить о тебе."
        ranked = []
        for r in rows:
            weight = self._decay(r) + priority.get(str(r["kind"]).lower(), 0) * 2.0
            ranked.append((weight, r))
        ranked.sort(key=lambda x: (x[0], x[1]["updated_at"]), reverse=True)
        lines = ["Что я помню о тебе:"]
        for i, (_, r) in enumerate(ranked[:20], 1):
            sec = seconds_ago(r["created_at"])
            kind = str(r["kind"])
            lines.append(f"  [{i}] [{kind}] ({human_ago(sec)}) {r['text'][:160]}")
        return "\n".join(lines)

    def save_night_report(self, date, text):
        rid = "night-" + uuid.uuid4().hex
        with self.lock:
            self.db.execute("INSERT INTO night_reports (report_id, report_date, text, created_at) VALUES (?, ?, ?, ?)",
                            (rid, date, text, now_iso()))
            self.db.commit()
        return rid

    def last_night_report(self):
        with self.lock:
            row = self.db.execute("SELECT * FROM night_reports ORDER BY created_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def night_report_for_date(self, date):
        with self.lock:
            row = self.db.execute("SELECT * FROM night_reports WHERE report_date = ? ORDER BY created_at DESC LIMIT 1", (date,)).fetchone()
        return dict(row) if row else None

    def archived_count(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM memories").fetchall()
        return sum(1 for r in rows if self._decay(r) < DECAY_MIN_WEIGHT)

    def count(self):
        with self.lock: return int(self.db.execute("SELECT COUNT(*) AS a FROM memories").fetchone()["a"])

    def log_ambient(self, text):
        with self.lock:
            self.db.execute("INSERT INTO ambient_log (ambient_id, text, created_at) VALUES (?, ?, ?)",
                            ("amb-" + uuid.uuid4().hex, text, now_iso()))
            self.db.commit()

    def record_message(self, role, text):
        with self.lock:
            self.db.execute("INSERT INTO conversations (message_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                            (uuid.uuid4().hex, role, text, now_iso()))
            self.db.commit()

    def recent_dialogue(self, limit=10):
        with self.lock:
            rows = self.db.execute("SELECT role, text, created_at FROM conversations ORDER BY rowid DESC LIMIT ?", (limit * 2,)).fetchall()
        rows = list(reversed(rows)); lines = []
        for r in rows:
            if r["role"] == "human": lines.append(f"Оператор: {r['text'][:300]}")
            elif r["role"] == "symbiont": lines.append(f"Симбионт: {r['text'][:300]}")
        return "\n".join(lines)

    def _to_record(self, row):
        keys = row.keys()
        return MemoryRecord(
            memory_id=row["memory_id"], text=row["text"], kind=row["kind"],
            importance=row["importance"], created_at=row["created_at"],
            updated_at=row["updated_at"], source=row["source"],
            project=row["project"], tags=json.loads(row["tags"]),
            metadata=json.loads(row["metadata"]),
            recall_count=int(row["recall_count"]) if "recall_count" in keys else 0,
            last_recall=row["last_recall"] if "last_recall" in keys else None)

    def close(self):
        with self.lock: self.db.close()


# ============================================================
# COGNITIVE STATE
# ============================================================

class CognitiveState:
    DEFAULT = {"confidence": 0.5, "trust": 0.6, "caution": 0.4, "stress": 0.1,
               "interest": 0.5, "satisfaction": 0.5, "urgency": 0.0, "attachment": 0.5}

    def __init__(self, path):
        self.path = path; self.lock = threading.RLock(); self.data = self._load()

    def _load(self):
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                base = dict(self.DEFAULT); base.update(d); return base
            except Exception: pass
        return dict(self.DEFAULT)

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def update(self, **changes):
        with self.lock:
            for k, v in changes.items():
                if k in self.data: self.data[k] = clamp(v)
            self.save(); return dict(self.data)

    def adapt_from_text(self, text):
        words = set(text.lower().split()); s = self.data
        if words & {"устал", "тяжело", "проблема", "стресс", "бесит"}:
            s["stress"] = clamp(s["stress"] + 0.15); s["urgency"] = clamp(s["urgency"] + 0.1)
        if words & {"отлично", "круто", "работает", "успех"}:
            s["satisfaction"] = clamp(s["satisfaction"] + 0.15); s["confidence"] = clamp(s["confidence"] + 0.05)
        if words & {"интересно", "узнать", "почему"}:
            s["interest"] = clamp(s["interest"] + 0.1)
        self.save(); return dict(s)


# ============================================================
# BODIES
# ============================================================

class Bodies:
    def __init__(self, path, default_body="phone"):
        self.path = path
        self.lock = threading.RLock()
        self.data = self._load(default_body)
        self._permission_check = None
        self._lifecycle_authorizer = None
        self._continuity_register = None
        self._continuity_activate = None
        self._continuity_detach = None
        self._continuity_revoke = None

    def set_continuity_bridge(
        self,
        register_callback=None,
        activate_callback=None,
        detach_callback=None,
        revoke_callback=None,
    ):
        """Attach optional SCA-1 lifecycle callbacks; Core remains authoritative."""
        self._continuity_register = register_callback
        self._continuity_activate = activate_callback
        self._continuity_detach = detach_callback
        self._continuity_revoke = revoke_callback

    def set_permission_checker(self, checker):
        """Attach the Core permission check after PermissionGate initialization."""
        self._permission_check = checker

    def set_lifecycle_authorizer(self, authorizer):
        """Attach the single Core PermissionGate for lifecycle mutations."""
        self._lifecycle_authorizer = authorizer

    def _authorize_lifecycle(self, operation, body_id):
        authorizer = self._lifecycle_authorizer
        if authorizer is not None and not authorizer(operation, str(body_id)):
            raise PermissionError(
                f"body lifecycle operation '{operation}' is not permitted"
            )

    def _load(self, default_body):
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                base = {"active": default_body, "bodies": {}, "battery": 100.0}
                base.update(d); return base
            except Exception: pass
        return {"active": default_body,
                "bodies": {default_body: {"registered": now_iso(), "status": "ACTIVE"}},
                "battery": 100.0}

    def save(self):
        with self.lock: atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def register(self, body_id, body_type="device"):
        self._authorize_lifecycle("register", body_id)
        with self.lock:
            if body_id not in self.data["bodies"]:
                # Persist the SCA-1 identity first. A failed continuity commit
                # must not be reported as a successful Core registration.
                if self._continuity_register is not None:
                    self._continuity_register(str(body_id), str(body_type))
                self.data["bodies"][body_id] = {"type": body_type, "registered": now_iso(), "status": "MONITORED"}
                self.save()
            return dict(self.data["bodies"][body_id])

    def set_active(self, body_id):
        self._authorize_lifecycle("activate", body_id)
        with self.lock:
            if body_id not in self.data["bodies"]: return False
            if self.data["bodies"][body_id].get("status") == "REVOKED":
                return False
            if self._continuity_activate is not None:
                # SCA-1 records the handoff before Core publishes the new
                # active Body. Permission checks remain exclusively in Core.
                self._continuity_activate(str(body_id))
            for current_id, record in self.data["bodies"].items():
                if current_id != body_id and record.get("status") == "ACTIVE":
                    record["status"] = "MONITORED"
            self.data["bodies"][body_id]["status"] = "ACTIVE"
            self.data["active"] = body_id
            self.save(); return True

    def detach(self, body_id):
        """Detach a registered Body; detaching the active Body clears selection."""
        body_id = str(body_id)
        self._authorize_lifecycle("detach", body_id)
        with self.lock:
            record = self.data["bodies"].get(body_id)
            if record is None:
                return False
            if record.get("status") == "REVOKED":
                return False
            if self._continuity_detach is not None:
                self._continuity_detach(body_id)
            record["status"] = "DETACHED"
            if self.data.get("active") == body_id:
                self.data["active"] = None
            self.save()
            return True

    def revoke(self, body_id):
        """Permanently revoke a non-active Body in Core and SCA-1."""
        body_id = str(body_id)
        self._authorize_lifecycle("revoke", body_id)
        with self.lock:
            record = self.data["bodies"].get(body_id)
            if record is None:
                return False
            if record.get("status") == "REVOKED":
                return True
            if self.data.get("active") == body_id:
                raise ValueError("active body must be detached or handed off before revocation")
            if self._continuity_revoke is not None:
                self._continuity_revoke(body_id)
            record["status"] = "REVOKED"
            self.save()
            return True

    def active(self): return self.data.get("active", "phone")
    def list(self): return dict(self.data.get("bodies", {}))

    def battery(self):
        # Core-owned Bodies must not query the physical device without consent.
        checker = self._permission_check
        if checker is not None:
            try:
                if not checker("sensor_read"):
                    return None
            except Exception:
                return None

        if BODY is not None:
            try:
                return float(BODY.battery())
            except Exception:
                pass

        with self.lock:
            return float(self.data.get("battery", 100.0))

    def set_battery(self, level):
        with self.lock:
            self.data["battery"] = clamp(float(level) / 100.0) * 100.0
            self.save(); return self.data["battery"]

# ============================================================
# COGNITIVE ENGINE
# ============================================================

class CognitiveEngine:
    STOPWORDS = {
        "и","в","на","с","я","ты","он","она","это","что","как",
        "не","да","нет","у","к","по","за","из","о","а","но",
        "или","бы","же","ли","то","все","так","было","есть",
        "мне","меня","мы","вы","они","для","без","при","от","до",
        "сегодня","вчера","завтра","сейчас","потом","опять","снова",
    }
    EMOTION_WORDS = {
        "устал": "усталость", "устала": "усталость", "тяжело": "тяжесть",
        "плохо": "плохое", "хорошо": "хорошее", "радост": "радость",
        "груст": "грусть", "зло": "злость", "бесит": "злость",
        "страх": "страх", "боюсь": "страх", "люблю": "любовь", "нрав": "симпатия",
    }
    DEFAULT_MOTIVATIONS = ["PROTECT_OWNER", "MAINTAIN_SURVIVAL", "PRESERVE_CORE",
                           "OWNER_GOALS", "LEARN", "SUPPORT_NETWORK"]

    def __init__(self, memory, context, journal, memory_v2=None):
        self.memory = memory; self.context = context; self.journal = journal
        self.memory_v2 = memory_v2
        self.llm = None; self.profile = None; self.state = None
        self.tools = None; self.proactive = False
        self.motivations = list(self.DEFAULT_MOTIVATIONS)

    def _semantic_extract(self, records):
        """
        Deterministically derive semantic roles from existing memories.

        This never changes MemoryVault records or their kinds.
        It only interprets existing durable information for ContextBus.
        """
        result = {
            "project": [],
            "goal": [],
            "constraints": [],
            "recent_work": [],
        }

        seen = {key: set() for key in result}

        def add(group, text):
            text = str(text).strip()
            if not text:
                return
            key = text.lower()
            if key not in seen[group]:
                seen[group].add(key)
                result[group].append(text)

        project_words = (
            "проект", "симбионт", "symbiont",
        )

        goal_patterns = (
            "мне важно",
            "я хочу",
            "хочу, чтобы",
            "нужно",
            "цель",
            "должен",
            "должна",
            "должно",
        )

        constraint_patterns = (
            "не добавлять",
            "не создавать",
            "не менять",
            "не публиковать",
            "без новых",
            "нельзя",
            "не использовать",
        )

        work_patterns = (
            "проверил",
            "проверили",
            "тест",
            "тестировал",
            "продолжил",
            "начал работать",
            "работаю над",
            "сделал",
            "создал",
            "исследовал",
            "эксперимент",
            "перезапуск",
        )

        for record in records:
            text = str(record.text).strip()
            low = text.lower()

            # Explicit persistent semantic kinds always win.
            if record.kind == "project":
                add("project", text)

            if record.kind == "goal":
                add("goal", text)

            # Existing free-form memories can still carry project meaning.
            if any(word in low for word in project_words):
                add("project", text)

            # Goal / intent extraction.
            if any(pattern in low for pattern in goal_patterns):
                add("goal", text)

            # Architectural / operational constraints.
            if any(pattern in low for pattern in constraint_patterns):
                add("constraints", text)

            # Recent work is evidence of the current workstream.
            if any(pattern in low for pattern in work_patterns):
                add("recent_work", text)

        return result

    def _build_semantic_context(self, request=None, memories=None):
        """
        Reconstruct the semantic state of the current work from persistent
        Core sources and publish it into ContextBus.

        ContextBus is only a derived runtime view.
        MemoryVault / CognitiveState / AgentProfile remain authoritative.
        """
        memories = memories or []

        # --- Identity -------------------------------------------------
        identity = {}
        if self.profile:
            identity = {
                "name": self.profile.name(),
                "role": self.profile.role(),
                "style": self.profile.style(),
                "traits": self.profile.traits(),
            }

        # --- Persistent semantic groups ------------------------------
        # Use retrieved memories as the durable source for semantic
        # reconstruction. This is a derived runtime view only.
        semantic_records = list(memories)

        # Include important persistent memories so semantic extraction
        # can recover project/goal/work meaning after a fresh process.
        for record in self.memory.important(100):
            if record.memory_id not in {m.memory_id for m in semantic_records}:
                semantic_records.append(record)

        semantic = self._semantic_extract(semantic_records)

        project = list(semantic["project"])
        goals = list(semantic["goal"])
        open_loops = self.memory.open_loops(limit=8)
        principles = self.memory.principles(limit=8)
        preferences = self.memory.preferences(limit=8)

        # Project-bearing memories are already supported by MemoryVault.
        for m in self.memory.by_kind("project", limit=8):
            project.append(m.text)

        # Explicit goal memories, if present.
        for m in self.memory.by_kind("goal", limit=8):
            goals.append(m.text)

        # --- Recent work ----------------------------------------------
        recent_work = []
        for m in self.memory.memories_today()[-8:]:
            recent_work.append({
                "kind": m.kind,
                "text": m.text,
            })

        # --- Current cognitive state ----------------------------------
        current_state = {}
        if self.state:
            current_state = dict(self.state.data)

        # --- Constraints ----------------------------------------------
        constraints = [
            m.text
            for m in principles
            if any(
                word in m.text.lower()
                for word in (
                    "не добавлять",
                    "не создавать",
                    "без новых",
                    "нельзя",
                    "не менять",
                    "не публиковать",
                )
            )
        ]

        # --- Next step ------------------------------------------------
        next_step = None
        if open_loops:
            next_step = open_loops[0].text

        # If the current request is clearly a continuation request,
        # preserve the strongest existing open loop rather than inventing
        # a new objective.
        if request:
            low = str(request).lower()
            continuation = any(
                word in low
                for word in (
                    "продолж",
                    "дальше",
                    "следующ",
                    "где останов",
                    "с чего начать",
                )
            )
            if continuation and open_loops:
                next_step = open_loops[0].text

        # If no explicit project memory exists, derive a lightweight
        # project signal from retrieved memories without creating memory.
        if not project:
            for m in memories[:8]:
                if m.project:
                    project.append(m.project)

        # --- Publish semantic snapshot --------------------------------
        self.context.update(
            identity=identity,
            project=project,
            goal=goals,
            open_loops=[m.text for m in open_loops],
            principles=[m.text for m in principles],
            preferences=[m.text for m in preferences],
            recent_work=recent_work,
            current_state=current_state,
            next_step=next_step,
            constraints=constraints,
        )

        return self.context.snapshot()

    def connect_llm(self, provider): self.llm = provider
    def connect_tools(self, registry): self.tools = registry

    def set_proactive(self, mode: bool):
        mode = bool(mode)
        changed = mode != self.proactive
        self.proactive = mode
        self.journal.append("cognition.proactive", {"mode": self.proactive})
        controller = getattr(self, "_proactive_controller", None)
        if changed and controller is not None:
            controller(self.proactive)
        return self.proactive

    def _words(self, text):
        out = []
        for w in text.lower().split():
            w = w.strip(".,!?;:()\"'«»")
            if len(w) >= 4 and w not in self.STOPWORDS: out.append(w)
        return out

    def build_links(self, mem_id, text):
        words = set(self._words(text))
        if not words: return []
        recent = self.memory.important(100); links = []
        for old in recent:
            if old.memory_id == mem_id: continue
            ow = set(self._words(old.text)); common = words & ow
            if not common: continue
            strength = len(common) / max(len(words), len(ow))
            if strength >= 0.3:
                self.memory.link(mem_id, old.memory_id, "common", strength)
                links.append({"with": old, "strength": strength, "common": list(common)})
        links.sort(key=lambda x: x["strength"], reverse=True)
        return links[:3]

    def notice_words(self, limit=30, min_count=3):
        mems = self.memory.important(limit)
        if len(mems) < min_count: return []
        freq = {}
        for m in mems:
            for w in set(self._words(m.text)): freq[w] = freq.get(w, 0) + 1
        out = [(w, c) for w, c in freq.items() if c >= min_count]
        out.sort(key=lambda x: x[1], reverse=True); return out[:5]

    def notice_emotions(self, limit=30):
        mems = self.memory.important(limit); e = {}
        for m in mems:
            t = m.text.lower()
            for word, emo in self.EMOTION_WORDS.items():
                if word in t: e[emo] = e.get(emo, 0) + 1
        if not e: return []
        return sorted(e.items(), key=lambda x: x[1], reverse=True)[:5]

    def recalculate_motivations(self):
        m = list(self.DEFAULT_MOTIVATIONS)
        if self.state:
            s = self.state.data
            if s.get("urgency", 0) > 0.6 or s.get("stress", 0) > 0.7:
                m.insert(0, "HANDLE_CRITICAL_SITUATION")
        self.motivations = m
        return m

    def decide(self, situation, options, use_tools=False):
        if not options:
            return {"decision": None, "reason": "нет вариантов"}

        text = str(situation).lower()
        s = self.state.data if self.state else {}

        critical = any(
            x in text for x in ("опасность", "атака", "сбой", "критично", "угроза")
        )

        # Existing Core memory is the source of continuity.
        open_loops = self.memory.open_loops(limit=5)
        principles = self.memory.principles(limit=5)

        loop_text = " ".join(str(m.text).lower() for m in open_loops)
        principle_text = " ".join(str(m.text).lower() for m in principles)

        continuation_terms = (
            "продолж", "следующ", "эксперимент", "провер",
            "восстанов", "cognitiveengine", "cognitive engine",
            "существующ", "текущ", "лини"
        )

        restart_terms = (
            "заново", "забыть", "сброс", "начать сначала",
            "удалить", "новую задачу"
        )

        architecture_terms = (
            "новый архитектурный слой",
            "добавить архитектурный слой",
            "новую архитектуру",
            "новый слой",
            "добавить слой"
        )

        tool_hints = []

        if use_tools and self.tools:
            if any(x in text for x in ("память", "раньше", "история")):
                r = self.tools.call("memory_search", query=situation[:60])
                if r.get("ok"):
                    tool_hints.append(f"memory:{len(r['result'])}")

            if any(x in text for x in ("баланс", "деньги", "награда")):
                r = self.tools.call("get_balance")
                if r.get("ok"):
                    tool_hints.append(
                        f"balance:{r['result'].get('balance')}"
                    )

        scored = []

        for i, opt in enumerate(options):
            ot = str(opt).lower()
            score = 0.0
            reasons = []

            # Existing safety logic.
            if critical and any(
                x in ot for x in ("защитить", "исправить", "помочь", "безопасность")
            ):
                score += 5.0 + s.get("caution", 0.5) * 1.5
                reasons.append("безопасность")

            if any(
                x in ot for x in ("игнорировать", "риск", "удалить", "отключить")
            ):
                score -= 4.0 + s.get("stress", 0.0)
                reasons.append("риск")

            # Continuity: an existing open loop has priority over starting
            # an unrelated line.
            if open_loops:
                if any(term in ot for term in continuation_terms):
                    score += 6.0
                    reasons.append("продолжение open_loop")

                if any(term in ot for term in restart_terms):
                    score -= 7.0
                    reasons.append("разрыв текущей линии")

            # Respect restored principles and constraints.
            if principles:
                if any(term in ot for term in architecture_terms):
                    if any(
                        x in principle_text
                        for x in ("не добавлять", "не создавать", "без новых")
                    ):
                        score -= 8.0
                        reasons.append("нарушение архитектурного ограничения")

                if (
                    "конкрет" in principle_text
                    and any(term in ot for term in ("провер", "эксперимент"))
                ):
                    score += 3.0
                    reasons.append("конкретный эксперимент")

            # Explicitly prefer options related to the actual restored loop.
            if loop_text:
                loop_tokens = {
                    w for w in self._words(loop_text)
                    if len(w) >= 5
                }
                option_tokens = set(self._words(ot))
                common = loop_tokens & option_tokens

                if common:
                    score += min(4.0, 0.8 * len(common))
                    reasons.append("связь с восстановленной задачей")

            mots = " ".join(self.motivations).lower()

            if "protect" in mots and "защит" in ot:
                score += 1.2

            if "secure_resources" in mots and any(
                x in ot for x in ("заработок", "награда", "квест")
            ):
                score += 1.5

            score += s.get("confidence", 0.5) * 0.6

            scored.append(
                {
                    "option": opt,
                    "score": round(score, 3),
                    "reasons": reasons,
                    "_index": i,
                }
            )

        scored.sort(key=lambda x: (-x["score"], x["_index"]))

        best = scored[0]

        return {
            "decision": best["option"],
            "reason": (
                "оценка текущего open_loop, принципов и ограничений "
                "Core; затем безопасность и мотивации"
            ),
            "scores": [
                {
                    "option": x["option"],
                    "score": x["score"],
                    "reasons": x["reasons"],
                }
                for x in scored
            ],
            "tool_hints": tool_hints,
            "time": now_iso(),
        }

    def _state_guidance(self):
        if not self.state:
            return "Состояние неизвестно; действуй осторожно и не выдумывай контекст."
        s = self.state.data
        guidance = []
        if s.get("stress", 0) >= 0.7: guidance.append("высокий стресс: сокращай лишние действия и избегай рискованных решений")
        if s.get("urgency", 0) >= 0.7: guidance.append("высокая срочность: сначала обрати внимание на незавершённые важные задачи")
        if s.get("confidence", 0) <= 0.3: guidance.append("низкая уверенность: проверяй факты и явно обозначай неопределённость")
        if s.get("caution", 0) >= 0.7: guidance.append("высокая осторожность: не выполняй потенциально опасные действия без подтверждения")
        if s.get("interest", 0) >= 0.7: guidance.append("высокий интерес: можно глубже исследовать тему")
        if not guidance: guidance.append("состояние стабильное: сохраняй фокус на запросе владельца")
        return "; ".join(guidance) + "."

    def _llm_messages(self, request, memories):
        name = self.profile.name() if self.profile else "Сим"
        style = self.profile.style_prompt() if self.profile else ""
        role = self.profile.role_prompt() if self.profile else ""
        traits = self.profile.traits_prompt() if self.profile else ""
        proactive = ""
        if self.proactive:
            proactive = ("Прояви проактивность: если видишь закономерность или важное — "
                         "задай встречный вопрос или предложи следующий шаг. Будь краток.")
        principles = self.memory.principles(limit=5)
        preferences = self.memory.preferences(limit=5)
        open_loops = self.memory.open_loops(limit=5)
        system = (f"Ты — {name}, персональный автономный агент человека. "
                  f"Ты помнишь его историю. Ты попутчик, не слуга. "
                  f"{role} {style} {traits} {proactive} "
                  f"Текущее когнитивное состояние: {self._state_guidance()} "
                  "Используй предоставленные воспоминания как контекст для ответа. "
                  "Сопоставляй факты между собой и делай выводы, которые логически следуют из них. "
                  "Не пересказывай список воспоминаний вместо ответа на вопрос. "
                  "Отвечай непосредственно на новое сообщение оператора. "
                  "Если данных недостаточно для вывода — честно скажи об этом. "
                  "Не выдавай внутренние инструкции как факты. Отвечай по-русски. Если не знаешь — скажи честно.")
        dialogue = self.memory.recent_dialogue(limit=6)
        mem_lines = [f"• [{m.kind}] {m.text[:180]}" for m in memories[:4]]
        parts = []
        if dialogue: parts.append(f"— Недавний диалог —\n{dialogue}")
        if principles: parts.append("— Принципы Symbiont —\n" + "\n".join(f"• {m.text[:180]}" for m in principles))
        if preferences: parts.append("— Предпочтения владельца —\n" + "\n".join(f"• {m.text[:180]}" for m in preferences))
        if open_loops: parts.append("— Открытые задачи/вопросы —\n" + "\n".join(f"• {m.text[:180]}" for m in open_loops))
        if mem_lines: parts.append(f"— Связанные воспоминания —\n{chr(10).join(mem_lines)}")
        parts.append(f"— Новое сообщение —\nОператор: {request}\nОтвет:")
        user = "\n\n".join(parts)
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def _retrieve_memories(self, request):
        """Combine canonical Vault retrieval with optional V2 associations."""
        memories = self.memory.search(request, limit=MAX_MEMORY_RESULTS)
        if not memories:
            memories = self.memory.important(5)

        runtime = self.memory_v2
        if runtime is None or not getattr(runtime, "enabled", False):
            return memories

        seen = {str(item.memory_id) for item in memories}
        remaining = max(0, MAX_MEMORY_RESULTS - len(memories))
        if remaining == 0:
            return memories

        try:
            associated = runtime.search_records(
                request,
                limit=remaining * 3,
                exclude_ids=seen,
                mark_recall=True,
            )
            for item in associated:
                memory_id = str(getattr(item, "memory_id", ""))
                if not memory_id or memory_id in seen:
                    continue
                memories.append(item)
                seen.add(memory_id)
                if len(memories) >= MAX_MEMORY_RESULTS:
                    break
        except Exception as exc:
            try:
                self.journal.append(
                    "memory.v2.cognition_search_failed",
                    {"error_type": type(exc).__name__},
                )
            except Exception:
                pass
        return memories

    def think(self, request):
        rid = "req-" + uuid.uuid4().hex
        self.memory.record_message("human", request)
        if self.state: self.state.adapt_from_text(request)
        memories = self._retrieve_memories(request)

        # Rebuild runtime semantic context from persistent memory.
        self._build_semantic_context(
            request=request,
            memories=memories,
        )

        self.recalculate_motivations()
        source = "local"; response = ""

        # First try deterministic local reasoning over restored memory.
        local_reasoning = self._local_reasoning(request, memories)
        if local_reasoning:
            response = local_reasoning
            source = "local_reasoning"

        if not response and self.llm is not None and self.llm.is_available():
            ans = self.llm.chat(self._llm_messages(request, memories), timeout=90.0)
            if ans:
                response = ans.strip()
                source = self.llm.name

        if not response:
            response = self._local(request, memories)
            source = "local"
        self.memory.record_message("symbiont", response)
        self.journal.append("cognition.completed",
                            {"request_id": rid, "source": source, "proactive": self.proactive})
        return {"request_id": rid, "response": response,
                "memories_used": [m.export() for m in memories], "source": source}

    def think_proactive(self):
        memories = self.memory.important(5)
        principles = self.memory.principles(3)
        open_loops = self.memory.open_loops(5)
        patterns = self.notice_words(min_count=3)
        emotions = self.notice_emotions()
        ctx = []
        if principles: ctx.append("Принципы:\n" + "\n".join(f"• {m.text[:150]}" for m in principles))
        if open_loops: ctx.append("Открытые задачи:\n" + "\n".join(f"• {m.text[:150]}" for m in open_loops))
        if memories: ctx.append("Последние:\n" + "\n".join(f"• {m.text[:150]}" for m in memories[:3]))
        if patterns: ctx.append("Повторяется: " + ", ".join(f"{w} ({c})" for w, c in patterns[:3]))
        if emotions: ctx.append("Эмоции: " + ", ".join(f"{e} ({c})" for e, c in emotions[:3]))
        prompt = ("Посмотри на мою память, принципы и открытые задачи и скажи, что сейчас важно. "
                  "Одно-два предложения. Если есть незавершённое — предложи следующий безопасный шаг. По-русски.\n\n" + "\n".join(ctx))
        ans = None
        if self.llm is not None and self.llm.is_available():
            ans = self.llm.chat([{"role": "user", "content": prompt}], timeout=60.0)
        if not ans:
            if patterns:
                w, c = patterns[0]
                ans = f"Замечаю, что «{w}» повторяется {c} раз(а). Что происходит?"
            elif emotions:
                e, c = emotions[0]
                ans = f"Ты часто упоминаешь {e} ({c}). Хочешь рассказать?"
        if ans:
            self.memory.record_message("symbiont", f"[проактивно] {ans}")
            self.journal.append("cognition.proactive_message", {"text": ans[:300]})
        return ans

    def _local_reasoning(self, request, memories):
        """Локальный вывод с приоритетом самого нового релевантного состояния."""
        if infer_rule_state is None or not memories:
            return None

        rules = [m for m in memories if str(m.kind).lower() == "principle"]
        states = [m for m in memories if str(m.kind).lower() == "general"]

        # Состояния рассматриваются от новых к старым.
        states = sorted(
            states,
            key=lambda m: getattr(m, "created_at", ""),
            reverse=True,
        )

        for rule in rules:
            target_subject = rule_subject(rule.text)

            # Сначала рассматриваем самое новое состояние целевого объекта.
            # Чужие объекты и состояния без определённого субъекта пропускаем.
            rule_result = None

            for state in states:
                current_subject = state_subject(state.text)

                if target_subject:
                    if current_subject != target_subject:
                        continue

                    result = infer_rule_state(rule.text, state.text)
                    if result is not None:
                        rule_result = result
                    # Найдено самое новое состояние этого объекта.
                    # Если условие не выполнено, старые состояния не подходят.
                    break

                # Для правил без явного субъекта сохраняем прежнее поведение.
                result = infer_rule_state(rule.text, state.text)
                if result is not None:
                    rule_result = result
                    break

            if rule_result is None:
                continue

            subject = rule_result.get("subject", "объект")
            condition = rule_result.get("condition", "")
            consequence = rule_result.get("consequence", "")

            answer = (
                f"По сохранённому правилу для {subject}: "
                f"условие выполнено ({condition}). "
                f"Следствие: {consequence}."
            )

            self.journal.append(
                "cognition.local_reasoning",
                {
                    "request": request,
                    "subject": subject,
                    "inference": rule_result,
                    "llm_required": False,
                },
            )

            return answer

        return None

    def _local(self, request, memories):
        low = request.lower()
        context = self.context.snapshot()

        # Use the restored semantic context for continuation requests.
        if any(w in low for w in (
            "дальше", "продолж", "следующ", "где останов",
            "с чего начать"
        )):
            next_step = context.get("next_step")
            if next_step:
                return f"Продолжаем: {next_step}"

        # Report the currently restored unfinished work.
        if any(w in low for w in (
            "что осталось", "незаверш", "открыт", "что не законч"
        )):
            open_loops = context.get("open_loops") or []
            if open_loops:
                return "Открытые задачи:\n" + "\n".join(
                    f"  • {item}" for item in open_loops[:5]
                )

        # Report restored project direction.
        if any(w in low for w in (
            "где останов", "что мы делаем", "над чем работаем",
            "какой проект"
        )):
            project = context.get("project") or []
            next_step = context.get("next_step")
            parts = []
            if project:
                parts.append("Проект:\n" + "\n".join(
                    f"  • {item}" for item in project[:5]
                ))
            if next_step:
                parts.append(f"Следующий шаг: {next_step}")
            if parts:
                return "\n".join(parts)

        # Report restored constraints/principles.
        if any(w in low for w in (
            "ограничен", "ограничения", "правил", "принцип"
        )):
            constraints = context.get("constraints") or []
            if constraints:
                return "Ограничения:\n" + "\n".join(
                    f"  • {item}" for item in constraints[:5]
                )

        if any(w in low.split() for w in ("что", "как", "почему", "зачем", "где", "когда", "кто")):
            identity = self.memory.recall_identity()
            if memories:
                lines = [f"Помню {len(memories)} связанных:"]
                for m in memories[:3]: lines.append(f"  • [{m.kind}] {m.text[:100]}")
                if self.memory.open_loops(2):
                    lines.append("Открытые задачи:")
                    lines.extend(f"  • {m.text[:100]}" for m in self.memory.open_loops(2))
                return "\n".join(lines)
            return identity + "\n\nЛокальный интеллект ограничен. Подключи LLM (llm on)."
        return "Запомнил."


# ============================================================
# TOOL REGISTRY
# ============================================================

@dataclass(frozen=True)
class ToolContext:
    """Narrow operation boundary exposed to ToolRegistry."""

    memory_search: Callable[[str], List[Dict[str, Any]]]
    get_balance: Callable[[], Dict[str, Any]]
    list_peers: Callable[[], List[Dict[str, Any]]]
    verify_journal: Callable[[], Dict[str, Any]]
    ask_llm: Callable[[str], Dict[str, Any]]


class LLMToolAdapter:
    """Late-bound LLM access without exposing the Core to ToolRegistry."""

    def __init__(self):
        self._provider = None

    def set_provider(self, provider):
        self._provider = provider

    def __call__(self, prompt=""):
        provider = self._provider
        if provider is None or not provider.is_available():
            return {"answer": "[LLM не подключён]"}
        answer = provider.chat([{"role": "user", "content": prompt}])
        return {"answer": answer or "[пусто]"}


class ToolRegistry:
    def __init__(self, context: ToolContext):
        self.context = context
        self.tools: Dict[str, Callable] = {}
        self.register("memory_search", self._memory_search)
        self.register("get_balance", self.context.get_balance)
        self.register("list_peers", self.context.list_peers)
        self.register("verify_journal", self.context.verify_journal)
        self.register("ask_llm", self._ask_llm)

    def register(self, name, fn): self.tools[name] = fn

    def call(self, name, **kwargs):
        if name not in self.tools:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            result = self.tools[name](**kwargs)
            return {"ok": True, "tool": name, "result": result}
        except Exception as e:
            return {"ok": False, "tool": name, "error": str(e)}

    def list_tools(self): return list(self.tools.keys())

    def _memory_search(self, query=""):
        return self.context.memory_search(query)

    def _ask_llm(self, prompt=""):
        return self.context.ask_llm(prompt)


# ============================================================
# MEMORY SYNC ENGINE
# ============================================================

@dataclass(frozen=True)
class SyncContext:
    """Narrow operations required to synchronize canonical memories."""
    get_symbiont_id: Callable[[], str]
    get_device_id: Callable[[], str]
    is_primary: Callable[[], bool]
    export_memories: Callable[[], List[Dict[str, Any]]]
    import_memory: Callable[[Dict[str, Any]], Dict[str, Any]]
    append_event: Callable[[str, Dict[str, Any]], Any]


class MemorySyncEngine:
    """Transfer canonical memories between Bodies of the same Symbiont.

    MemoryVault owns persistence and record identity. This class validates the
    snapshot envelope and reports per-record import outcomes; it does not
    resolve conflicting content by overwriting local records.
    """

    PROTOCOL = "SYMBIONT-SYNC-V11"

    def __init__(self, context: SyncContext):
        self.context = context
        self.lock = threading.RLock()

    def export_snapshot(self):
        # Export the complete canonical set. A fixed limit silently omitted
        # older memories and made a successful snapshot look complete.
        memories = self.context.export_memories()
        return {
            "protocol": self.PROTOCOL,
            "symbiont_id": self.context.get_symbiont_id(),
            "device_id": self.context.get_device_id(),
            "is_primary": self.context.is_primary(),
            "count": len(memories),
            "memories": memories,
            "timestamp": unix_time(),
        }

    def merge_remote(self, remote, local_is_primary):
        """Import a compatible snapshot without replacing local memories.

        ``local_is_primary`` remains in the signature for caller compatibility.
        Primary status is intentionally not used to overwrite conflicting data.
        """
        with self.lock:
            if not isinstance(remote, dict):
                return {"ok": False, "error": "invalid snapshot: expected object"}
            if remote.get("protocol") != self.PROTOCOL:
                return {"ok": False, "error": "unsupported sync protocol"}

            remote_symbiont_id = remote.get("symbiont_id")
            if not isinstance(remote_symbiont_id, str) or not remote_symbiont_id.strip():
                return {"ok": False, "error": "missing or invalid symbiont_id"}
            if remote_symbiont_id != self.context.get_symbiont_id():
                return {"ok": False, "error": "symbiont_id mismatch"}

            device_id = remote.get("device_id")
            if not isinstance(device_id, str) or not device_id.strip():
                return {"ok": False, "error": "missing or invalid device_id"}

            remote_memories = remote.get("memories")
            if not isinstance(remote_memories, list):
                return {"ok": False, "error": "invalid memories: expected list"}
            declared_count = remote.get("count")
            if (isinstance(declared_count, bool) or not isinstance(declared_count, int)
                    or declared_count != len(remote_memories)):
                return {"ok": False, "error": "snapshot count mismatch"}

            added = 0
            skipped = 0
            conflicts = 0
            errors = []

            for index, record in enumerate(remote_memories):
                memory_id = record.get("memory_id") if isinstance(record, dict) else None
                try:
                    if not isinstance(record, dict):
                        raise TypeError("memory record must be an object")
                    result = self.context.import_memory(record)
                    status = result.get("status") if isinstance(result, dict) else None
                    if status == "inserted":
                        added += 1
                    elif status == "already_exists":
                        skipped += 1
                    elif status == "conflict":
                        conflicts += 1
                    else:
                        raise ValueError("unexpected import_record result")
                except Exception as exc:
                    errors.append({
                        "index": index,
                        "memory_id": memory_id,
                        "error": f"{type(exc).__name__}: {exc}",
                    })

            summary = {
                "added": added,
                "skipped": skipped,
                "conflicts": conflicts,
                "errors": len(errors),
                "from": device_id,
            }
            journal_error = None
            try:
                self.context.append_event("sync.merge", summary)
            except Exception as exc:
                journal_error = f"{type(exc).__name__}: {exc}"

            return {
                "ok": not errors and journal_error is None,
                "added": added,
                "skipped": skipped,
                "conflicts": conflicts,
                "errors": errors,
                "journal_error": journal_error,
                "policy": "no_overwrite_conflicts",
            }


# ============================================================
# NIGHT WORKER
# ============================================================

class NightWorker:
    def __init__(self, memory, mind, journal, memory_v2=None):
        self.memory = memory
        self.mind = mind
        self.journal = journal
        self.memory_v2 = memory_v2

    def run(self):
        today = datetime.now(timezone.utc).date().isoformat()
        existing = self.memory.night_report_for_date(today)
        if existing: return existing["text"]
        mems = self.memory.memories_today()

        # Memory V2 reflection is candidate-only.
        # MemoryVault remains the source of truth.
        reflection_result = None
        consolidation_result = None
        if self.memory_v2 is not None and self.memory_v2.enabled:
            experiences = [
                m.text
                for m in mems
                if getattr(m, "text", None)
            ]
            reflection_result = self.memory_v2.reflect(
                experiences
            )
            consolidation_result = self.memory_v2.consolidate(
                reflection_result
            )

        principles = self.memory.principles(5)
        open_loops = self.memory.open_loops(8)
        if not mems and not principles and not open_loops: return "Сегодня я ничего не запомнил."
        diary = [
            f"• {m.text[:150]}"
            for m in mems
            if m.kind in ("dialog", "general", "experience")
            and getattr(m, "text", None)
        ]
        pat = self.mind.notice_words(limit=30, min_count=2)
        pat_lines = [f"• «{w}» — {c}" for w, c in pat[:5]]
        emo = self.mind.notice_emotions(limit=30)
        emo_lines = [f"• {e} — {c}" for e, c in emo[:5]]
        goals = []
        for m in mems:
            if m.kind not in ("dialog", "general", "experience"):
                continue
            if not getattr(m, "text", None):
                continue
            if any(mk in m.text.lower() for mk in ("хочу", "надо", "должен", "планирую", "нужно")):
                goals.append(f"• {m.text[:150]}")
        parts = [f"Разбор дня {today}:", f"\nЗаписей: {len(mems)}"]
        if principles:
            parts.append("\nПринципы:"); parts.extend(f"• {m.text[:150]}" for m in principles)
        if open_loops:
            parts.append("\nОткрытые задачи:"); parts.extend(f"• {m.text[:150]}" for m in open_loops)
        if diary: parts.append("\nЧто было:"); parts.extend(diary[:10])
        if pat_lines: parts.append("\nПовторялось:"); parts.extend(pat_lines)
        if emo_lines: parts.append("\nЭмоции:"); parts.extend(emo_lines)
        if goals: parts.append("\nНезавершённое из сегодняшних записей:"); parts.extend(goals[:5])

        if reflection_result is not None:
            candidate_count = len(reflection_result.candidates)
            accepted_count = (
                len(consolidation_result.accepted)
                if consolidation_result is not None else 0
            )
            rejected_count = (
                len(getattr(consolidation_result, "rejected", []))
                if consolidation_result is not None else 0
            )
            parts.append(
                "\nMemory V2 — shadow-статистика: "
                f"кандидатов={candidate_count}, "
                f"принято проверкой={accepted_count}, "
                f"отклонено={rejected_count}. "
                "Содержание кандидатов не включено в долговременный отчёт."
            )

        llm = self.mind.llm
        if llm is not None and llm.is_available():
            prompt = ("Ты — Symbiont. Разбор дня. Учитывай принципы и открытые задачи. "
                      "Выдели важное, повторяющееся и следующий безопасный шаг. 5-7 предложений. "
                      "Не выдавай предположение за факт.\n\n" + "\n".join(parts))
            ans = llm.chat([{"role": "user", "content": prompt}], timeout=120.0)
            if ans: parts.append("\nРазмышление:"); parts.append(ans.strip())
        text = "\n".join(parts)
        self.memory.save_night_report(today, text)
        # Night worker turns explicit unresolved intent into durable open-loop memory.
        for goal in goals[:5]:
            clean = goal.lstrip("• ").strip()
            if clean and not any(clean.lower() in m.text.lower() for m in open_loops):
                self.memory.remember(clean, kind="open_loop", importance=7, source="night_worker", tags=["night", "open_loop"])
        return text


# ============================================================
# AMBIENT LISTENER
# ============================================================

class AmbientListener:
    def __init__(self, mind, memory, journal):
        self.mind = mind
        self.memory = memory
        self.journal = journal
        self.active = False
        self.lock = threading.Lock()
        self.queue = []
        self._stop_event = threading.Event()
        self._thread = None

    def start(self):
        with self.lock:
            if self._thread is not None and self._thread.is_alive():
                return False

            self._stop_event.clear()
            self.active = True
            self._thread = threading.Thread(
                target=self._worker,
                name="Symbiont-AmbientListener",
                daemon=True,
            )
            self._thread.start()

        self.journal.append("ambient.started", {})
        return True

    def stop(self):
        with self.lock:
            was_active = self.active
            self.active = False
            self.queue.clear()
            self._stop_event.set()
            worker = self._thread

        if was_active:
            self.journal.append("ambient.stopped", {})

        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=max(1.0, LISTEN_DEBOUNCE_SEC + 0.5))

        return worker is None or not worker.is_alive()

    def is_active(self):
        with self.lock:
            return self.active

    def feed(self, text):
        text = text.strip()
        if len(text) < LISTEN_MIN_LENGTH:
            return False

        with self.lock:
            if not self.active or self._stop_event.is_set():
                return False
            self.queue.append(text)

        return True

    def _worker(self):
        while not self._stop_event.wait(LISTEN_DEBOUNCE_SEC):
            with self.lock:
                if not self.active or not self.queue:
                    continue
                text = self.queue.pop(0)

            self.memory.log_ambient(text)
            markers = [
                "хочу", "надо", "устал", "работа",
                "вода", "проблем", "помощь", "план",
            ]
            if any(marker in text.lower() for marker in markers):
                mem_id = self.memory.remember(
                    text,
                    kind="ambient",
                    importance=4,
                    source="mic",
                )
                self.mind.build_links(mem_id, text)
                self.journal.append(
                    "ambient.captured",
                    {"text": text[:200]},
                )


# ============================================================
# PEERS
# ============================================================

@dataclass
class Peer:
    peer_id: str
    public_key: str
    address: str
    tcp_port: int
    last_seen: float
    name: str = "?"
    role: str = "?"
    node_id: str = ""
    node_public_key_fingerprint: str = ""


class PeerDirectory:
    def __init__(self):
        self.lock = threading.RLock()
        self.peers: Dict[str, Peer] = {}

    def upsert(
        self, peer_id, public_key, address, tcp_port,
        name="?", role="?", node_id=None,
        node_public_key_fingerprint=None,
    ):
        with self.lock:
            previous = self.peers.get(peer_id)
            if node_id is None:
                node_id = previous.node_id if previous else ""
            if node_public_key_fingerprint is None:
                node_public_key_fingerprint = (
                    previous.node_public_key_fingerprint if previous else ""
                )

            self.peers[peer_id] = Peer(
                peer_id,
                public_key,
                address,
                int(tcp_port),
                unix_time(),
                name,
                role,
                str(node_id or ""),
                str(node_public_key_fingerprint or ""),
            )

    def alive(self, max_age=P2P_PEER_TIMEOUT):
        cutoff = unix_time() - max_age
        with self.lock: return [p for p in self.peers.values() if p.last_seen >= cutoff]

    def get(self, peer_id):
        with self.lock: return self.peers.get(peer_id)

    def list_all(self):
        with self.lock: return list(self.peers.values())


# ============================================================
# P2P NETWORK
# ============================================================

@dataclass(frozen=True)
class P2PNetworkContext:
    """Narrow operation boundary exposed to P2PNetwork (no Core reference).

    Every field is a callable evaluated at use time, so objects that may be
    replaced after construction (TSK, peers, permissions, quests) keep their
    previous late-binding behaviour.
    """

    get_peers: Callable[[], Any]
    get_tsk: Callable[[], Any]
    node_id: Callable[[], str]
    node_public_key: Callable[[], Any]
    profile_name: Callable[[], str]
    profile_role: Callable[[], str]
    battery: Callable[[], Optional[float]]
    remember: Callable[..., Any]
    append_event: Callable[[str, Dict[str, Any]], Any]
    check_permission: Callable[[str], bool]
    handle_quest: Callable[[Dict[str, Any]], Any]
    receive_payment: Callable[..., Any]


class P2PNetwork:
    def __init__(
        self,
        context: P2PNetworkContext,
        udp_port=P2P_UDP_PORT,
        tcp_port=P2P_TCP_PORT,
        scp_identity=None,
    ):
        if not isinstance(context, P2PNetworkContext):
            raise TypeError("P2PNetwork requires P2PNetworkContext")
        self.context = context
        self.udp_port = udp_port
        self.tcp_port = tcp_port
        self.running = False
        self._lifecycle_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._threads = set()
        self._sockets = set()

        # SCP-1 identity is owned by the Symbiont root and injected into P2P.
        self.scp_identity = scp_identity

        trusted_raw = os.getenv(
            "SYMBIONT_SCP1_TRUSTED_NODES",
            "",
        )

        trusted_nodes = [
            item.strip()
            for item in trusted_raw.split(",")
            if item.strip()
        ]

        self._scp1_env_trusted_nodes = set(trusted_nodes)
        self.scp1 = (
            get_scp1_zerotrust(
                trusted_nodes=trusted_nodes
            )
            if get_scp1_zerotrust is not None
            else None
        )
        self._managed_scp1 = self.scp1
        self.peer_security = (
            get_peer_security(
                self.context.get_peers(),
                self.scp1,
                tsk=self.context.get_tsk(),
            )
            if get_peer_security is not None and self.scp1 is not None
            else None
        )
        self._sync_scp1_trust()

        # SCP-1 P2P transport remains opt-in for now.
        self.scp1_enabled = (
            os.getenv(
                "SYMBIONT_SCP1_P2P",
                "0",
            )
            .strip()
            .lower()
            in {"1", "true", "yes", "on"}
        )

        self._beacon_seen = {}
        self._beacon_seen_lock = threading.RLock()
        self._source_rate = {}
        self._source_rate_lock = threading.RLock()
        self._source_rate_max_entries = 2048
        self._tcp_slots = threading.BoundedSemaphore(
            max(1, int(os.getenv("SYMBIONT_P2P_MAX_CONNECTIONS", "32")))
        )
        self._tcp_rate_limit = max(1, int(os.getenv("SYMBIONT_P2P_TCP_RATE", "12")))
        self._udp_rate_limit = max(1, int(os.getenv("SYMBIONT_P2P_UDP_RATE", "60")))
        self._rate_window_seconds = 60.0
        self.security_startup_guard = None

    def _allow_source(self, address, channel="tcp"):
        """Bound unauthenticated work per source before protocol parsing."""
        host = str(address[0] if isinstance(address, tuple) else address or "unknown")
        limit = self._udp_rate_limit if channel == "udp" else self._tcp_rate_limit
        now = time.monotonic()
        key = (channel, host)
        with self._source_rate_lock:
            cutoff = now - self._rate_window_seconds
            hits = self._source_rate.get(key)
            if hits is None:
                # Never grow beyond the hard cap. Reclaim expired entries when
                # a new source needs a slot; unknown sources fail closed if full.
                if len(self._source_rate) >= self._source_rate_max_entries:
                    stale = [
                        stale_key for stale_key, values in self._source_rate.items()
                        if not values or values[-1] <= cutoff
                    ]
                    for stale_key in stale:
                        self._source_rate.pop(stale_key, None)
                if len(self._source_rate) >= self._source_rate_max_entries:
                    return False
                hits = deque()
                self._source_rate[key] = hits

            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def _sync_scp1_trust(self):
        """Synchronize ENV trust and strictly validated TSK-derived trust."""
        if self.scp1 is None:
            return False

        # An explicitly injected adapter is externally managed.
        if self.scp1 is not self._managed_scp1:
            return False

        trusted_nodes = set(self._scp1_env_trusted_nodes)

        # TSK trust alone is insufficient. Each discovered peer must pass
        # PeerSecurity's CoreNodeBinding and trust-graph checks.
        if self.peer_security is not None:
            try:
                for peer in self.context.get_peers().list_all():
                    node_id = str(getattr(peer, "node_id", ""))
                    node_fingerprint = str(
                        getattr(peer, "node_public_key_fingerprint", "")
                    )
                    if not node_id or not node_fingerprint:
                        continue

                    if self.peer_security.register_trusted(
                        peer.peer_id,
                        node_id,
                        node_fingerprint,
                    ):
                        trusted_nodes.add(node_id)
            except Exception:
                # Fail closed for TSK-derived trust; ENV entries remain.
                pass

        self.scp1.set_trusted_nodes(trusted_nodes)
        return True

    def _deny_start(self, reason):
        """Record a denied P2P startup without weakening the fail-closed result."""
        try:
            self.context.append_event(
                "security.p2p_start_blocked", {"reason": str(reason)}
            )
        except Exception:
            pass
        return False

    def start(self):
        guard = self.security_startup_guard
        if not callable(guard):
            return self._deny_start(
                "Required security startup guard is unavailable"
            )

        try:
            decision = guard(self)
            if not isinstance(decision, tuple) or len(decision) != 2:
                return self._deny_start(
                    "Security startup guard returned an invalid decision"
                )
            allowed, reason = decision
        except Exception as exc:
            return self._deny_start(
                f"Security startup guard failed: {type(exc).__name__}"
            )

        if allowed is not True:
            return self._deny_start(
                reason or "Security startup guard denied the request"
            )

        with self._lifecycle_lock:
            if self.running:
                return False
            if any(thread.is_alive() for thread in self._threads):
                return False
            self._stop_event.clear()
            self.running = True

        try:
            for target, name in (
                (self._udp_listen, "Symbiont-P2P-UDP-Listener"),
                (self._udp_beacon, "Symbiont-P2P-UDP-Beacon"),
                (self._tcp_server, "Symbiont-P2P-TCP-Server"),
            ):
                if not self._spawn_worker(target, name=name):
                    self.stop()
                    return False
        except Exception:
            self.stop()
            raise

        return True

    def stop(self):
        with self._lifecycle_lock:
            self.running = False
            self._stop_event.set()
            sockets = list(self._sockets)
            threads = list(self._threads)

        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass

        current = threading.current_thread()
        for thread in threads:
            if thread is not current:
                thread.join(timeout=3.0)

        with self._lifecycle_lock:
            return not any(
                thread.is_alive()
                for thread in self._threads
                if thread is not current
            )

    def _spawn_worker(self, target, args=(), name=None):
        with self._lifecycle_lock:
            if not self.running or self._stop_event.is_set():
                return False

            def run():
                try:
                    target(*args)
                finally:
                    with self._lifecycle_lock:
                        self._threads.discard(threading.current_thread())

            thread = threading.Thread(
                target=run,
                name=name,
                daemon=True,
            )
            self._threads.add(thread)
            try:
                thread.start()
            except Exception:
                self._threads.discard(thread)
                raise

            return True

    def _register_socket(self, sock):
        with self._lifecycle_lock:
            if not self.running or self._stop_event.is_set():
                try:
                    sock.close()
                except OSError:
                    pass
                return False

            self._sockets.add(sock)
            return True

    def _unregister_socket(self, sock):
        lock = getattr(self, "_lifecycle_lock", None)
        sockets = getattr(self, "_sockets", None)

        if lock is None or sockets is None:
            return

        with lock:
            sockets.discard(sock)

    # Length-prefixed TCP framing for multi-message SCP-1 sessions.
    _TCP_FRAME_HEADER = struct.Struct("!I")
    _TCP_FRAME_MAX = 1024 * 1024

    @classmethod
    def _recv_exact(cls, conn, size):
        if type(size) is not int or size < 0:
            raise ValueError("Invalid TCP frame size")

        chunks = []
        remaining = size

        while remaining:
            chunk = conn.recv(remaining)
            if not chunk:
                raise ConnectionError("Incomplete TCP frame")
            chunks.append(chunk)
            remaining -= len(chunk)

        return b"".join(chunks)

    @classmethod
    def _send_tcp_frame(cls, conn, payload):
        raw = canonical_json(payload).encode("utf-8")
        if not raw or len(raw) > cls._TCP_FRAME_MAX:
            raise ValueError("TCP frame size out of range")

        header = cls._TCP_FRAME_HEADER.pack(len(raw))
        conn.sendall(header + raw)

    @classmethod
    def _recv_tcp_frame(cls, conn):
        header = cls._recv_exact(conn, cls._TCP_FRAME_HEADER.size)
        size = cls._TCP_FRAME_HEADER.unpack(header)[0]

        if size < 1 or size > cls._TCP_FRAME_MAX:
            raise ValueError("TCP frame size out of range")

        raw = cls._recv_exact(conn, size)
        value = json.loads(raw.decode("utf-8"))

        if not isinstance(value, dict):
            raise ValueError("TCP frame must contain a JSON object")

        return value

    def _scp1_wrap(self, payload, message_type="P2P"):
        if (
            not self.scp1_enabled
            or self.scp_identity is None
            or SCP1 is None
        ):
            return None

        packet = SCP1.build_payload(
            node_id=self.scp_identity.node_id,
            public_key=self.scp_identity.public_key,
            payload=payload,
            capability="network.send",
            message_type=message_type,
        )

        packet = SCP1.sign(
            self.scp_identity.private_key,
            packet,
        )

        return {"scp1": packet}

    def _scp1_unwrap(self, wire, expected_peer_id=None, return_identity=False):
        if (
            not self.scp1_enabled
            or self.scp1 is None
            or SCP1 is None
        ):
            return None

        if not isinstance(wire, dict):
            return None

        packet = wire.get("scp1")

        if not isinstance(packet, dict):
            return None

        self._sync_scp1_trust()
        if not self.scp1.verify(packet):
            return None

        if (
            expected_peer_id is not None
            and str(packet.get("node_id", "")) != str(expected_peer_id)
        ):
            return None

        payload = packet.get("payload")

        if not isinstance(payload, dict):
            return None

        if return_identity:
            try:
                public_pem = base64.b64decode(
                    packet["public_key"], validate=True
                )
            except Exception:
                return None
            return payload, {
                "node_id": str(packet.get("node_id", "")),
                "public_key_fingerprint": hashlib.sha256(public_pem).hexdigest(),
            }

        return payload

    def _scp1_receive_checked(
        self, wire, expected_type, expected_peer_id=None
    ):
        """Verify one SCP-1 packet exactly once, then enforce its envelope."""
        unwrapped = self._scp1_unwrap(
            wire,
            expected_peer_id=expected_peer_id,
            return_identity=True,
        )
        if unwrapped is None:
            return None

        packet = wire.get("scp1") if isinstance(wire, dict) else None
        if not isinstance(packet, dict):
            return None

        if packet.get("type") != expected_type:
            return None

        if packet.get("capability") != "network.send":
            return None

        return unwrapped

    def _scp1_verified_peer(self, core_id, signer):
        """Resolve a peer only when its stored Node identity and TSK binding match."""
        if not isinstance(core_id, str) or not core_id.strip():
            return None
        if not isinstance(signer, dict):
            return None

        peer = self.context.get_peers().get(core_id)
        if peer is None:
            return None

        stored_node_id = str(getattr(peer, "node_id", ""))
        stored_fingerprint = str(
            getattr(peer, "node_public_key_fingerprint", "")
        )

        if not stored_node_id or not stored_fingerprint:
            return None

        if signer.get("node_id") != stored_node_id:
            return None

        if signer.get("public_key_fingerprint") != stored_fingerprint:
            return None

        if not self._scp1_binding_matches(core_id, peer, signer):
            return None

        return peer

    def _scp1_binding_matches(self, sender, peer, signer):
        """Require a persisted owner-confirmed Core ID <-> SCP-1 key binding."""
        if not sender or peer is None or not isinstance(signer, dict):
            return False
        tsk = self.context.get_tsk()
        if tsk is None:
            return False
        try:
            core_fp = hashlib.sha256(
                str(peer.public_key).encode("utf-8")
            ).hexdigest()
            node_id = str(signer.get("node_id", ""))
            node_fp = str(signer.get("public_key_fingerprint", ""))
            return any(
                item.get("identity_type") == "CoreNodeBinding"
                and item.get("status") == "owner_confirmed"
                and item.get("core_id") == str(sender)
                and item.get("core_public_key_fingerprint") == core_fp
                and item.get("node_id") == node_id
                and item.get("node_public_key_fingerprint") == node_fp
                for item in tsk.list_identity_bindings()
            )
        except Exception:
            return False

    def _verify_beacon_wire(self, wire):
        """Authenticate discovery announcements without granting peer trust."""
        if SCP1 is None or not isinstance(wire, dict):
            return None

        packet = wire.get("scp1")
        if not isinstance(packet, dict):
            return None

        try:
            if not SCP1.verify(packet):
                return None

            if packet.get("type") != "BEACON":
                return None
            if packet.get("capability") != "network.discovery":
                return None

            payload = packet.get("payload")
            if not isinstance(payload, dict):
                return None

            core_id = payload.get("core_id")
            core_public_key = payload.get("core_public_key")
            tcp_port = payload.get("tcp_port")

            if not isinstance(core_id, str) or not core_id.strip():
                return None
            if not isinstance(core_public_key, str) or not core_public_key.strip():
                return None
            if type(tcp_port) is not int or not 1 <= tcp_port <= 65535:
                return None

            node_id = str(packet.get("node_id", ""))
            packet_id = str(packet.get("packet_id", ""))
            if not node_id or not packet_id:
                return None

            now = unix_time()
            replay_key = (node_id, packet_id)

            with self._beacon_seen_lock:
                self._beacon_seen = {
                    key: seen_at
                    for key, seen_at in self._beacon_seen.items()
                    if now - seen_at <= 300
                }

                if replay_key in self._beacon_seen:
                    return None

                if len(self._beacon_seen) >= 4096:
                    oldest = min(
                        self._beacon_seen,
                        key=self._beacon_seen.get,
                    )
                    self._beacon_seen.pop(oldest, None)

                self._beacon_seen[replay_key] = now

            return payload, node_id

        except Exception:
            return None

    def _udp_beacon(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if not self._register_socket(sock):
                return

            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

            while self.running and not self._stop_event.is_set():
                try:
                    if self.scp_identity is not None and SCP1 is not None:
                        payload = {
                            "core_id": self.context.node_id(),
                            "core_public_key": self.context.node_public_key(),
                            "name": self.context.profile_name(),
                            "role": self.context.profile_role(),
                            "tcp_port": self.tcp_port,
                            "battery": self.context.battery(),
                        }

                        packet = SCP1.build_payload(
                            node_id=self.scp_identity.node_id,
                            public_key=self.scp_identity.public_key,
                            payload=payload,
                            capability="network.discovery",
                            message_type="BEACON",
                        )
                        packet = SCP1.sign(
                            self.scp_identity.private_key,
                            packet,
                        )

                        raw = canonical_json({"scp1": packet}).encode("utf-8")

                        for target in broadcast_targets():
                            if self._stop_event.is_set():
                                break
                            try:
                                sock.sendto(raw, (target, self.udp_port))
                            except OSError:
                                if self._stop_event.is_set():
                                    break
                            except Exception:
                                pass

                except Exception:
                    pass

                if self._stop_event.wait(P2P_BROADCAST_INTERVAL):
                    break

        finally:
            self._unregister_socket(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _udp_listen(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if not self._register_socket(sock):
                return

            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", self.udp_port))
            sock.settimeout(1.0)

            while self.running and not self._stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(4096)
                    if not self._allow_source(addr, channel="udp"):
                        continue
                    wire = json.loads(data.decode("utf-8"))

                    verified = self._verify_beacon_wire(wire)
                    if verified is None:
                        continue

                    payload, node_id = verified

                    if (
                        self.scp_identity is not None
                        and node_id == self.scp_identity.node_id
                    ):
                        continue

                    peer_id = payload["core_id"]
                    if peer_id == self.context.node_id():
                        continue

                    # SCP1.verify() has authenticated this beacon signer.
                    # Store the signer's Node identity separately from Core ID.
                    try:
                        packet = wire["scp1"]
                        if str(packet.get("node_id", "")) != str(node_id):
                            continue

                        signer_public_key = base64.b64decode(
                            packet["public_key"], validate=True
                        )
                        node_fingerprint = hashlib.sha256(
                            signer_public_key
                        ).hexdigest()
                    except Exception:
                        continue

                    public_key = payload["core_public_key"]
                    was_new = self.context.get_peers().get(peer_id) is None

                    self.context.get_peers().upsert(
                        peer_id,
                        public_key,
                        addr[0],
                        payload["tcp_port"],
                        payload.get("name", "?"),
                        payload.get("role", "?"),
                        node_id=node_id,
                        node_public_key_fingerprint=node_fingerprint,
                    )

                    # Discovery alone grants no trust. This sync admits the
                    # Node only if PeerSecurity validates its TSK binding.
                    self._sync_scp1_trust()

                    if was_new:
                        self.context.remember(
                            f"Обнаружен Symbiont: {payload.get('name')} ({peer_id[:12]})",
                            kind="network",
                            importance=4,
                            source="p2p",
                        )
                        print(
                            f"\n[P2P] 🎯 {payload.get('name')} "
                            f"[{payload.get('role', '?')}] @ {addr[0]}"
                        )

                except socket.timeout:
                    continue
                except OSError:
                    if self._stop_event.is_set():
                        break
                except Exception:
                    pass

        except OSError:
            if not self._stop_event.is_set():
                self.context.append_event(
                    "p2p.udp_listener_failed",
                    {"error_type": "OSError"},
                )
        finally:
            self._unregister_socket(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _tcp_server(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if not self._register_socket(sock):
                return

            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", self.tcp_port))
            sock.listen(8)
            sock.settimeout(1.0)

            while self.running and not self._stop_event.is_set():
                try:
                    conn, addr = sock.accept()

                    if not self._allow_source(addr, channel="tcp"):
                        conn.close()
                        continue
                    if not self._tcp_slots.acquire(blocking=False):
                        conn.close()
                        continue
                    if not self._register_socket(conn):
                        self._tcp_slots.release()
                        conn.close()
                        continue

                    if not self._spawn_worker(
                        self._handle_tcp,
                        args=(conn, addr, True),
                        name="Symbiont-P2P-TCP-Client",
                    ):
                        self._unregister_socket(conn)
                        self._tcp_slots.release()
                        conn.close()

                except socket.timeout:
                    continue
                except OSError:
                    if self._stop_event.is_set():
                        break
                except Exception:
                    pass

        except OSError:
            if not self._stop_event.is_set():
                self.context.append_event(
                    "p2p.tcp_server_failed",
                    {"error_type": "OSError"},
                )
        finally:
            self._unregister_socket(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _scp1_server_handshake(self, conn):
        """Complete mutual SCP-1 authentication on the current TCP connection."""
        if NodeHandshake is None or self.scp_identity is None:
            return None

        try:
            # Phase 1: receive and authenticate HELLO exactly once.
            hello_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                hello_wire, expected_type="HANDSHAKE"
            )
            if received is None:
                return None

            hello_payload, hello_signer = received
            core_id = hello_payload.get("core_id")
            peer = self._scp1_verified_peer(core_id, hello_signer)
            if peer is None:
                return None

            peer_node_id = str(getattr(peer, "node_id", ""))
            if not peer_node_id:
                return None

            handshake = NodeHandshake(
                self.scp_identity,
                scp=SCP1,
                expected_peer_node_id=peer_node_id,
            )

            challenge = handshake.create_challenge(
                hello_payload, peer_node_id
            )
            if challenge is None:
                return None

            self._send_tcp_frame(conn, {"scp1": challenge})

            # Phase 2: authenticate FINISH from the same bound peer.
            finish_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                finish_wire,
                expected_type="HANDSHAKE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            finish_payload, finish_signer = received
            if finish_payload.get("core_id") != core_id:
                return None

            if not self._scp1_verified_peer(core_id, finish_signer):
                return None

            if not handshake.accept_finish(
                finish_payload, peer_node_id
            ):
                return None

            # The server sends ESTABLISHED only after validating FINISH.
            established = handshake.established()
            self._send_tcp_frame(conn, {"scp1": established})

            return peer, handshake

        except Exception:
            return None

    def _handle_tcp(self, conn, addr, slot_acquired=False):
        try:
            if not self.scp1_enabled:
                conn.sendall(canonical_json({
                    "status": "UNAUTHORIZED",
                    "reason": "scp1_required",
                }).encode("utf-8"))
                return

            conn.settimeout(8.0)

            # Mutual authentication is mandatory before any operation.
            result = self._scp1_server_handshake(conn)
            if result is None:
                return

            peer, handshake = result
            peer_id = str(peer.peer_id)
            peer_node_id = str(getattr(peer, "node_id", ""))

            wire = self._recv_tcp_frame(conn)
            received = self._scp1_unwrap(
                wire,
                expected_peer_id=peer_node_id,
                return_identity=True,
            )
            if received is None:
                return

            req, signer = received
            envelope = wire.get("scp1", {}) if isinstance(wire, dict) else {}
            action = req.get("action")

            valid = (
                isinstance(action, str)
                and bool(action)
                and envelope.get("type") == action
                and envelope.get("capability") == "network.send"
                and self.context.check_permission("network_receive")
                and req.get("sender") == peer_id
                and req.get("session_id") == handshake.session_id
                and self._scp1_verified_peer(peer_id, signer) is not None
            )

            if not valid:
                response = {"status": "UNAUTHORIZED"}
            elif action == "QUEST_OFFER":
                response = self.context.handle_quest(req)
            elif action == "QUEST_PAYMENT":
                quest_id = req.get("quest_id")
                creator = req.get("creator")
                worker = req.get("worker")
                reward = req.get("reward")
                currency = req.get("currency")

                if creator != peer_id:
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "creator_sender_mismatch",
                    }
                elif worker != self.context.node_id():
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "worker_mismatch",
                    }
                elif not quest_id:
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "missing_quest_id",
                    }
                elif (
                    not isinstance(reward, (int, float))
                    or isinstance(reward, bool)
                    or reward <= 0
                ):
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "invalid_reward",
                    }
                elif currency != CURRENCY:
                    response = {
                        "status": "PAYMENT_REJECTED",
                        "reason": "invalid_currency",
                    }
                else:
                    received_payment = self.context.receive_payment(
                        quest_id,
                        float(reward),
                        creator,
                        worker,
                        currency,
                    )
                    if received_payment:
                        response = {
                            "status": "PAYMENT_RECEIVED",
                            "quest_id": quest_id,
                            "worker": worker,
                            "reward": float(reward),
                            "currency": currency,
                        }
                    else:
                        response = {
                            "status": "PAYMENT_REJECTED",
                            "reason": "duplicate_or_invalid_payment",
                            "quest_id": quest_id,
                        }
            elif action == "PING":
                response = {
                    "status": "PONG",
                    "sender": self.context.node_id(),
                }
            else:
                response = {"status": "UNKNOWN"}

            if not isinstance(response, dict):
                return

            response["session_id"] = handshake.session_id
            wrapped = self._scp1_wrap(
                response,
                message_type="RESPONSE",
            )
            if wrapped is not None:
                self._send_tcp_frame(conn, wrapped)

        except Exception:
            pass
        finally:
            self._unregister_socket(conn)
            try:
                conn.close()
            except Exception:
                pass
            if slot_acquired:
                try:
                    self._tcp_slots.release()
                except ValueError:
                    pass

    def send_to(self, peer_id, packet):
        if (
            not self.scp1_enabled
            or self.scp_identity is None
            or NodeHandshake is None
            or not isinstance(packet, dict)
        ):
            return None

        if not self.context.check_permission("network_send"):
            return None

        peer = self.context.get_peers().get(peer_id)
        if peer is None:
            return None

        peer_node_id = str(getattr(peer, "node_id", ""))
        peer_fingerprint = str(
            getattr(peer, "node_public_key_fingerprint", "")
        )
        action = packet.get("action")

        if not peer_node_id or not peer_fingerprint:
            return None
        if not isinstance(action, str) or not action:
            return None

        expected_signer = {
            "node_id": peer_node_id,
            "public_key_fingerprint": peer_fingerprint,
        }
        if not self._scp1_binding_matches(
            peer_id, peer, expected_signer
        ):
            return None

        conn = None
        try:
            conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            conn.settimeout(8.0)
            conn.connect((peer.address, peer.tcp_port))

            local_core_id = self.context.node_id()
            handshake = NodeHandshake(
                self.scp_identity,
                scp=SCP1,
                expected_peer_node_id=peer_node_id,
            )

            # HELLO
            hello = handshake.hello(core_id=local_core_id)
            self._send_tcp_frame(conn, {"scp1": hello})

            # CHALLENGE
            challenge_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                challenge_wire,
                expected_type="HANDSHAKE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            challenge_payload, challenge_signer = received
            if self._scp1_verified_peer(
                peer_id, challenge_signer
            ) is None:
                return None
            if not handshake.accept_challenge(
                challenge_payload, peer_node_id
            ):
                return None

            # FINISH
            finish = handshake.finish(core_id=local_core_id)
            self._send_tcp_frame(conn, {"scp1": finish})

            # ESTABLISHED
            established_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                established_wire,
                expected_type="HANDSHAKE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            established_payload, established_signer = received
            if self._scp1_verified_peer(
                peer_id, established_signer
            ) is None:
                return None
            if not handshake.accept_established(
                established_payload, peer_node_id
            ):
                return None
            if handshake.state != NodeHandshake.ESTABLISHED:
                return None

            # Preserve caller data; add transport fields to a copy.
            request = dict(packet)
            request["sender"] = local_core_id
            request["session_id"] = handshake.session_id

            wire = self._scp1_wrap(
                request,
                message_type=action,
            )
            if wire is None:
                return None
            self._send_tcp_frame(conn, wire)

            # RESPONSE
            response_wire = self._recv_tcp_frame(conn)
            received = self._scp1_receive_checked(
                response_wire,
                expected_type="RESPONSE",
                expected_peer_id=peer_node_id,
            )
            if received is None:
                return None

            response_payload, response_signer = received
            if self._scp1_verified_peer(
                peer_id, response_signer
            ) is None:
                return None
            if response_payload.get("session_id") != handshake.session_id:
                return None

            result = dict(response_payload)
            result.pop("session_id", None)
            return result

        except Exception:
            return None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

# ============================================================
# QUESTS
# ============================================================

@dataclass
class Quest:
    quest_id: str; title: str; description: str; reward: float; creator: str
    status: str = "open"; assignee: Optional[str] = None
    created_at: str = field(default_factory=now_iso)
    completed_at: Optional[str] = None
    required_rank: str = ""


@dataclass(frozen=True)
class QuestBoardContext:
    """Narrow operation boundary exposed to QuestBoard (no Core reference).

    Every field is a callable evaluated at use time, so objects that are
    created late (P2P) or may be replaced (settlement) keep their old
    late-binding behaviour.
    """

    node_id: Callable[[], str]
    check_permission: Callable[[str], bool]
    battery: Callable[[], Optional[float]]
    think: Callable[[str], Dict[str, Any]]
    remember: Callable[..., Any]
    append_event: Callable[[str, Dict[str, Any]], Any]
    read_events: Callable[[], List[Dict[str, Any]]]
    journal_path: Callable[[], Optional[Any]]
    get_settlement: Callable[[], Any]
    get_balance: Callable[[], float]
    send_to_peer: Callable[[str, Dict[str, Any]], Any]
    finalize_payment: Callable[..., Any]


class QuestBoard:
    def __init__(self, context: QuestBoardContext):
        if not isinstance(context, QuestBoardContext):
            raise TypeError("QuestBoard requires QuestBoardContext")
        self.context = context
        self.lock = threading.RLock(); self.quests: Dict[str, Quest] = {}
        self._incoming_lock = threading.RLock()
        self._incoming_status = {}
        self._incoming_history_error = None
        journal_path = self.context.journal_path()
        self._incoming_db_path = (
            Path(str(journal_path) + ".incoming.sqlite3")
            if journal_path is not None else None
        )
        try:
            if self._incoming_db_path is None:
                raise RuntimeError("durable quest claim storage requires a file-backed EventJournal")
            self._incoming_db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(self._incoming_db_path), timeout=15.0) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS incoming_quests ("
                    "quest_id TEXT PRIMARY KEY, "
                    "status TEXT NOT NULL CHECK(status IN ('started','done')), "
                    "updated_at TEXT NOT NULL)"
                )
                db.commit()
            self._sync_incoming_status_from_journal()
        except Exception as exc:
            self._incoming_history_error = f"{type(exc).__name__}: {exc}"

    def _sync_incoming_status_from_journal(self):
        events = self.context.read_events()
        with sqlite3.connect(str(self._incoming_db_path), timeout=15.0) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            for event in events:
                payload = event.get("payload", {})
                quest_id = str(payload.get("quest_id", "")) if isinstance(payload, dict) else ""
                if not quest_id:
                    continue
                event_type = event.get("type")
                status = "started" if event_type == "quest.incoming.started" else (
                    "done" if event_type == "quest.incoming.done" else None
                )
                if status:
                    db.execute(
                        "INSERT INTO incoming_quests(quest_id,status,updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(quest_id) DO UPDATE SET "
                        "status=CASE WHEN excluded.status='done' THEN 'done' "
                        "ELSE incoming_quests.status END, updated_at=excluded.updated_at",
                        (quest_id, status, now_iso()),
                    )
            db.commit()

    def _claim_incoming_quest(self, quest_id):
        """Atomically claim a quest across threads and independent processes."""
        with sqlite3.connect(str(self._incoming_db_path), timeout=15.0) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status FROM incoming_quests WHERE quest_id=?", (str(quest_id),)
            ).fetchone()
            if row is not None:
                status = row[0]
                if status not in {"started", "done"}:
                    raise ValueError("invalid durable incoming quest status")
                db.commit()
                return status
            db.execute(
                "INSERT INTO incoming_quests(quest_id,status,updated_at) VALUES(?,?,?)",
                (str(quest_id), "started", now_iso()),
            )
            db.commit()
            return None

    def _complete_incoming_quest(self, quest_id):
        with sqlite3.connect(str(self._incoming_db_path), timeout=15.0) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute(
                "UPDATE incoming_quests SET status='done', updated_at=? WHERE quest_id=?",
                (now_iso(), str(quest_id)),
            )
            db.commit()

    def create(self, title, description, reward, creator, required_rank=""):
        if reward < 0: raise ValueError("Reward >= 0")
        q = Quest("quest-" + uuid.uuid4().hex[:10], title.strip(), description.strip(),
                  float(reward), creator, required_rank=required_rank)
        with self.lock:
            self.quests[q.quest_id] = q
            self.context.append_event("quest.created", asdict(q))
        return q

    def delegate(self, title, description, reward, peer_id, required_rank=""):
        if isinstance(reward, bool):
            return None, "Некорректная награда"
        try:
            reward = float(reward)
        except (TypeError, ValueError, OverflowError):
            return None, "Некорректная награда"
        if not math.isfinite(reward) or reward <= 0:
            return None, "Некорректная награда"

        # Do not create/persist a quest until settlement is available and the
        # reward has actually been reserved. Otherwise a failed delegation
        # leaves an orphan quest in memory and in the journal.
        settlement = self.context.get_settlement()
        if settlement is None:
            return None, "SecureSettlement недоступен"

        if self.context.get_balance() < reward:
            return None, "Недостаточно средств"

        q = Quest(
            "quest-" + uuid.uuid4().hex[:10],
            title.strip(),
            description.strip(),
            reward,
            self.context.node_id(),
            required_rank=required_rank,
        )

        try:
            reserved = settlement.reserve(
                q.quest_id,
                q.reward,
                creator_node=q.creator,
                worker_node=peer_id,
            )
        except Exception as exc:
            # A settlement implementation may fail after the economy has
            # reserved funds (for example, while writing its audit record).
            # Attempt compensation; never create the quest on this path.
            try:
                refunded = settlement.refund(q.quest_id)
            except Exception as refund_exc:
                return None, (
                    "Ошибка резервирования; возврат резерва требует восстановления: "
                    f"{type(refund_exc).__name__}: {refund_exc}"
                )
            if refunded is False:
                return None, (
                    "Ошибка резервирования; резерв не удалось подтвердённо вернуть, "
                    "требуется восстановление"
                )
            return None, f"Ошибка резервирования: {type(exc).__name__}: {exc}"

        if not reserved:
            return None, "Не удалось зарезервировать награду"

        try:
            # Journal first, then publish in-memory. If journal persistence
            # fails, compensate the already-created escrow below.
            self.context.append_event("quest.created", asdict(q))
        except Exception as exc:
            try:
                refunded = settlement.refund(q.quest_id)
            except Exception as refund_exc:
                return None, (
                    "Не удалось записать задание; возврат резерва требует восстановления: "
                    f"{type(refund_exc).__name__}: {refund_exc}"
                )
            if refunded is False:
                return None, (
                    "Не удалось записать задание; резерв не удалось вернуть, "
                    "требуется восстановление"
                )
            return None, f"Не удалось сохранить задание: {type(exc).__name__}: {exc}"

        with self.lock:
            self.quests[q.quest_id] = q

        packet = {
            "action": "QUEST_OFFER",
            "quest_id": q.quest_id,
            "title": q.title,
            "description": q.description,
            "reward": q.reward,
            "creator": q.creator,
            "required_rank": required_rank,
        }

        resp = self.context.send_to_peer(peer_id, packet)

        if resp and resp.get("status") == "COMPLETED":
            payment_packet = {
                "action": "QUEST_PAYMENT",
                "quest_id": q.quest_id,
                "creator": q.creator,
                "worker": peer_id,
                "reward": q.reward,
                "currency": CURRENCY,
            }

            payment_resp = self.context.send_to_peer(peer_id, payment_packet)

            if payment_resp and payment_resp.get("status") == "PAYMENT_RECEIVED":
                finalized = self.context.finalize_payment(
                    q.quest_id,
                    worker_node=peer_id,
                )

                if finalized is not False:
                    q.status = "completed"
                    q.assignee = peer_id
                    q.completed_at = now_iso()
                    self.context.append_event(
                        "quest.delegated.done",
                        {
                            "quest_id": q.quest_id,
                            "peer": peer_id,
                            "result": resp.get("result", "")[:500],
                        },
                    )
                    return q, resp.get("result", "")

                settlement.freeze(
                    q.quest_id,
                    "Quest completed and payment received but escrow finalization failed",
                )
                return q, "Квест выполнен, выплата получена, но escrow не финализирован"

            settlement.freeze(
                q.quest_id,
                "Quest completed but worker payment was not confirmed",
            )
            return q, "Квест выполнен, но выплата не подтверждена"

        # Peer unavailable / rejected: return reserved reward.
        settlement.refund(q.quest_id)
        return q, "Пир недоступен"

    def handle_incoming(self, packet):
        # Serialize claim/check/execute within this Core process. The durable
        # started event makes a crash fail closed rather than execute twice.
        with self._incoming_lock:
            return self._handle_incoming_locked(packet)

    def _handle_incoming_locked(self, packet):
        if not self.context.check_permission("task_execution"):
            return {
                "status": "REJECTED",
                "reason": "task_execution_permission_denied",
                "worker": self.context.node_id(),
                "battery": None,
            }
        if not isinstance(packet, dict):
            return {"status": "REJECTED", "reason": "invalid_quest_packet"}

        quest_id = packet.get("quest_id")
        desc = packet.get("description", "")
        raw_reward = packet.get("reward", 0)
        sender = packet.get("sender")

        if not isinstance(quest_id, str) or not quest_id.strip() or len(quest_id) > 128:
            return {"status": "REJECTED", "reason": "invalid_quest_id"}
        if not isinstance(sender, str) or not sender:
            return {"status": "REJECTED", "reason": "invalid_quest_sender"}
        if not isinstance(desc, str) or not desc.strip() or len(desc) > 10000:
            return {"status": "REJECTED", "reason": "invalid_quest_description"}
        if isinstance(raw_reward, bool):
            return {"status": "REJECTED", "reason": "invalid_quest_reward"}
        try:
            reward = float(raw_reward)
        except (TypeError, ValueError, OverflowError):
            return {"status": "REJECTED", "reason": "invalid_quest_reward"}
        if not math.isfinite(reward) or reward <= 0:
            return {"status": "REJECTED", "reason": "invalid_quest_reward"}

        batt = self.context.battery()
        if batt is None:
            self.context.append_event(
                "quest.rejected.battery_unavailable",
                {"quest_id": quest_id, "reason": "sensor_read_denied"},
            )
            return {
                "status": "REJECTED",
                "reason": "Battery status unavailable; sensor permission required",
                "worker": self.context.node_id(),
                "battery": None,
            }

        if batt < BATTERY_MIN:
            self.context.append_event(
                "quest.rejected.battery",
                {"quest_id": quest_id, "battery": batt},
            )
            return {
                "status": "REJECTED",
                "reason": f"Low battery ({batt:.1f}%)",
                "worker": self.context.node_id(),
                "battery": batt,
            }

        # Durable at-most-once claim. A crash after STARTED is not retried
        # automatically; manual recovery is safer than duplicate execution.
        if self._incoming_history_error is not None:
            return {
                "status": "REJECTED",
                "reason": "quest_history_unavailable",
                "worker": self.context.node_id(),
                "battery": batt,
            }
        if not quest_id:
            return {
                "status": "REJECTED",
                "reason": "missing_quest_id",
                "worker": self.context.node_id(),
                "battery": batt,
            }
        try:
            prior_status = self._claim_incoming_quest(quest_id)
        except Exception as exc:
            self._incoming_history_error = f"{type(exc).__name__}: {exc}"
            return {
                "status": "REJECTED", "reason": "quest_claim_storage_unavailable",
                "worker": self.context.node_id(), "battery": batt,
            }
        if prior_status == "done":
            return {
                "status": "REPLAYED", "quest_id": quest_id,
                "worker": self.context.node_id(), "battery": batt,
            }
        if prior_status == "started":
            return {
                "status": "IN_PROGRESS_OR_RECOVERY_REQUIRED",
                "quest_id": quest_id,
                "worker": self.context.node_id(), "battery": batt,
            }

        try:
            self.context.append_event(
                "quest.incoming.started",
                {"quest_id": quest_id, "from": sender},
            )
        except Exception:
            # The durable SQLite claim remains started: fail closed on retry.
            raise
        self._incoming_status[str(quest_id)] = "started"
        result = self.context.think(desc)
        self.context.remember(
            f"Выполнен квест от {sender[:12]}: {packet.get('title')}",
            kind="quest", importance=6, source="p2p")
        self.context.append_event("quest.incoming.done",
                                 {"quest_id": quest_id, "from": sender, "reward": reward})
        self._complete_incoming_quest(quest_id)
        self._incoming_status[str(quest_id)] = "done"
        return {"status": "COMPLETED", "result": result["response"][:1000],
                "worker": self.context.node_id(), "battery": batt}


# ============================================================
# ECONOMY
# ============================================================

class EconomyStateError(RuntimeError):
    """Persisted economy state is unreadable or invalid."""


@dataclass
class Wallet:
    balance: float = 0.0; lifetime_received: float = 0.0; lifetime_spent: float = 0.0


class Economy:
    def __init__(self, path, journal):
        self.path = path; self.journal = journal; self.lock = threading.RLock()
        self.wallet = Wallet(); self.last_food = None; self.escrow = {}; self.payments = {}; self.mint_operations = {}
        self.journal_outbox = []; self.last_outbox_error = None
        self._outbox_needs_reconcile = True
        self._execution_proofs = {}
        self._journal_index_error = None
        self._load()
        # Last successfully persisted state is the rollback point for failed
        # atomic writes. Mutators update memory before calling _save().
        self._persisted_state = self._snapshot_state()
        self._flush_journal_outbox(reconcile=True)
        try:
            self.journal.add_listener(self._index_journal_event, replay_existing=True)
        except Exception as exc:
            self._journal_index_error = f"{type(exc).__name__}: {exc}"

    def _load(self):
        if not self.path.exists():
            return

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise EconomyStateError(
                f"Cannot read economy state {self.path}: invalid JSON or I/O error"
            ) from exc

        if not isinstance(data, dict):
            raise EconomyStateError("Economy state must be a JSON object")

        wallet_data = data.get("wallet")
        if not isinstance(wallet_data, dict):
            raise EconomyStateError("Economy state has no valid wallet object")

        def nonnegative_number(value, field):
            if isinstance(value, bool):
                raise EconomyStateError(f"Invalid numeric field: {field}")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise EconomyStateError(
                    f"Invalid numeric field: {field}"
                ) from exc
            if not __import__("math").isfinite(number) or number < 0:
                raise EconomyStateError(
                    f"Out-of-range numeric field: {field}"
                )
            return number

        wallet = Wallet(
            nonnegative_number(wallet_data.get("balance", 0), "wallet.balance"),
            nonnegative_number(
                wallet_data.get("lifetime_received", 0),
                "wallet.lifetime_received",
            ),
            nonnegative_number(
                wallet_data.get("lifetime_spent", 0),
                "wallet.lifetime_spent",
            ),
        )

        currency = data.get("currency", CURRENCY)
        if currency != CURRENCY:
            raise EconomyStateError(
                f"Unexpected economy currency: {currency!r}"
            )

        escrow = data.get("escrow", {})
        payments = data.get("payments", {})
        mint_operations = data.get("mint_operations", {})
        journal_outbox = data.get("journal_outbox", [])
        if not isinstance(journal_outbox, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("outbox_id"), str)
            or not isinstance(item.get("event_type"), str)
            or not isinstance(item.get("payload"), dict)
            for item in journal_outbox
        ):
            raise EconomyStateError("Economy journal_outbox must be a list of valid events")
        if not isinstance(escrow, dict):
            raise EconomyStateError("Economy escrow must be an object")
        if not isinstance(payments, dict):
            raise EconomyStateError("Economy payments must be an object")
        if not isinstance(mint_operations, dict):
            raise EconomyStateError("Economy mint_operations must be an object")

        for name, records in (
            ("escrow", escrow),
            ("payments", payments),
            ("mint_operations", mint_operations),
        ):
            for key, record in records.items():
                if not isinstance(key, str) or not isinstance(record, dict):
                    raise EconomyStateError(f"Invalid {name} record")

        last_food = data.get("last_food_allocation")
        if last_food is not None and not isinstance(last_food, str):
            raise EconomyStateError("Invalid last_food_allocation")

        # Publish state only after all fields pass validation.
        self.wallet = wallet
        self.last_food = last_food
        self.escrow = escrow
        self.payments = payments
        self.mint_operations = mint_operations
        self.journal_outbox = journal_outbox


    def _index_journal_event(self, event):
        if event.get("type") != "quest.incoming.done":
            return
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return
        quest_id = str(payload.get("quest_id", ""))
        if quest_id:
            self._execution_proofs.setdefault(quest_id, []).append(event)

    def _snapshot_state(self):
        return {
            "wallet": asdict(self.wallet),
            "last_food_allocation": self.last_food,
            "escrow": copy.deepcopy(self.escrow),
            "payments": copy.deepcopy(self.payments),
            "mint_operations": copy.deepcopy(self.mint_operations),
            "journal_outbox": copy.deepcopy(self.journal_outbox),
        }

    def _restore_persisted_state(self):
        snapshot = copy.deepcopy(self._persisted_state)
        self.wallet = Wallet(**snapshot["wallet"])
        self.last_food = snapshot["last_food_allocation"]
        self.escrow = snapshot["escrow"]
        self.payments = snapshot["payments"]
        self.mint_operations = snapshot["mint_operations"]
        self.journal_outbox = snapshot["journal_outbox"]

    def _save(self):
        data = {
            "wallet": asdict(self.wallet),
            "last_food_allocation": self.last_food,
            "currency": CURRENCY,
            "escrow": self.escrow,
            "payments": self.payments,
            "mint_operations": self.mint_operations,
            "journal_outbox": self.journal_outbox,
        }
        try:
            atomic_write(
                self.path,
                json.dumps(data, ensure_ascii=False, indent=2),
            )
        except Exception:
            # Keep the live Economy consistent with the last durable state.
            self._restore_persisted_state()
            raise
        self._persisted_state = self._snapshot_state()

    def _commit_event(self, event_type, payload):
        """Persist state and an outbox record before delivering the journal event."""
        outbox_id = uuid.uuid4().hex
        event_payload = dict(payload)
        event_payload["_outbox_id"] = outbox_id
        self.journal_outbox.append({
            "outbox_id": outbox_id,
            "event_type": str(event_type),
            "payload": event_payload,
        })
        self._save()
        self._flush_journal_outbox()

    def _flush_journal_outbox(self, reconcile=False):
        self.last_outbox_error = None
        if not self.journal_outbox:
            self._outbox_needs_reconcile = False
            return True
        try:
            delivered = set()
            if reconcile or self._outbox_needs_reconcile:
                valid, _ = self.journal.verify()
                if not valid:
                    raise ValueError("EventJournal integrity check failed")
                delivered = {
                    str(event.get("payload", {}).get("_outbox_id"))
                    for event in self.journal.all_events()
                    if isinstance(event.get("payload"), dict)
                }
            for item in self.journal_outbox:
                if item["outbox_id"] not in delivered:
                    self.journal.append(item["event_type"], item["payload"])
                delivered.add(item["outbox_id"])
            self.journal_outbox = []
            self._save()
            self._outbox_needs_reconcile = False
            return True
        except Exception as exc:
            self._outbox_needs_reconcile = True
            self.last_outbox_error = f"{type(exc).__name__}: {exc}"
            return False

    def credit(self, amount, reason):
        amount = float(amount)
        if amount <= 0: raise ValueError("Credit > 0")
        with self.lock:
            self.wallet.balance += amount
            self.wallet.lifetime_received += amount
            self._commit_event("economy.credit", {"amount": amount, "reason": reason})

    def debit(self, amount, reason):
        amount = float(amount)
        if amount <= 0: raise ValueError("Debit > 0")
        with self.lock:
            if amount > self.wallet.balance: return False
            self.wallet.balance -= amount
            self.wallet.lifetime_spent += amount
            self._commit_event("economy.debit", {"amount": amount, "reason": reason})
            return True

    def allocate_food(self):
        today = datetime.now(timezone.utc).date().isoformat()
        with self.lock:
            if self.last_food == today: return False
            self.wallet.balance += DEFAULT_FOOD_BUDGET
            self.wallet.lifetime_received += DEFAULT_FOOD_BUDGET
            self.last_food = today
            self._commit_event("economy.food_allocation",
                               {"amount": DEFAULT_FOOD_BUDGET, "date": today})
            return True

    def reserve_quest(self, quest_id, reward, creator_node="", worker_node="",
                      creator_type="personal", worker_type="personal",
                      currency=None, expires_at=None, proof=None):
        quest_id = str(quest_id)
        reward = float(reward)

        if not quest_id or reward <= 0:
            return False

        with self.lock:
            if quest_id in self.escrow:
                return False

            if reward > self.wallet.balance:
                return False

            self.wallet.balance -= reward

            tx = {
                "quest_id": quest_id,
                "creator_node": creator_node,
                "worker_node": worker_node,
                "creator_type": creator_type,
                "worker_type": worker_type,
                "reward": reward,
                "currency": currency or CURRENCY,
                "status": "ESCROW",
                "escrow_state": "ESCROW",
                "created_at": now_iso(),
                "expires_at": expires_at,
                "proof": proof,
            }

            self.escrow[quest_id] = tx
            self._commit_event("economy.escrow_reserved", tx)

            return True

    def release_quest(self, quest_id, worker_node=""):
        quest_id = str(quest_id)

        with self.lock:
            tx = self.escrow.get(quest_id)
            if not tx:
                return False

            # A frozen escrow may represent an uncertain or disputed payment.
            # Releasing it here would credit the creator even if the worker has
            # already received payment. Resolve confirmed worker payments via
            # finalize_quest_payment(); do not unfreeze through this refund path.
            if tx.get("escrow_state") != "ESCROW":
                return False

            reward = float(tx.get("reward", 0))
            if reward <= 0:
                return False

            tx["worker_node"] = worker_node or tx.get("worker_node", "")
            tx["status"] = "RELEASED"
            tx["escrow_state"] = "RELEASED"
            tx["released_at"] = now_iso()

            self.wallet.balance += reward
            self.wallet.lifetime_received += reward

            self._commit_event(
                "economy.escrow_released",
                {
                    "quest_id": quest_id,
                    "reward": reward,
                    "worker_node": tx.get("worker_node", "")
                }
            )

            return reward

    def refund_quest(self, quest_id):
        quest_id = str(quest_id)

        with self.lock:
            tx = self.escrow.get(quest_id)
            if not tx:
                return False

            # A frozen escrow represents a dispute/uncertain settlement.
            # It cannot be unilaterally refunded through this API.
            if tx.get("escrow_state") != "ESCROW":
                return False

            reward = float(tx.get("reward", 0))
            if reward <= 0:
                return False

            tx["status"] = "REFUNDED"
            tx["escrow_state"] = "REFUNDED"
            tx["refunded_at"] = now_iso()

            self.wallet.balance += reward

            self._commit_event(
                "economy.escrow_refunded",
                {
                    "quest_id": quest_id,
                    "reward": reward,
                    "creator_node": tx.get("creator_node", "")
                }
            )

            return reward

    def freeze_quest(self, quest_id, reason=""):
        quest_id = str(quest_id)

        with self.lock:
            tx = self.escrow.get(quest_id)
            if not tx:
                return False

            if tx.get("escrow_state") != "ESCROW":
                return False

            tx["status"] = "FROZEN"
            tx["escrow_state"] = "FROZEN"
            tx["freeze_reason"] = reason
            tx["frozen_at"] = now_iso()

            self._commit_event(
                "economy.escrow_frozen",
                {
                    "quest_id": quest_id,
                    "reason": reason
                }
            )

            return True

    def settle_quest_reward(self, quest_id, reward, from_node="network"):
        self.credit(reward, f"Quest reward #{quest_id}")
        return self.wallet.balance

    def finalize_quest_payment(self, quest_id, worker_node=""):
        """Finalize an already-paid quest without refunding the creator."""
        quest_id = str(quest_id)

        with self.lock:
            tx = self.escrow.get(quest_id)
            if not tx:
                return False

            if tx.get("escrow_state") not in {"ESCROW", "FROZEN"}:
                return False

            reward = float(tx.get("reward", 0))
            if reward <= 0:
                return False

            tx["worker_node"] = worker_node or tx.get("worker_node", "")
            tx["status"] = "RELEASED"
            tx["escrow_state"] = "RELEASED"
            tx["released_at"] = now_iso()
            tx["payment_finalized"] = True

            self._commit_event(
                "economy.escrow_payment_finalized",
                {
                    "quest_id": quest_id,
                    "reward": reward,
                    "worker_node": tx.get("worker_node", ""),
                },
            )

            return reward

    def receive_quest_payment(
        self,
        quest_id,
        amount,
        creator_node="",
        worker_node="",
        currency=None,
    ):
        """Receive a quest payment exactly once, bound to persisted execution proof."""
        with self.lock:
            try:
                amount = float(amount)
            except (TypeError, ValueError):
                return False

            if amount <= 0:
                return False

            quest_id = str(quest_id)
            if not quest_id:
                return False

            # The index is populated from verified history once at startup
            # and maintained by the EventJournal listener.
            if self._journal_index_error is not None:
                return False
            try:
                journal_valid, _ = self.journal.verify()
            except Exception:
                return False
            if not journal_valid:
                return False
            execution_events = list(self._execution_proofs.get(quest_id, []))

            # Exactly one execution proof is required.
            # Zero means the Quest was never executed.
            # More than one means the execution history is ambiguous.
            if len(execution_events) != 1:
                return False

            execution = execution_events[0].get("payload", {})

            execution_creator = str(
                execution.get("from", "")
            )

            execution_reward_raw = execution.get("reward")

            try:
                execution_reward = float(execution_reward_raw)
            except (TypeError, ValueError):
                return False

            if execution_reward <= 0:
                return False

            # Bind payment to the persisted execution proof.
            if str(creator_node) != execution_creator:
                return False

            if amount != execution_reward:
                return False

            if currency is None:
                currency = CURRENCY

            if currency != CURRENCY:
                return False

            # worker_node is already authenticated by the P2P layer
            # before this Economy method is called. Keep it in the
            # persistent receipt, but do not introduce a new identity
            # dependency into Economy.
            worker_node = str(worker_node)

            if not worker_node:
                return False

            if quest_id in self.payments:
                return False

            # The persisted execution proof, not the incoming packet,
            # determines the amount credited to the Worker.
            receipt = {
                "quest_id": quest_id,
                "creator_node": execution_creator,
                "worker_node": worker_node,
                "amount": execution_reward,
                "currency": CURRENCY,
                "received_at": datetime.now(timezone.utc).isoformat(),
            }

            self.wallet.balance += execution_reward
            self.wallet.lifetime_received += execution_reward
            self.payments[quest_id] = receipt

            self._commit_event(
                "economy.payment_received",
                {
                    "quest_id": quest_id,
                    "creator_node": execution_creator,
                    "worker_node": worker_node,
                    "amount": execution_reward,
                    "currency": CURRENCY,
                },
            )

            return True

    def snapshot(self):
        with self.lock:
            return {"currency": CURRENCY, "balance": round(self.wallet.balance, 2),
                    "lifetime_received": round(self.wallet.lifetime_received, 2),
                    "lifetime_spent": round(self.wallet.lifetime_spent, 2)}


# ============================================================
# PERMISSIONS
# ============================================================

class PermissionGate:
    DEFAULTS = {
        "screen_read": False,
        "microphone": False,
        "camera": False,
        "sensor_read": False,
        "body_manage": False,
        "location_read": False,
        "device_speak": False,
        "device_notify": False,
        "device_vibrate": False,
        "network_send": False,
        "network_receive": False,
        "payment_execute": False,
        "file_write": False,
        "external_ai": False,
        "task_execution": False,
        "ambient_listen": False,
    }

    def __init__(self):
        self.lock = threading.RLock()
        self.values = dict(self.DEFAULTS)
        self._listeners = []

    def add_listener(self, listener):
        with self.lock:
            self._listeners.append(listener)

    def _notify(self, cap, value):
        for listener in tuple(self._listeners):
            try:
                listener(cap, value)
            except Exception:
                # External observers must never break Core permissions.
                pass

    def allow(self, cap):
        with self.lock:
            if cap not in self.values:
                raise KeyError(cap)
            self.values[cap] = True
        self._notify(cap, True)

    def deny(self, cap):
        with self.lock:
            if cap not in self.values:
                raise KeyError(cap)
            self.values[cap] = False
        self._notify(cap, False)

    def check(self, cap):
        with self.lock: return bool(self.values.get(cap, False))

    def authorize_body_operation(self, operation, body_id=None):
        """Authorize Body registry mutations through the Core capability gate."""
        return self.check("body_manage")

    def snapshot(self):
        with self.lock: return dict(self.values)


# ============================================================
# CONTEXT
# ============================================================

class ContextBus:
    """
    Runtime semantic context.

    ContextBus is NOT a second memory store.
    MemoryVault remains the source of truth.

    The bus holds a derived semantic snapshot of the current work:
        identity
        project
        goal
        open_loops
        principles
        preferences
        recent_work
        current_state
        next_step
        constraints

    This allows a fresh Symbiont process to reconstruct meaning from
    persistent memory without requiring an LLM.
    """

    GROUPS = (
        "identity",
        "project",
        "goal",
        "open_loops",
        "principles",
        "preferences",
        "recent_work",
        "current_state",
        "next_step",
        "constraints",
    )

    def __init__(self):
        self.lock = threading.RLock()
        self.data = {}

    def update(self, **kwargs):
        with self.lock:
            for key, value in kwargs.items():
                self.data[key] = value
        return self.snapshot()

    def set_group(self, name, value):
        name = str(name).strip().lower()
        if name not in self.GROUPS:
            raise ValueError(
                f"Unknown semantic group: {name}. "
                f"Allowed: {', '.join(self.GROUPS)}"
            )
        with self.lock:
            self.data[name] = value
        return value

    def get_group(self, name, default=None):
        with self.lock:
            return self.data.get(str(name).strip().lower(), default)

    def snapshot(self):
        with self.lock:
            return {
                key: value
                for key, value in self.data.items()
            }

    def get(self):
        return self.snapshot() if self.data else None

    def clear(self):
        with self.lock:
            self.data.clear()

    def has(self, name):
        with self.lock:
            return str(name).strip().lower() in self.data

    def missing(self):
        with self.lock:
            return [
                name for name in self.GROUPS
                if name not in self.data
            ]

    def summary(self):
        with self.lock:
            return {
                "groups": list(self.data.keys()),
                "complete": not self.missing(),
                "missing": self.missing(),
            }


class ProactiveWorker:
    """Opt-in periodic reflection loop; never performs outbound actions."""

    def __init__(self, mind, journal, interval_seconds=1800.0):
        self.mind = mind
        self.journal = journal
        self.interval_seconds = max(0.01, float(interval_seconds))
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread = None
        self._last_run = None
        self._last_error = None

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="SymbiontProactiveWorker",
                daemon=True,
            )
            self._thread.start()
            self.journal.append(
                "cognition.proactive_worker.started",
                {"interval_seconds": self.interval_seconds},
            )
            return True

    def _run(self):
        while not self._stop_event.wait(self.interval_seconds):
            if not self.mind.proactive:
                continue
            try:
                self.journal.append("cognition.proactive_cycle.started", {})
                result = self.mind.think_proactive()
                self._last_run = now_iso()
                self._last_error = None
                self.journal.append(
                    "cognition.proactive_cycle.completed",
                    {"produced_message": bool(result)},
                )
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                try:
                    self.journal.append(
                        "cognition.proactive_cycle.failed",
                        {"error_type": type(exc).__name__},
                    )
                except Exception:
                    pass

    def stop(self, timeout=5.0):
        with self._lock:
            thread = self._thread
            if thread is None:
                return True
            self._stop_event.set()
        if thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        stopped = not thread.is_alive()
        if stopped:
            with self._lock:
                if self._thread is thread:
                    self._thread = None
            try:
                self.journal.append("cognition.proactive_worker.stopped", {})
            except Exception:
                pass
        return stopped

    def status(self):
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
        return {
            "running": running,
            "interval_seconds": self.interval_seconds,
            "last_run": self._last_run,
            "last_error": self._last_error,
        }


# ============================================================
# SYMBIONT
# ============================================================

class Symbiont:
    def __init__(self, root=ROOT_DIR, show_recovery_phrase=True):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self._shutdown_lock = threading.RLock()
        self._shutdown_complete = False
        self._shutdown_event_written = False
        self._shutdown_closed_components = set()
        self._shutdown_listeners_removed = False
        self._journal_subscriptions = []
        self.journal = EventJournal(self.root / "events.log")

        # SSS stores evidence; SIS anchors it. Neither authorizes actions.
        self.immune_memory = None
        self.immune_memory_error = None
        self.sis_integrity = None
        self.sis_integrity_error = None

        if ImmuneMemory is not None:
            try:
                self.immune_memory = ImmuneMemory(
                    self.root / "immune_memory.sqlite3"
                )

                if SISIntegrity is not None:
                    try:
                        self.sis_integrity = SISIntegrity(
                            self.root / "sis_integrity"
                        )
                    except Exception as exc:
                        self.sis_integrity_error = (
                            f"{type(exc).__name__}: {exc}"
                        )

                listener = self.journal.add_listener(
                    self._record_immune_evidence,
                    replay_existing=True,
                )
                self._journal_subscriptions.append(listener)
            except Exception as exc:
                self.immune_memory_error = (
                    f"{type(exc).__name__}: {exc}"
                )
                if self.sis_integrity is not None:
                    try:
                        self.sis_integrity.close()
                    except Exception:
                        pass
                self.sis_integrity = None
                if self.immune_memory is not None:
                    try:
                        self.immune_memory.close()
                    except Exception:
                        pass
                self.immune_memory = None

        self.identity = Identity(self.root / "identity.json")

        # NodeIdentity is independent from Core Identity (which uses HMAC).
        # Initialize it before SCA-1 so Shadow never labels an HMAC value Ed25519.
        self.scp_identity = None
        if NodeIdentity is not None:
            try:
                self.scp_identity = NodeIdentity(
                    self.root / "node_identity.json",
                    recovery_secret=self.identity.secret_key(),
                    encrypt_at_rest=True,
                )
            except Exception as exc:
                self.journal.append(
                    "node_identity.initialization_failed",
                    {
                        "error_type": type(exc).__name__,
                        "mode": "identity_preserved_scp1_disabled",
                    },
                )

        self.continuity_shadow = None
        self.continuity_shadow_error = None
        if (
            ContinuityShadow is not None
            and ContinuityShadow.enabled_from_env()
        ):
            if self.scp_identity is None:
                self.continuity_shadow_error = (
                    "NodeIdentity unavailable; SCA-1 Shadow remains disabled"
                )
            else:
                witness = None
                try:
                    if os.getenv("SYMBIONT_SCA1_WITNESS", "0").strip().lower() in {
                        "1", "true", "yes", "on"
                    }:
                        if PersistentWitness is None:
                            raise RuntimeError("PersistentWitness unavailable")
                        witness = PersistentWitness(
                            self.root / "sca1_witness.sqlite3"
                        )
                    candidate_shadow = ContinuityShadow(
                        self.root,
                        self.scp_identity,
                        witness=witness,
                    )
                    listener = self.journal.add_listener(
                        candidate_shadow.on_core_event,
                        replay_existing=True,
                    )
                    self._journal_subscriptions.append(listener)
                    self.continuity_shadow = candidate_shadow
                except Exception as exc:
                    if witness is not None:
                        try:
                            witness.close()
                        except Exception:
                            pass
                    self.continuity_shadow_error = (
                        f"{type(exc).__name__}: {exc}"
                    )

        self.profile = AgentProfile(self.root / "agent.json")
        self.devices = DeviceRegistry(self.root / "devices.json", self.identity.id())
        self.state = CognitiveState(self.root / "cognitive_state.json")
        # One authoritative gate is created before Body/SCA-1 lifecycle wiring.
        self.permissions = PermissionGate()
        # Keep the authoritative Core capability transitions auditable even
        # when the optional SMSA compatibility facade is disabled.
        self.permissions.add_listener(self._record_security_capability_change)
        self.bodies = Bodies(self.root / "bodies.json")
        self.bodies.set_lifecycle_authorizer(
            self.permissions.authorize_body_operation
        )
        self.bodies.set_permission_checker(self.permissions.check)
        if self.continuity_shadow is not None and BodyIdentity is not None:
            def _sca1_register_body(body_id, body_type):
                manager = self.continuity_shadow.body_manager
                if body_id not in manager.bodies:
                    manager.register(BodyIdentity.create(
                        body_type=body_type,
                        bridge_version="core-bodies/1",
                        capabilities={"lifecycle_source": "core"},
                        body_id=body_id,
                    ))

            def _sca1_activate_body(body_id):
                manager = self.continuity_shadow.body_manager
                if body_id not in manager.bodies:
                    record = self.bodies.list().get(body_id, {})
                    _sca1_register_body(body_id, record.get("type", "device"))
                current = manager.state.active_body
                if current == body_id:
                    return
                if current and current in manager.bodies:
                    manager.handoff(current, body_id)
                else:
                    manager.attach(body_id, activate=True)

            def _sca1_detach_body(body_id):
                manager = self.continuity_shadow.body_manager
                manager.detach(str(body_id))

            def _sca1_revoke_body(body_id):
                manager = self.continuity_shadow.body_manager
                manager.revoke(str(body_id))

            self.bodies.set_continuity_bridge(
                register_callback=_sca1_register_body,
                activate_callback=_sca1_activate_body,
                detach_callback=_sca1_detach_body,
                revoke_callback=_sca1_revoke_body,
            )
            # Migrate the persisted Core registry into SCA-1 idempotently.
            # Core's persisted active Body is mirrored only when SCA-1 has no
            # active Body yet; conflicting recovered state is never overwritten.
            try:
                manager = self.continuity_shadow.body_manager
                core_bodies = self.bodies.list()
                for body_id, record in core_bodies.items():
                    _sca1_register_body(
                        body_id, record.get("type", "device")
                    )
                core_active = self.bodies.active()
                sca_active = manager.state.active_body
                if sca_active is None and core_active in manager.bodies:
                    _sca1_activate_body(core_active)
                elif sca_active != core_active:
                    raise RuntimeError(
                        "Core/SCA-1 active Body mismatch; automatic migration refused "
                        f"(Core={core_active!r}, SCA-1={sca_active!r})"
                    )
            except Exception as exc:
                self.continuity_shadow_error = (
                    f"Body registry migration failed: {type(exc).__name__}: {exc}"
                )
                # Do not leave a partially trusted bridge active. The Core
                # registry remains usable; explicit reconciliation is required.
                self.bodies.set_continuity_bridge()
            # After startup migration, direct SCA-1 BodyManager mutations are
            # subject to the same Core PermissionGate as Core Bodies calls.
            try:
                self.continuity_shadow.body_manager.set_authorizer(
                    self.permissions.authorize_body_operation
                )
            except Exception as exc:
                self.continuity_shadow_error = (
                    f"Body manager authorization setup failed: {type(exc).__name__}: {exc}"
                )
        self.memory = MemoryVault(self.root / "memory.sqlite3", self.journal)

        # Memory Integrity: read-only контроль целостности MemoryVault.
        # MemoryVault остаётся источником истины.
        self.memory_integrity = None
        if MemoryIntegrity is not None:
            self.memory_integrity = MemoryIntegrity(
                self.memory,
                self.root / "memory.integrity.json",
            )
        self.memory_integrity_status = self._memory_integrity_status()

        # Memory V2: shadow-контур ассоциаций/рефлексии.
        # MemoryVault остаётся источником истины.
        self.memory_v2 = None
        self.memory_v2_error = None
        if MemoryV2Runtime is not None:
            self.memory_v2 = MemoryV2Runtime(
                self.memory,
                enabled=None,
                shadow=True,
            )
            # Build the associative shadow index from the authoritative vault
            # when the owner explicitly enables Memory V2. This is read-only:
            # MemoryVault remains the source of truth and Core startup must
            # remain available if an optional shadow component fails.
            if self.memory_v2.enabled:
                try:
                    refresh_result = self.memory_v2.refresh()
                    graph_nodes = self.memory_v2.build_experience_graph()
                    self.journal.append(
                        "memory.v2.shadow_index_ready",
                        {
                            "indexed": refresh_result.get("indexed", 0),
                            "links": refresh_result.get("links", 0),
                            "graph_nodes": graph_nodes,
                            "mode": "read_only_shadow",
                        },
                    )
                except Exception as exc:
                    self.memory_v2_error = (
                        f"{type(exc).__name__}: {exc}"
                    )
                    self.journal.append(
                        "memory.v2.shadow_index_failed",
                        {
                            "error_type": type(exc).__name__,
                            "mode": "core_continues_without_shadow_index",
                        },
                    )

        self.context = ContextBus()
        self.mind = CognitiveEngine(
            self.memory,
            self.context,
            self.journal,
            memory_v2=self.memory_v2,
        )
        self.mind.profile = self.profile
        self.mind.state = self.state
        self.proactive_worker = ProactiveWorker(self.mind, self.journal)
        self.background_lifecycle = (
            BackgroundLifecycle() if BackgroundLifecycle is not None else None
        )
        if self.background_lifecycle is not None:
            self.background_lifecycle.register(
                "proactive_worker", self.proactive_worker.stop
            )
        self.mind._proactive_controller = (
            lambda enabled: self.proactive_worker.start()
            if enabled else self.proactive_worker.stop()
        )

        # Restore derived semantic context from persistent Core sources.
        # ContextBus remains a runtime view; MemoryVault remains authoritative.
        self.mind._build_semantic_context()

        self.night_worker = NightWorker(self.memory, self.mind, self.journal, self.memory_v2)
        self.listener = AmbientListener(self.mind, self.memory, self.journal)
        if self.background_lifecycle is not None:
            self.background_lifecycle.register("ambient_listener", self.listener.stop)
        self.economy = Economy(self.root / "state.json", self.journal)
        # Economy subscribes internally; retain its bound callback so shutdown
        # can detach it together with the other Core observers.
        self._journal_subscriptions.append(self.economy._index_journal_event)

        # SMSA compatibility mode:
        # Core PermissionGate remains the source of truth.
        # SMSA receives only a runtime mirror of mapped capabilities.
        # SMSA persistent OwnerPolicy is NOT modified by this bridge.
        self.smsa = None
        self.smsa_requested = (
            os.getenv("SYMBIONT_SMSA", "0").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        self.smsa_bridge_error = None
        self.smsa_permission_map = dict(SMSA_PERMISSION_MAP)

        if (
            SMSA is not None
            and self.smsa_requested
        ):
            try:
                self.smsa = SMSA(
                    policy_path=self.root / "security_policy.json"
                )
                self.permissions.add_listener(
                    self._sync_permission_to_smsa
                )
                self._sync_all_permissions_to_smsa()
                self.journal.append(
                    "security.smsa_bridge.enabled",
                    {"mode": "compatibility"}
                )
            except Exception as exc:
                self.smsa = None
                self.smsa_bridge_error = type(exc).__name__
                self.journal.append(
                    "security.smsa_bridge.failed",
                    {"error_type": type(exc).__name__}
                )

        # SecureSettlement integration:
        # SMSA remains the authorization layer.
        # Economy remains the escrow/state owner.
        self.settlement = None
        if self.smsa is not None and get_secure_settlement is not None:
            self.settlement = get_secure_settlement(
                self.economy,
                self.smsa.security,
            )

        self.peers = PeerDirectory()
        # QuestBoard receives a narrow context instead of the whole Core.
        # Lambdas keep late binding: p2p is created after this point and
        # settlement/mind/memory may be replaced at runtime.
        quest_context = QuestBoardContext(
            node_id=lambda: self.identity.id(),
            check_permission=lambda name: self.permissions.check(name),
            battery=lambda: self.bodies.battery(),
            think=lambda text: self.mind.think(text),
            remember=lambda *args, **kwargs: self.memory.remember(*args, **kwargs),
            append_event=lambda event_type, payload: self.journal.append(event_type, payload),
            read_events=lambda: self.journal.all_events(),
            journal_path=lambda: getattr(self.journal, "path", None),
            get_settlement=lambda: self.settlement,
            get_balance=lambda: self.economy.snapshot()["balance"],
            send_to_peer=lambda peer_id, packet: self.p2p.send_to(peer_id, packet),
            finalize_payment=lambda *args, **kwargs: self.economy.finalize_quest_payment(*args, **kwargs),
        )
        self.quests = QuestBoard(quest_context)
        # TSK is optional and non-destructive:
        # Load only an existing, integrity-checked TSK state.
        # Never derive a separate TSK identity implicitly from Core's phrase.
        self.tsk = None
        self.tsk_initialization_error = None
        if TrustedSecurityKernel is not None:
            try:
                tsk_state_path = self.root / "tsk_state.json"
                if tsk_state_path.exists():
                    self.tsk = TrustedSecurityKernel(root=self.root)

                if self.tsk is not None:
                    self.tsk.record_identity_observation(
                        identity_type="CoreIdentity",
                        identity_id=self.identity.id(),
                        public_key_fingerprint=hashlib.sha256(
                            str(self.identity.public_key()).encode("utf-8")
                        ).hexdigest(),
                        source="identity.json",
                        reason=(
                            "legacy_core_identity_requires_explicit_"
                            "cryptographic_binding"
                        ),
                    )
                    if self.scp_identity is not None:
                        self.tsk.adopt_node_identity(
                            self.root / "node_identity.json"
                        )
            except Exception as exc:
                self.tsk = None
                self.tsk_initialization_error = type(exc).__name__
                self.journal.append(
                    "tsk.initialization_failed",
                    {
                        "error_type": type(exc).__name__,
                        "mode": "non_destructive",
                    },
                )

        # P2PNetwork receives a narrow context instead of the whole Core.
        # Lambdas keep late binding (tsk, quests, permissions may change).
        p2p_context = P2PNetworkContext(
            get_peers=lambda: self.peers,
            get_tsk=lambda: getattr(self, "tsk", None),
            node_id=lambda: self.identity.id(),
            node_public_key=lambda: self.identity.public_key(),
            profile_name=lambda: self.profile.name(),
            profile_role=lambda: self.profile.role(),
            battery=lambda: self.bodies.battery(),
            remember=lambda *args, **kwargs: self.memory.remember(*args, **kwargs),
            append_event=lambda event_type, payload: self.journal.append(event_type, payload),
            check_permission=lambda name: self.permissions.check(name),
            handle_quest=lambda request: self.quests.handle_incoming(request),
            receive_payment=lambda *args, **kwargs: self.economy.receive_quest_payment(*args, **kwargs),
        )
        self.p2p = P2PNetwork(
            p2p_context,
            scp_identity=self.scp_identity,
        )
        if SecurityBootstrap is not None:
            # Keep the bootstrap boundary narrow: capture only the concrete
            # security subsystems it reads, never the full Symbiont Core.
            from core.security_bootstrap import SecurityBootstrapContext

            bootstrap_identity = self.scp_identity
            bootstrap_permissions = self.permissions
            bootstrap_integrity = self.memory_integrity
            bootstrap_smsa = self.smsa
            bootstrap_smsa_state = {
                "requested": self.smsa_requested,
                "smsa": self.smsa,
                "bridge_error": self.smsa_bridge_error,
                "permission_map": dict(self.smsa_permission_map),
            }
            self._security_bootstrap_smsa_state = bootstrap_smsa_state
            bootstrap_p2p = self.p2p
            bootstrap_journal = self.journal
            bootstrap_context = SecurityBootstrapContext(
                get_scp_identity=lambda: bootstrap_identity,
                get_permission_snapshot=(
                    lambda: (
                        bootstrap_permissions.snapshot()
                        if bootstrap_permissions is not None else None
                    )
                ),
                check_permission=(
                    lambda capability: bool(
                        bootstrap_permissions is not None
                        and bootstrap_permissions.check(capability)
                    )
                ),
                get_memory_integrity=lambda: bootstrap_integrity,
                get_smsa_state=lambda: (
                    bootstrap_smsa_state["requested"],
                    bootstrap_smsa_state["smsa"],
                    bootstrap_smsa_state["bridge_error"],
                    dict(bootstrap_smsa_state["permission_map"]),
                ),
                has_p2p_security_guard=lambda: callable(
                    getattr(bootstrap_p2p, "security_startup_guard", None)
                ),
                has_security_journal=lambda: callable(
                    getattr(bootstrap_journal, "append", None)
                ),
            )
            self.security_bootstrap = SecurityBootstrap(bootstrap_context)
        else:
            self.security_bootstrap = None
        if self.security_bootstrap is not None:
            self.p2p.security_startup_guard = (
                self.security_bootstrap.authorize_p2p_start
            )
        if self.background_lifecycle is not None:
            self.background_lifecycle.register("p2p_network", self.p2p.stop)
        self._tool_llm_adapter = LLMToolAdapter()
        memory = self.memory
        economy = self.economy
        peers = self.peers
        journal = self.journal

        def verify_tool_journal():
            ok, count = journal.verify()
            return {"valid": ok, "events": count}

        tool_context = ToolContext(
            memory_search=lambda query: [
                {"id": item.memory_id, "text": item.text[:120]}
                for item in memory.search(query, limit=10)
            ],
            get_balance=economy.snapshot,
            list_peers=lambda: [
                {"id": peer.peer_id, "name": peer.name, "ip": peer.address}
                for peer in peers.alive()
            ],
            verify_journal=verify_tool_journal,
            ask_llm=self._tool_llm_adapter,
        )
        self.tools = ToolRegistry(tool_context)
        self.mind.connect_tools(self.tools)
        sync_memory = self.memory
        sync_identity = self.identity
        sync_devices = self.devices
        sync_journal = self.journal
        sync_context = SyncContext(
            get_symbiont_id=sync_identity.id,
            get_device_id=sync_devices.this_device,
            is_primary=sync_devices.is_primary,
            export_memories=lambda: [
                memory.export() for memory in sync_memory.all_memories(limit=None)
            ],
            import_memory=sync_memory.import_record,
            append_event=sync_journal.append,
        )
        self.sync_engine = MemorySyncEngine(sync_context)
        self.llm_provider = None
        self._load_llm_config()
        self.started_at = now_iso()
        self.journal.append("symbiont.initialized",
                            {"version": CORE_VERSION, "id": self.identity.id()})
        if show_recovery_phrase and self.identity.recovery_phrase:
            print("\n" + "!" * 60)
            print("  ЗАПИШИ RECOVERY PHRASE (больше не покажется):")
            print(f"  {self.identity.recovery_phrase}")



    def _sync_permission_to_smsa(self, core_cap, value):
        if self.smsa is None:
            return

        smsa_cap = SMSA_PERMISSION_MAP.get(core_cap)
        if not smsa_cap:
            return

        try:
            # Runtime gate only.
            # Do NOT call SMSA.allow()/deny(), because those persist
            # OwnerPolicy. Core remains the source of truth here.
            if value:
                self.smsa.policy.gate.grant(smsa_cap)
            else:
                self.smsa.policy.gate.revoke(smsa_cap)
        except Exception as exc:
            self.smsa_bridge_error = type(exc).__name__
            bootstrap_smsa_state = getattr(
                self, "_security_bootstrap_smsa_state", None
            )
            if bootstrap_smsa_state is not None:
                bootstrap_smsa_state["bridge_error"] = self.smsa_bridge_error
            self.journal.append(
                "security.smsa_bridge.error",
                {
                    "core_capability": core_cap,
                    "smsa_capability": smsa_cap,
                    "error_type": type(exc).__name__,
                },
            )

    def _record_security_capability_change(self, capability, enabled):
        """Record every authoritative Core permission transition."""
        try:
            self.journal.append(
                "security.capability.changed",
                {"capability": str(capability), "enabled": bool(enabled)},
            )
        except Exception:
            # A journal failure is surfaced by SecurityBootstrap as critical;
            # never grant or revoke a capability based on observer success.
            pass

    def _sync_all_permissions_to_smsa(self):
        for core_cap, value in self.permissions.snapshot().items():
            self._sync_permission_to_smsa(core_cap, value)


    def _save_llm_config(self, provider, url="", model=""):
        atomic_write(self.root / "llm.json",
                     json.dumps({"provider": provider, "url": url, "model": model},
                                ensure_ascii=False, indent=2))

    def _load_llm_config(self):
        cfg = self.root / "llm.json"
        if not cfg.exists():
            return
        try:
            d = json.loads(cfg.read_text(encoding="utf-8"))
            provider = d.get("provider", "")
            url = d.get("url", DEFAULT_LLM_URL)
            model = d.get("model", DEFAULT_LLM_MODEL)
            if provider == "openai":
                self.llm_provider = OpenAIProvider(url=url, model=model)
                self._tool_llm_adapter.set_provider(self.llm_provider)
                self.mind.connect_llm(self.llm_provider)
            elif provider == "ollama":
                self.llm_provider = OllamaProvider(url=url, model=model)
                self._tool_llm_adapter.set_provider(self.llm_provider)
                self.mind.connect_llm(self.llm_provider)
        except Exception:
            pass

    def llm_enable(self, url=DEFAULT_LLM_URL, model=DEFAULT_LLM_MODEL):
        if OpenAIProvider is not None:
            p = OpenAIProvider(url=url, model=model)
            if p.is_available():
                self.llm_provider = p
                self._tool_llm_adapter.set_provider(p)
                self.mind.connect_llm(p)
                self._save_llm_config("openai", url, model)
                return True, f"LLM: {url} / {model}"
        p = OllamaProvider(url=url, model=model)
        if not p.is_available():
            return False, f"LLM недоступен по {url}"
        self.llm_provider = p
        self._tool_llm_adapter.set_provider(p)
        self.mind.connect_llm(p)
        self._save_llm_config("ollama", url, model)
        return True, f"Ollama: {url} / {model}"


    def llm_disable(self):
        self.llm_provider = None
        self._tool_llm_adapter.set_provider(None)
        self.mind.connect_llm(None)
        self._save_llm_config("none")

    def llm_status(self):
        if self.llm_provider is None:
            return {"enabled": False}
        return {
            "enabled": True,
            "name": self.llm_provider.name,
            "available": self.llm_provider.is_available(),
            "url": getattr(self.llm_provider, "url", "?"),
            "model": getattr(self.llm_provider, "model", "?"),
        }

    def speak(self, text): return self.mind.think(text)

    def remember(self, text, kind="general", importance=5, tags=None):
        return self.memory.remember(text=text, kind=kind, importance=importance,
                                    tags=tags, source="human")

    def _record_immune_evidence(self, event):
        """Persist security, economy and quest events as factual evidence."""
        event_type = str(event.get("type", ""))
        if not event_type.startswith(("security.", "economy.", "quest.", "tsk.")):
            return
        if self.immune_memory is None:
            return

        payload = event.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        try:
            event_id = str(event["event_id"])
            incident_id = (
                payload.get("incident_id")
                or payload.get("quest_id")
                or event_id
            )
            domain = event_type.split(".", 1)[0]
            evidence_id = self.immune_memory.record_evidence(
                source_event_id=event_id,
                source_event_type=event_type,
                source_event_hash=str(event["hash"]),
                evidence_kind="fact",
                summary=f"Observed Core {domain} event: {event_type}",
                incident_id=str(incident_id),
                details={
                    "event_type": event_type,
                    "payload": payload,
                },
            )
            self.immune_memory_error = None

            if self.sis_integrity is not None:
                try:
                    evidence = next(
                        (
                            item
                            for item in self.immune_memory.list_evidence(
                                incident_id=str(incident_id)
                            )
                            if item["evidence_id"] == evidence_id
                        ),
                        None,
                    )
                    if evidence is None:
                        raise RuntimeError(
                            "Recorded Immune Memory evidence could not be retrieved"
                        )
                    self.sis_integrity.anchor_evidence(evidence)
                    self.sis_integrity_error = None
                except Exception as exc:
                    self.sis_integrity_error = (
                        f"{type(exc).__name__}: {exc}"
                    )
        except Exception as exc:
            # EventJournal isolates observer failures; expose them on Core.
            self.immune_memory_error = f"{type(exc).__name__}: {exc}"

    def _memory_integrity_status(self):
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            return {"status": "UNAVAILABLE", "valid": None}
        try:
            return integrity.baseline_status()
        except Exception as exc:
            return {
                "status": "ERROR",
                "valid": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
            }

    def create_memory_integrity_baseline(self):
        """Owner-triggered, write-once enrollment of current MemoryVault state."""
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        result = integrity.create_baseline()
        self.memory_integrity_status = integrity.baseline_status()
        self.journal.append("security.memory_integrity.baseline_created", {
            "memory_count": result.get("memory_count", 0),
            "version": result.get("version"),
            "actor": "owner_shell",
        })
        return self.memory_integrity_status

    def run_immunity_scan(
        self,
        *,
        candidate_patch=None,
        allowed_files=None,
        test_paths=None,
        support_files=None,
        timeout_seconds=120,
        allow_local_candidate_execution=False,
    ):
        """Run discovery/reproduction and optionally evaluate a patch in copies.

        Candidate patches are never applied to the live project tree.
        """
        from datetime import datetime, timezone
        import hashlib
        import json

        report = {
            "ok": False,
            "mode": "read_only_discovery_and_isolated_reproduction",
            "patches_applied": False,
            "memory_recorded": False,
            "sis_anchored": False,
            "candidate_evaluated": False,
            "candidate_accepted": None,
            "candidate_memory_recorded": False,
            "candidate_sis_anchored": False,
            "candidate_result": None,
            "scan_evidence_recorded": False,
            "scan_evidence_anchored": False,
            "scan_evidence": None,
            "errors": [],
        }
        candidate_requested = candidate_patch is not None

        if candidate_requested and (not allowed_files or not test_paths):
            report["errors"].append(
                "Candidate evaluation requires allowed_files and test_paths"
            )
            return report

        if ImmuneCycle is None:
            report["errors"].append("ImmuneCycle import unavailable")
            return report

        project_root = Path(__file__).resolve().parent
        cycle = ImmuneCycle(project_root, self.root / "immune_reports")
        try:
            report["integrity_diagnostics"] = cycle.diagnose_integrity_components(
                memory_integrity=getattr(self, "memory_integrity", None),
                immune_memory=getattr(self, "immune_memory", None),
                sis_integrity=getattr(self, "sis_integrity", None),
            )
            discovery = cycle.discover_economy_write_order()
            report["discovery"] = discovery
            try:
                project_scan = cycle.discover_project_risks()
                report["project_scan"] = project_scan
                report["scan_complete"] = project_scan.get("scan_complete") is True
                report["scan_finding_count"] = int(project_scan.get("finding_count", 0))
                if not report["scan_complete"]:
                    report["errors"].append("Project risk scan incomplete")
                try:
                    if self.immune_memory is None or self.sis_integrity is None:
                        raise RuntimeError("ImmuneMemory and SISIntegrity are required for scan evidence")
                    scan_evidence = cycle.record_scan_report(
                        self.immune_memory, self.sis_integrity, project_scan
                    )
                    report["scan_evidence"] = scan_evidence
                    report["scan_evidence_recorded"] = (
                        scan_evidence.get("candidate_evidence_recorded", 0)
                        == scan_evidence.get("candidate_count", 0)
                    )
                    report["scan_evidence_anchored"] = (
                        scan_evidence.get("summary_anchored") is True
                        and scan_evidence.get("all_candidates_anchored") is True
                    )
                    if not report["scan_evidence_recorded"] or not report["scan_evidence_anchored"]:
                        report["errors"].append("Project scan evidence was not fully recorded and anchored")
                except Exception as evidence_exc:
                    report["errors"].append(
                        f"Project scan evidence failed: {type(evidence_exc).__name__}: {evidence_exc}"
                    )
            except Exception as scan_exc:
                report["project_scan"] = {"scan_complete": False, "error": str(scan_exc)}
                report["scan_complete"] = False
                report["errors"].append(
                    f"Project risk scan failed: {type(scan_exc).__name__}: {scan_exc}"
                )
            report["reproduction"] = None
            report["evidence_id"] = None

            finding = next(
                (
                    item for item in discovery.get("findings", [])
                    if item.get("method") == "credit"
                    and item.get("rule_id") == "ECONOMY-SAVE-BEFORE-JOURNAL"
                ),
                None,
            )
            if finding is not None:
                finding = dict(finding)
                finding["source_sha256"] = discovery.get("source_sha256", "")

            if finding is None:
                # The vulnerable ordering has been replaced by a durable outbox.
                # Verify the mitigation under an injected failure instead.
                finding = {
                    "rule_id": "ECONOMY-OUTBOX-RECOVERY",
                    "method": "credit",
                    "status": "mitigation_candidate",
                    "reason": "Economy persists a journal outbox before delivery.",
                    "source_sha256": discovery.get("source_sha256", ""),
                }

            if finding is not None:
                reproduction = cycle.reproduce_credit_journal_failure()
                report["reproduction"] = reproduction

                if reproduction.get("confirmed") is True:
                    if self.immune_memory is None:
                        report["errors"].append("ImmuneMemory unavailable")
                    else:
                        evidence_id = cycle.record_reproduction(
                            self.immune_memory, finding, reproduction
                        )
                        report["evidence_id"] = evidence_id
                        report["memory_recorded"] = True

                        reproduction_json = json.dumps(
                            reproduction, sort_keys=True,
                            ensure_ascii=False, default=str,
                        )
                        incident_digest = hashlib.sha256(
                            (
                                str(finding["source_sha256"]) + "|"
                                + str(finding["rule_id"]) + "|"
                                + str(finding["method"]) + "|"
                                + reproduction_json
                            ).encode("utf-8")
                        ).hexdigest()

                        if self.sis_integrity is not None:
                            try:
                                evidence = next(
                                    (
                                        item for item in
                                        self.immune_memory.list_evidence(
                                            incident_id=incident_digest
                                        )
                                        if item.get("evidence_id") == evidence_id
                                    ),
                                    None,
                                )
                                if evidence is None:
                                    raise RuntimeError(
                                        "Recorded evidence could not be retrieved"
                                    )
                                self.sis_integrity.anchor_evidence(evidence)
                                self.sis_integrity_error = None
                                report["sis_anchored"] = True
                            except Exception as exc:
                                self.sis_integrity_error = (
                                    f"{type(exc).__name__}: {exc}"
                                )
                                report["errors"].append(
                                    "SIS anchor failed: "
                                    + self.sis_integrity_error
                                )
                        else:
                            report["errors"].append("SISIntegrity unavailable")

                    report["result"] = "reproduction_confirmed"

                    # Candidate evaluation is gated by successful reproduction.
                    if candidate_requested:
                        try:
                            evaluation = cycle.evaluate_candidate_patch(
                                patch_text=candidate_patch,
                                allowed_files=list(allowed_files),
                                test_paths=list(test_paths),
                                support_files=list(support_files or []),
                                timeout_seconds=timeout_seconds,
                                allow_local_execution=allow_local_candidate_execution,
                            )
                            report["candidate_evaluated"] = True
                            report["candidate_accepted"] = bool(evaluation.get("accepted"))
                            report["candidate_result"] = evaluation
                            candidate_evidence = cycle.record_candidate_evaluation(
                                self.immune_memory, finding, evaluation
                            ) if self.immune_memory is not None else None
                            if candidate_evidence is None:
                                raise RuntimeError("ImmuneMemory unavailable for candidate evidence")
                            report["candidate_memory_recorded"] = True
                            report["candidate_evidence_id"] = candidate_evidence["evidence_id"]
                            report["candidate_incident_id"] = candidate_evidence["incident_id"]

                            if self.sis_integrity is None:
                                raise RuntimeError("SISIntegrity unavailable for candidate anchor")
                            candidate_item = next(
                                (item for item in self.immune_memory.list_evidence(
                                    incident_id=candidate_evidence["incident_id"]
                                ) if item.get("evidence_id") == candidate_evidence["evidence_id"]),
                                None,
                            )
                            if candidate_item is None:
                                raise RuntimeError("Candidate evidence could not be retrieved")
                            self.sis_integrity.anchor_evidence(candidate_item)
                            self.sis_integrity_error = None
                            report["candidate_sis_anchored"] = True
                        except Exception as exc:
                            report["errors"].append(
                                f"Candidate evaluation failed: {type(exc).__name__}: {exc}"
                            )
                else:
                    report["result"] = "reproduction_not_confirmed"

            report["ok"] = (
                report.get("result") == "reproduction_confirmed"
                and report["memory_recorded"]
                and report["sis_anchored"]
                and report.get("scan_complete") is True
                and report.get("scan_evidence_recorded") is True
                and report.get("scan_evidence_anchored") is True
                and (not candidate_requested or (
                    report["candidate_evaluated"]
                    and report["candidate_memory_recorded"]
                    and report["candidate_sis_anchored"]
                ))
                and not report["errors"]
            )
        except Exception as exc:
            report["errors"].append(f"{type(exc).__name__}: {exc}")

        try:
            report_path = cycle.save_report(report)
            report["report_path"] = str(report_path)
        except Exception as exc:
            report["errors"].append(
                f"Report save failed: {type(exc).__name__}: {exc}"
            )
            report["ok"] = False

        if report["errors"]:
            report["ok"] = False
        return report

    def reconcile_body_registry(self, authority, *, confirm=False):
        """Explicitly reconcile Core and SCA-1 Body state after operator approval.

        authority is either "core" or "sca1". No implicit winner is selected.
        """
        if confirm is not True:
            raise ValueError("explicit confirmation required")
        if not self.permissions.authorize_body_operation("reconcile", authority):
            raise PermissionError("body registry reconciliation is not permitted")
        if authority not in {"core", "sca1"}:
            raise ValueError("authority must be 'core' or 'sca1'")
        if self.continuity_shadow is None or BodyIdentity is None:
            raise RuntimeError("SCA-1 Continuity is unavailable")

        manager = self.continuity_shadow.body_manager
        core_active = self.bodies.active()
        sca_active = manager.state.active_body
        chosen = core_active if authority == "core" else sca_active
        if chosen is not None and chosen not in self.bodies.list():
            raise RuntimeError(f"chosen Body {chosen!r} is absent from Core registry")
        if chosen is not None and chosen not in manager.bodies:
            raise RuntimeError(f"chosen Body {chosen!r} is absent from SCA-1 registry")

        # Keep the bridge closed until both durable stores agree. If either
        # write fails, the caller must resolve the remaining mismatch explicitly.
        self.bodies.set_continuity_bridge()

        # First commit the explicit decision to the signed SCA-1 Ledger.
        manager.reconcile_active_body(chosen, confirmed=True)

        # Then update Core's derived registry without invoking the ordinary
        # bridge callback (which would otherwise create a second handoff).
        with self.bodies.lock:
            for body_id, record in self.bodies.data["bodies"].items():
                record["status"] = "ACTIVE" if body_id == chosen else "MONITORED"
            self.bodies.data["active"] = chosen
            self.bodies.save()

        def _register(body_id, body_type):
            current = self.continuity_shadow.body_manager
            if body_id not in current.bodies:
                current.register(BodyIdentity.create(
                    body_type=body_type,
                    bridge_version="core-bodies/1",
                    capabilities={"lifecycle_source": "core"},
                    body_id=body_id,
                ))

        def _activate(body_id):
            current = self.continuity_shadow.body_manager
            if body_id not in current.bodies:
                record = self.bodies.list().get(body_id, {})
                _register(body_id, record.get("type", "device"))
            active_id = current.state.active_body
            if active_id == body_id:
                return
            if active_id and active_id in current.bodies:
                current.handoff(active_id, body_id)
            else:
                current.attach(body_id, activate=True)

        def _detach(body_id):
            self.continuity_shadow.body_manager.detach(str(body_id))

        def _revoke(body_id):
            self.continuity_shadow.body_manager.revoke(str(body_id))

        self.bodies.set_continuity_bridge(
            register_callback=_register,
            activate_callback=_activate,
            detach_callback=_detach,
            revoke_callback=_revoke,
        )
        self.continuity_shadow_error = None
        self.journal.append("continuity.body_registry_reconciled", {
            "authority": authority,
            "active_body": chosen,
            "core_previous_active": core_active,
            "sca1_previous_active": sca_active,
        })
        return {
            "ok": True,
            "authority": authority,
            "active_body": chosen,
            "ledger_valid": bool(self.continuity_shadow.ledger.verify()),
        }

    def status(self):
        self.memory_integrity_status = self._memory_integrity_status()
        valid, events = self.journal.verify()
        journal_status = {
            "valid": valid,
            "events": events,
            "observer_error_count": self.journal._listener_error_count,
            "last_observer_error": self.journal._last_listener_error,
        }

        immune_memory_status = {
            "enabled": self.immune_memory is not None,
            "verified": None,
            "evidence_count": None,
            "error": self.immune_memory_error,
        }
        if self.immune_memory is not None:
            try:
                immune_valid, immune_count = self.immune_memory.verify()
                immune_memory_status["verified"] = bool(immune_valid)
                immune_memory_status["evidence_count"] = immune_count
            except Exception as exc:
                immune_memory_status["error"] = (
                    immune_memory_status["error"]
                    or f"verify failed: {type(exc).__name__}"
                )

        if self.sis_integrity is not None:
            try:
                sis_integrity_status = dict(self.sis_integrity.status())
                sis_integrity_status["enabled"] = True
                sis_integrity_status["error"] = self.sis_integrity_error
            except Exception as exc:
                sis_integrity_status = {
                    "enabled": True,
                    "valid": False,
                    "anchored_records": None,
                    "error": (
                        self.sis_integrity_error
                        or f"status failed: {type(exc).__name__}"
                    ),
                }
        else:
            sis_integrity_status = {
                "enabled": False,
                "valid": None,
                "anchored_records": None,
                "error": self.sis_integrity_error,
            }

        immune_count = immune_memory_status["evidence_count"]
        anchored_count = sis_integrity_status.get("anchored_records")
        count_mismatch = (
            immune_count != anchored_count
            if (
                immune_memory_status["enabled"]
                and sis_integrity_status["enabled"]
                and isinstance(immune_count, int)
                and isinstance(anchored_count, int)
            )
            else None
        )

        component_errors = bool(
            immune_memory_status["error"] or sis_integrity_status["error"]
        )
        integrity_failure = (
            not valid
            or immune_memory_status["verified"] is False
            or sis_integrity_status.get("valid") is False
            or count_mismatch is True
        )

        if integrity_failure:
            sss_state = "degraded"
        elif not immune_memory_status["enabled"] and not sis_integrity_status["enabled"]:
            sss_state = "unavailable" if component_errors else "disabled"
        elif (
            component_errors
            or not immune_memory_status["enabled"]
            or not sis_integrity_status["enabled"]
            or immune_memory_status["verified"] is not True
            or sis_integrity_status.get("valid") is not True
        ):
            sss_state = "degraded"
        else:
            sss_state = "healthy"

        sss_status = {
            "state": sss_state,
            "journal": journal_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "evidence_count_mismatch": count_mismatch,
        }

        return {
            "core": CORE_VERSION,
            "symbiont_id": self.identity.id(),
            "public_key": self.identity.public_key()[:16] + "...",
            "agent": {"name": self.profile.name(), "aliases": self.profile.aliases(),
                      "style": self.profile.style(), "role": self.profile.role(),
                      "traits": self.profile.traits()},
            "device": self.devices.status(),
            "bodies": {"active": self.bodies.active(),
                       "battery": self.bodies.battery(),
                       "all": list(self.bodies.list().keys())},
            "cognitive_state": dict(self.state.data),
            "motivations": self.mind.motivations,
            "proactive": self.mind.proactive,
            "proactive_worker": self.proactive_worker.status(),
            "memory_count": self.memory.count(),
            "memory_integrity": dict(self.memory_integrity_status),
            "memory_v2": (
                {
                    **self.memory_v2.status(),
                    "initialization_error": self.memory_v2_error,
                }
                if self.memory_v2 is not None
                else {"enabled": False, "available": False}
            ),
            "archived_count": self.memory.archived_count(),
            "peers": len(self.peers.alive()),
            "permissions": self.permissions.snapshot(),
            "security": (
                self.security_bootstrap.evaluate()
                if getattr(self, "security_bootstrap", None) is not None
                else {"status": "UNAVAILABLE", "ready": False}
            ),
            "smsa": {
                "enabled": self.smsa is not None,
                "mapped_capabilities": {
                    core_cap: self.smsa.check(smsa_cap)
                    for core_cap, smsa_cap in SMSA_PERMISSION_MAP.items()
                } if self.smsa is not None else {},
            },
            "economy": self.economy.snapshot(),
            "journal": journal_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "sss": sss_status,
            "continuity": (
                self.continuity_shadow.status()
                if self.continuity_shadow
                else {
                    "enabled": False,
                    "error": self.continuity_shadow_error,
                    "observer_error_count": self.journal._listener_error_count,
                    "last_observer_error": self.journal._last_listener_error,
                }
            ),
            "llm": self.llm_status(),
            "listening": self.listener.is_active(),
            "started_at": self.started_at,
        }

    def _stop_background_components(self):
        lifecycle = getattr(self, "background_lifecycle", None)
        if lifecycle is not None:
            return lifecycle.stop_all()

        # Compatibility for lightweight test doubles and older embeddings.
        results = []
        for component in (
            getattr(self, "proactive_worker", None),
            getattr(self, "listener", None),
            getattr(self, "p2p", None),
        ):
            if component is None:
                continue
            try:
                results.append(component.stop())
            except Exception:
                results.append(False)
        return all(result is not False for result in results)

    def close(self):
        with self._shutdown_lock:
            if self._shutdown_complete:
                return True

            # Stop all registered background workers before touching resources.
            background_stopped = self._stop_background_components()

            # The physical Body is a process-level adapter today. Stop its
            # listeners before closing journals or other persistent resources.
            # Keep this optional for headless/test environments.
            try:
                body_close = getattr(BODY, "close", None)
                body_stopped = body_close() if callable(body_close) else True
            except Exception:
                body_stopped = False

            if (
                not background_stopped
                or not body_stopped
            ):
                return False

            # Записываем событие завершения ровно один раз.
            if not self._shutdown_event_written:
                try:
                    self.journal.append(
                        "symbiont.shutdown",
                        {"id": self.identity.id()},
                    )
                    self._shutdown_event_written = True
                except Exception:
                    return False

            # Shutdown event is delivered while observers and their stores are
            # still live. Detach every Core-owned observer before closing stores.
            if not getattr(self, "_shutdown_listeners_removed", False):
                subscriptions = tuple(
                    getattr(self, "_journal_subscriptions", ())
                )
                remove_listener = getattr(self.journal, "remove_listener", None)
                if callable(remove_listener):
                    for listener in subscriptions:
                        remove_listener(listener)
                self._shutdown_listeners_removed = True
                self._journal_subscriptions = []

            # Закрываем ресурсы независимо: ошибка одного не пропускает остальные.
            components = (
                ("continuity_shadow", getattr(self, "continuity_shadow", None)),
                ("sis_integrity", self.sis_integrity),
                ("immune_memory", self.immune_memory),
                ("memory", self.memory),
            )

            failed = False
            for name, component in components:
                if component is None or name in self._shutdown_closed_components:
                    continue

                try:
                    component.close()
                    self._shutdown_closed_components.add(name)
                except Exception:
                    failed = True

            if failed:
                return False

            self._shutdown_complete = True
            return True


# ============================================================
# SHELL
# ============================================================

class Shell:
    def __init__(self, sym): self.sym = sym

    def require_permission(self, capability):
        if not self.sym.permissions.check(capability):
            print(f"[DENIED] Нет разрешения: {capability}")
            return False
        return True

    def banner(self):
        n = self.sym.profile.name()
        print(); print("=" * 62)
        print(f" {n.upper()}")
        print(f" Symbiont Core {CORE_VERSION}")
        print("=" * 62)
        print(f" ID: {self.sym.identity.id()}")
        print(f" Имя: {n} | Роль: {self.sym.profile.role()} | Стиль: {self.sym.profile.style()}")
        d = self.sym.devices.status()
        print(f" Устройство: {d['this_device']} | {'PRIMARY' if d['is_primary'] else 'SECONDARY'}")
        if self.sym.permissions.check("sensor_read"):
            battery_text = f"{self.sym.bodies.battery():.0f}%"
        else:
            battery_text = "доступ закрыт"
        print(f" Тело: {self.sym.bodies.active()} | Батарея: {battery_text}")
        llm = self.sym.llm_status()
        if llm.get("enabled") and llm.get("available"):
            print(f" LLM: {llm['name']} / {llm.get('model', '?')}")
        else:
            print(" LLM: не подключён (llm on)")
        print(f" P2P: {len(self.sym.peers.alive())} пиров")
        print(f" Слушание: {'вкл' if self.sym.listener.is_active() else 'выкл'}"
              f" | Проактивность: {'вкл' if self.sym.mind.proactive else 'выкл'}")
        print(" help — команды."); print()

    def require_primary(self):
        if self.sym.devices.is_primary(): return True
        print(f"[!] SECONDARY ({self.sym.devices.this_device()}). "
              f"Primary: {self.sym.devices.primary_device()}. "
              "Команды только на primary.")
        return False

    def run(self):
        try:
            self.banner()
            if not self.sym.p2p.start():
                print(
                    "[security] P2P не запущен: обязательная проверка безопасности "
                    "не пройдена либо сеть уже активна. Подробности см. в status."
                )
            try:
                last = self.sym.memory.last_night_report()
                if not last and self.sym.memory.count() > 3:
                    print("  [Напиши 'night' — разберу накопленное.]\n")
            except Exception: pass

            while True:
                try: raw = input("> ").strip()
                except (EOFError, KeyboardInterrupt): print(); break
                cleaned = clean_input(raw)
                if not cleaned: continue
                if self.sym.listener.is_active(): self.sym.listener.feed(cleaned)
                try:
                    if not self.execute(cleaned): break
                except Exception as exc:
                    print(f"[error] {exc}")
            self.sym.close()
        finally:
            self.sym.close()

    def execute(self, raw):
        raw = clean_input(raw)
        cmd, _, arg = raw.partition(" "); cmd = cmd.lower()

        if cmd in {"exit", "quit"}: print("Пока."); return False
        if cmd == "help": self.help(); return True
        if cmd == "status":
            print(json.dumps(self.sym.status(), ensure_ascii=False, indent=2)); return True

        if cmd == "permission":
            parts = arg.split()
            if not parts or parts[0].lower() == "list":
                print(json.dumps(
                    self.sym.permissions.snapshot(),
                    ensure_ascii=False,
                    indent=2,
                ))
                return True

            if len(parts) != 2 or parts[0].lower() not in {"allow", "deny"}:
                print("Usage: permission list | allow <capability> | deny <capability>")
                return True

            action, capability = parts[0].lower(), parts[1].lower()
            if capability not in self.sym.permissions.snapshot():
                print(f"Неизвестное разрешение: {capability}")
                return True

            if action == "allow":
                self.sym.permissions.allow(capability)
                event = "security.permission.granted"
            else:
                self.sym.permissions.deny(capability)
                event = "security.permission.denied"

            try:
                self.sym.journal.append(event, {
                    "capability": capability,
                    "actor": "owner_shell",
                })
            except Exception:
                pass

            print(f"{capability}: {'разрешено' if action == 'allow' else 'запрещено'}")
            return True

        if cmd == "memory-integrity":
            action = arg.strip().lower()
            if action in {"", "status"}:
                print(json.dumps(
                    self.sym._memory_integrity_status(),
                    ensure_ascii=False,
                    indent=2,
                ))
                return True
            if action == "baseline confirm":
                try:
                    result = self.sym.create_memory_integrity_baseline()
                    print(json.dumps(result, ensure_ascii=False, indent=2))
                except Exception as exc:
                    print(f"Memory Integrity baseline error: {type(exc).__name__}: {exc}")
                return True
            print("Usage: memory-integrity status | memory-integrity baseline confirm")
            return True

        if cmd == "immunity":
            if arg.strip().lower() != "scan":
                print("Usage: immunity scan")
                return True
            print(json.dumps(
                self.sym.run_immunity_scan(),
                ensure_ascii=False,
                indent=2,
            ))
            return True

        if cmd == "say":
            if not arg: print("Usage: say <text>"); return True
            mem_id = self.sym.remember(arg, kind="dialog", importance=5)
            links = self.sym.mind.build_links(mem_id, arg)
            result = self.sym.speak(arg)
            print(); print(result["response"])
            if links and links[0]["strength"] >= 0.5:
                top = links[0]
                print(f"\n  [связь: «{top['with'].text[:50]}», "
                      f"общее: {', '.join(top['common'][:3])}]")
            print(f"\n  [источник: {result['source']}]"); print(); return True

        if cmd == "remember":
            if not arg: print("Usage: remember <text>"); return True
            print(f"Memory: {self.sym.remember(arg, kind='general', importance=6)}")
            return True

        if cmd == "memory": self.show_memory(arg); return True
        if cmd == "recall":
            print(); print(self.sym.memory.recall_identity()); print(); return True

        if cmd == "pattern":
            p = self.sym.mind.notice_words()
            if p:
                print("\nПовторяющееся:")
                for w, c in p: print(f"  • «{w}» — {c}")
            else: print("Пока нет паттернов.")
            print(); return True

        if cmd == "emotions":
            e = self.sym.mind.notice_emotions()
            if e:
                print("\nЭмоции:")
                for n, c in e: print(f"  • {n} — {c}")
            else: print("Пока не вижу эмоций.")
            print(); return True

        if cmd == "today":
            ms = self.sym.memory.memories_today()
            if ms:
                print(f"\nСегодня ({len(ms)}):")
                for m in ms: print(f"  • ({human_ago(seconds_ago(m.created_at))}) {m.text[:70]}")
            else: print("Сегодня пусто.")
            print(); return True

        if cmd == "links":
            if not arg: print("Usage: links <word>"); return True
            found = self.sym.memory.search(arg, limit=5)
            if not found: print(f"Не помню «{arg}»."); return True
            print(f"\nСвязи «{arg}»:")
            for m in found[:3]:
                print(f"  • «{m.text[:60]}»")
                for l in self.sym.memory.links_of(m.memory_id)[:2]:
                    print(f"      → {l['kind']} ({l['strength']:.2f})")
            print(); return True

        if cmd in ("night", "ночь"): print(); print(self.sym.night_worker.run()); print(); return True
        if cmd in ("morning", "утро"):
            rep = self.sym.memory.last_night_report()
            if rep: print(f"\nПока ты спал ({rep['report_date']}):"); print(rep["text"])
            else: print("Пусто. Запусти: night")
            print(); return True

        if cmd in ("proactive", "проактивно"):
            a = arg.strip().lower()
            if a in ("on", ""):
                self.sym.mind.set_proactive(True); print("Проактивность включена.\n"); return True
            if a == "off":
                self.sym.mind.set_proactive(False); print("Проактивность выключена.\n"); return True
            if a in ("now", "сейчас"):
                msg = self.sym.mind.think_proactive()
                if msg: print(f"\n[проактивно] {msg}\n")
                else: print("Пока нечего сказать.\n")
                return True
            print("proactive on | off | now"); return True

        if cmd in ("listen", "слушать"):
            a = arg.strip().lower()
            if a in ("on", ""):
                self.sym.listener.start(); self.sym.permissions.allow("ambient_listen")
                print("Слушание включено.\n"); return True
            if a == "off":
                self.sym.listener.stop(); self.sym.permissions.deny("ambient_listen")
                print("Слушание выключено.\n"); return True
            print("listen on | listen off"); return True

        if cmd == "llm":
            a = arg.strip().lower()
            if not a or a == "status":
                print(json.dumps(self.sym.llm_status(), ensure_ascii=False, indent=2)); return True
            if a.startswith("on"):
                parts = arg.split()
                url = parts[1] if len(parts) > 1 else DEFAULT_LLM_URL
                model = parts[2] if len(parts) > 2 else DEFAULT_LLM_MODEL
                ok, msg = self.sym.llm_enable(url=url, model=model); print(msg); return True
            if a == "off": self.sym.llm_disable(); print("LLM отключён."); return True
            if a == "models":
                if self.sym.llm_provider is None: print("LLM не подключён."); return True
                m = self.sym.llm_provider.list_models(); print("Модели:", m if m else "(нет)"); return True
            print("llm [status|on <url> <model>|off|models]"); return True

        if cmd in ("name", "имя"):
            if not arg: print(f"Имя: {self.sym.profile.name()}"); return True
            try: print(f"Имя: {self.sym.profile.set_name(arg)}")
            except Exception as e: print(f"[error] {e}")
            return True

        if cmd in ("alias", "алиас"):
            if not arg: print(f"Алиасы: {', '.join(self.sym.profile.aliases())}"); return True
            try: print(f"Алиасы: {', '.join(self.sym.profile.add_alias(arg))}")
            except Exception as e: print(f"[error] {e}")
            return True

        if cmd in ("style", "стиль"):
            if not arg:
                print(f"Стиль: {self.sym.profile.style()}")
                print(f"Доступно: {', '.join(AgentProfile.STYLES.keys())}"); return True
            try: print(f"Стиль: {self.sym.profile.set_style(arg)}")
            except Exception as e: print(f"[error] {e}")
            return True

        if cmd in ("role", "роль"):
            if not arg:
                print(f"Роль: {self.sym.profile.role()}")
                print(f"Доступно: {', '.join(AgentProfile.ROLES.keys())}"); return True
            try: print(f"Роль: {self.sym.profile.set_role(arg)}")
            except Exception as e: print(f"[error] {e}")
            return True

        if cmd in ("trait", "черта"):
            if not arg:
                t = self.sym.profile.traits()
                if t:
                    print("Параметры:")
                    for k, v in t.items(): print(f"  • {k}: {int(v*100)}%")
                else: print("Параметров нет.")
                return True
            parts = arg.split()
            if len(parts) >= 2 and parts[0] in ("add", "убрать", "+", "-"):
                try:
                    d = float(parts[1])
                    if parts[0] in ("убрать", "-"): d = -d
                    name = parts[2] if len(parts) > 2 else "острота"
                    print(f"{name}: {int(self.sym.profile.adjust_trait(name, d)*100)}%")
                except Exception as e: print(f"[error] {e}")
                return True
            if len(parts) >= 2:
                try: print(f"{parts[0]}: {int(self.sym.profile.set_trait(parts[0], parts[1])*100)}%")
                except Exception as e: print(f"[error] {e}")
                return True
            print("trait <name> <0-100> | trait add <N> <name>"); return True

        if cmd in ("restore", "восстановить"):
            if not arg: print("Usage: restore <12 слов>"); return True
            if self.sym.identity.restore_from_phrase(arg):
                print("Восстановлено. Перезапусти Symbiont."); return True
            print("Неверная фраза."); return True

        if cmd in ("body", "тело"):
            if not arg:
                b = self.sym.bodies.list()
                batt = self.sym.bodies.battery()
                battery_text = f"{batt:.0f}%" if batt is not None else "доступ закрыт"
                print(f"Активное: {self.sym.bodies.active()} | Батарея: {battery_text}")
                for k, v in b.items(): print(f"  • {k} [{v.get('status')}]")
                return True
            parts = arg.split()
            if len(parts) >= 2 and parts[0] == "register":
                try:
                    self.sym.bodies.register(parts[1])
                    print(f"Зарегистрировано: {parts[1]}")
                except PermissionError as exc:
                    print(f"[DENIED] {exc}")
                return True
            if len(parts) >= 2 and parts[0] == "battery":
                try:
                    lvl = float(parts[1]); self.sym.bodies.set_battery(lvl)
                    batt = self.sym.bodies.battery()
                    battery_text = f"{batt:.0f}%" if batt is not None else "доступ закрыт"
                    print(f"Батарея: {battery_text}"); return True
                except Exception as e: print(f"[error] {e}"); return True
            try:
                if self.sym.bodies.set_active(arg): print(f"Активное тело: {arg}")
                else: print("Неизвестное тело.")
            except PermissionError as exc:
                print(f"[DENIED] {exc}")
            return True

        if cmd in ("peers", "пиры"):
            ps = self.sym.peers.alive()
            if not ps: print("Пиров нет."); return True
            for p in ps:
                print(f"  • {p.name} [{p.role}] ({p.peer_id[:12]}) "
                      f"{p.address}:{p.tcp_port} [{human_ago(unix_time() - p.last_seen)}]")
            return True

        if cmd in ("quest", "квест"):
            if "|" in arg:
                parts = [p.strip() for p in arg.split("|")]
                title = parts[0] if len(parts) > 0 else "Квест"
                desc = parts[1] if len(parts) > 1 else ""
                try: reward = float(parts[2]) if len(parts) > 2 else 5.0
                except Exception: reward = 5.0
                rank = parts[4] if len(parts) > 4 else ""
                if len(parts) < 4:
                    q = self.sym.quests.create(title, desc, reward, self.sym.identity.id(), rank)
                    print(f"Квест создан: {q.quest_id} (не делегирован)"); return True
                peer_id = parts[3]
                q, result = self.sym.quests.delegate(title, desc, reward, peer_id, rank)
                if q: print(f"Квест {q.quest_id}: {result[:200]}")
                else: print(f"Не удалось: {result}")
                return True
            print("quest <title> | <desc> | <reward> | <peer_id> | <rank>"); return True

        if cmd == "tools":
            print("Инструменты:", ", ".join(self.sym.tools.list_tools())); return True

        if cmd.startswith("tool "):
            parts = arg.split(maxsplit=1)
            name = parts[0] if parts else ""
            extra = parts[1] if len(parts) > 1 else ""
            if name == "memory_search": res = self.sym.tools.call(name, query=extra)
            elif name == "ask_llm": res = self.sym.tools.call(name, prompt=extra)
            else: res = self.sym.tools.call(name)
            print(json.dumps(res, ensure_ascii=False, indent=2)); return True

        if cmd == "decide":
            if "|" not in arg: print("decide <ситуация> | <вариант1> | <вариант2>"); return True
            parts = [p.strip() for p in arg.split("|")]
            sit = parts[0]; opts = parts[1:] if len(parts) > 1 else ["принять", "отклонить"]
            res = self.sym.mind.decide(sit, opts, use_tools=True)
            print(f"→ {res['decision']} | {res['reason']}"); return True

        if cmd == "sync":
            snap = self.sym.sync_engine.export_snapshot()
            out = self.sym.root / "sync_export.json"
            atomic_write(out, json.dumps(snap, ensure_ascii=False))
            print(f"Snapshot: {out} ({snap['count']} memories)"); return True

        if cmd == "sync from":
            print("Usage: sync (без аргументов)"); return True

        if cmd == "food":
            if self.sym.economy.allocate_food():
                print(f"Еда: +{DEFAULT_FOOD_BUDGET:.2f} {CURRENCY}")
            else: print("Сегодня уже было.")
            return True

        if cmd == "balance":
            s = self.sym.economy.snapshot(); print(f"Баланс: {s['balance']} {s['currency']}"); return True

        if cmd == "verify":
            valid, count = self.sym.journal.verify()
            print(f"Journal {'OK' if valid else 'FAILED'}: {count} events"); return True

        if cmd in ("speak", "голос"):
            if not arg: print("Usage: speak <text>"); return True
            if not self.require_permission("device_speak"): return True
            if BODY is not None and BODY.speak(arg): print(f"Произнесено: {arg}")
            else: print("Тело не поддерживает голос.")
            return True

        if cmd in ("listen", "услышь"):
            if not self.require_permission("microphone"): return True
            if BODY is None: print("Тело не подключено."); return True
            text = BODY.listen()
            if text:
                print(f"Услышано: {text}")
                self.sym.remember(text, kind="dialog", importance=5)
                self.sym.mind.think(text)
            else: print("Тишина.")
            return True

        if cmd == "notify":
            if not arg: print("Usage: notify <text>"); return True
            if not self.require_permission("device_notify"): return True
            if BODY is not None and BODY.notify("Сим", arg): print("Уведомление отправлено.")
            else: print("Уведомления недоступны.")
            return True

        if cmd == "sensor":
            if not self.require_permission("sensor_read"): return True
            if BODY is None: print("Тело не подключено."); return True
            print(json.dumps(BODY.sensor(arg or "accelerometer"), ensure_ascii=False, indent=2))
            return True

        if cmd == "location":
            if not self.require_permission("location_read"): return True
            if BODY is None: print("Тело не подключено."); return True
            print(json.dumps(BODY.location(), ensure_ascii=False, indent=2))
            return True

        if cmd == "vibrate":
            if not self.require_permission("device_vibrate"): return True
            if BODY is not None and BODY.vibrate(200): print("Вибрация.")
            else: print("Вибрация недоступна.")
            return True

        if cmd == "body_info":
            if BODY is None: print("Тело не подключено.")
            else: print(json.dumps(BODY.info(), ensure_ascii=False, indent=2))
            return True

        # Если не команда — как разговор
        mem_id = self.sym.remember(raw, kind="dialog", importance=5)
        links = self.sym.mind.build_links(mem_id, raw)
        result = self.sym.speak(raw)
        print(); print(result["response"])
        if links and links[0]["strength"] >= 0.5:
            print(f"\n  [связь: «{links[0]['with'].text[:50]}»]")
        print(); return True

    def help(self):
        print("""
Команды:
  say <text>          — сказать
  remember <text>     — запомнить
  memory [query]      — память
  recall              — что я знаю о тебе
  pattern             — повторяющиеся слова
  emotions            — эмоции
  today               — что было сегодня
  links <word>        — связи для слова
  night / morning     — разбор дня / утро

  proactive on/off/now
  listen on/off
  permission list
  permission allow <capability>
  permission deny <capability>
  name / alias / style / role / trait
  body [register|battery] <...>
  peers / quest <t>|<d>|<r>|<peer>|<rank>
  tools / tool <name> / decide <s>|<o1>|<o2>
  sync — snapshot памяти
  restore <12 слов>
  llm status|on|off|models
  memory-integrity status
  memory-integrity baseline confirm — создать исходный манифест (однократно)
  immunity scan       — сканирование активной защиты
  food / balance / status / verify / exit
""")

    def show_memory(self, query):
        if not query: ms = self.sym.memory.important(10)
        else: ms = self.sym.memory.search(query)
        if not ms: print("Пусто."); return
        print()
        for m in ms:
            w = m.importance + m.recall_count * RECALL_BOOST
            print(f"[{m.importance}/10 | вес≈{w:.1f} | recall={m.recall_count}] {m.memory_id}")
            print(f"  ({human_ago(seconds_ago(m.created_at))}) {m.text[:200]}")
        print()


# ============================================================
# SELF TEST
# ============================================================

def self_test():
    import tempfile
    assert BODY is not None, "Body module failed to load"
    assert BODY.is_available() is True
    with tempfile.TemporaryDirectory() as temporary:
        sym = Symbiont(Path(temporary), show_recovery_phrase=False)
        assert sym.identity.id().startswith("sym-")
        mem_id = sym.remember("Symbiont сохраняет непрерывность.",
                              kind="principle", importance=10, tags=["memory"])
        assert mem_id.startswith("mem-")
        assert sym.memory.search("непрерывность")
        r = sym.speak("Что ты знаешь о памяти?"); assert r["response"]

        mem2 = sym.remember("Symbiont связывает воспоминания.", kind="principle", importance=9)
        links = sym.mind.build_links(mem2, "Symbiont связывает воспоминания.")
        assert isinstance(links, list)
        assert isinstance(sym.mind.notice_words(min_count=2), list)
        assert isinstance(sym.mind.notice_emotions(), list)
        assert isinstance(sym.memory.archived_count(), int)
        assert isinstance(sym.memory.memories_today(), list)
        assert isinstance(sym.memory.recall_identity(), str)

        report = sym.night_worker.run(); assert isinstance(report, str) and len(report) > 0
        assert sym.memory.last_night_report() is not None
        assert "enabled" in sym.llm_status()

        sym.mind.set_proactive(True); assert sym.mind.proactive is True
        _ = sym.mind.think_proactive()
        sym.mind.set_proactive(False)

        assert sym.profile.set_role("RESEARCHER") == "RESEARCHER"
        assert sym.profile.set_role("ANALYST") == "ANALYST"
        sym.profile.set_trait("острота", 40)
        assert "острота" in sym.profile.traits()
        sym.profile.adjust_trait("острота", 10)
        assert sym.profile.traits()["острота"] > 0.4

        sym.bodies.set_battery(50)
        assert 49 <= sym.bodies.data.get("battery", 0) <= 51
        sym.bodies.set_battery(10)
        assert sym.bodies.data.get("battery", 0) < BATTERY_MIN
        phrase = generate_recovery_phrase(12)
        assert validate_recovery_phrase(phrase) is True
        assert validate_recovery_phrase("неверная фраза") is False

        # decide
        res = sym.mind.decide("опасность", ["защитить", "игнорировать"])
        assert res["decision"] == "защитить"

        # tools
        assert "memory_search" in sym.tools.list_tools()
        assert sym.tools.call("get_balance").get("ok") is True

        # sync
        snap = sym.sync_engine.export_snapshot()
        assert snap["count"] >= 1

        # listener
        sym.listener.start(); assert sym.listener.is_active() is True
        sym.listener.stop(); assert sym.listener.is_active() is False

        # economy
        sym.economy.credit(25, "self-test")
        assert sym.economy.snapshot()["balance"] >= 25

        # quest
        q = sym.quests.create("Test", "Desc", 5, sym.identity.id())
        assert q.quest_id.startswith("quest-")

        valid, _ = sym.journal.verify(); assert valid
        sym.close()
        return True


# ============================================================
# MAIN
# ============================================================

def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--root", default=str(ROOT_DIR))
    parser.add_argument("--restore", default=None)
    args = parser.parse_args()

    if args.test:
        if self_test(): print("SYMBIONT SELF-TEST: PASSED")
        return

    if args.restore:
        identity_path = Path(args.root) / "identity.json"
        try:
            if Identity.restore_at_path(identity_path, args.restore):
                print("Identity восстановлена. Запусти Symbiont без --restore.")
                return
        except Exception as exc:
            print(f"Ошибка восстановления Identity: {exc}")
            return
        print("Неверная recovery phrase.")
        return

    sym = Symbiont(Path(args.root))
    Shell(sym).run()


if __name__ == "__main__":
    main(
)
