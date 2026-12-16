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
import re
import secrets
import socket
import struct
import sqlite3
import sys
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

from core.memory_record import MemoryRecord  # noqa: E402,F401
from core.wallet import Wallet  # noqa: E402,F401

try:
    from pgi.symbiont_snapshot_adapter import SymbiontSnapshotAdapter
    SymbiontPGIAdapter = SymbiontSnapshotAdapter
except Exception:
    SymbiontPGIAdapter = None

try:
    from pgi.contracts import (
        MemoryJournalProbe as PGIMemoryJournalProbe,
        default_contract as pgi_memory_journal_contract,
        baseline_threshold as pgi_baseline_threshold,
    )
except Exception:
    PGIMemoryJournalProbe = None
    pgi_memory_journal_contract = None
    pgi_baseline_threshold = None

try:
    from pgi.contracts import (
        gradient as pgi_gradient,
        evaluate_report_scenarios as pgi_transition_scenarios,
    )
except Exception:
    pgi_gradient = None
    pgi_transition_scenarios = None

try:
    from pgi.contracts import ForecastLedger as PGIForecastLedger
except Exception:
    PGIForecastLedger = None

try:
    from pgi.contracts import ImmuneChainProbe as PGIImmuneChainProbe
except Exception:
    PGIImmuneChainProbe = None

try:
    from pgi.contracts import ContinuityChainProbe as PGIContinuityChainProbe
except Exception:
    PGIContinuityChainProbe = None

try:
    from pgi.contracts import PermissionChainProbe as PGIPermissionChainProbe
except Exception:
    PGIPermissionChainProbe = None

try:
    from pgi.contracts import SolutionCheck as PGISolutionCheck
except Exception:
    PGISolutionCheck = None

PGI_FORECAST_OUTCOME_LABELS = {
    "CONFIRMED": "сбылся",
    "NOT_CONFIRMED": "не сбылся",
    "UNVERIFIED": "не проверяется по фактам",
    "PENDING": "ждёт",
}

PGI_SCENARIO_LABELS = {
    "SUPPORTED": "поддержан",
    "WEAKENED": "ослаблен",
    "CONFLICTED": "противоречив",
    "OPEN": "открыт",
}

# Порог доставки MemoryVault -> EventJournal берётся из измеренного baseline:
# p95 наблюдаемых задержек x множитель, но не меньше нижней границы.
PGI_TRANSITION_BASELINE_MULTIPLIER = 10
PGI_TRANSITION_BASELINE_FLOOR_SECONDS = 1.0
PGI_TRANSITION_BASELINE_MIN_SAMPLES = 5

try:
    from core import local_reasoning as local_reasoning_engine
except Exception:
    local_reasoning_engine = None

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


class TSKPinError(Exception):
    """TSK state is not the one the owner enabled (missing or mismatched journal pin)."""


class StartupIntegrityError(RuntimeError):
    """Persistent data is missing or damaged in a way that must not be papered over.

    Raised before anything is created or overwritten, so the owner can restore
    the data folder from a backup.
    """

try:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from core.body import get_body
    BODY = get_body()
except Exception:
    BODY = None



# --- Foundation modules (extracted from this file) --------------------------
# Re-exported here so `symbiont_core.<name>` keeps working for tests, scripts
# and core/* modules that import these names from the Core.
from core.constants import (  # noqa: E402,F401
    BATTERY_MIN, CORE_VERSION, CURRENCY, DECAY_MIN_WEIGHT, DECAY_PER_DAY,
    DEFAULT_FOOD_BUDGET, DEFAULT_LLM_MODEL, DEFAULT_LLM_URL, LISTEN_DEBOUNCE_SEC,
    LISTEN_MIN_LENGTH, MAX_MEMORY_RESULTS, P2P_BROADCAST_INTERVAL, P2P_PEER_TIMEOUT,
    P2P_TCP_PORT, P2P_UDP_PORT, RECALL_BOOST, ROOT_DIR, SMSA_PERMISSION_MAP,
)
from core.recovery_phrase import (  # noqa: E402,F401
    WORDLIST, derive_identity, derive_master_seed, generate_recovery_phrase,
    validate_recovery_phrase,
)
from core.utils import (  # noqa: E402,F401
    atomic_write, broadcast_targets, canonical_json, clamp, clean_input, digest,
    human_ago, now_iso, parse_iso, quarantine_file, seconds_ago, sqlite_quick_check,
    terminal_safe, unix_time,
)
from core.event_journal import EventJournal, JournalIntegrityError  # noqa: E402,F401
from core.context_bus import ContextBus  # noqa: E402,F401
from core.permission_gate import PermissionGate  # noqa: E402,F401
from core.body_registry import Bodies  # noqa: E402,F401
import core.body_registry as _body_registry  # noqa: E402
_body_registry.set_hardware_body_getter(lambda: BODY)  # late-bound: reads this module's BODY
from core.agent_profile import AgentProfile  # noqa: E402,F401
from core.owner_profile import OwnerProfile  # noqa: E402,F401
from core.onboarding import Onboarding, extract_name, style_for  # noqa: E402,F401
from core import law as law_module  # noqa: E402
from core.device_registry import DeviceRegistry  # noqa: E402,F401
from core.symbiont_identity import Identity, IdentityError  # noqa: E402,F401

try:
    from core.llm_openai import OpenAIProvider
except Exception:
    OpenAIProvider = None


















# ============================================================
# LLM
# ============================================================

from core.llm_provider import LLMProvider, OllamaProvider  # noqa: E402,F401


# ============================================================
# MEMORY
# ============================================================

from core.memory_vault import MemoryVault  # noqa: E402,F401


# ============================================================
# COGNITIVE STATE
# ============================================================

from core.cognitive_state import CognitiveStateError, CognitiveState  # noqa: E402,F401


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
        self.llm = None; self.profile = None; self.state = None; self.owner = None
        self._reasoning_context = None
        self._sce_lines = None
        self.sce = None   # SCE подключает ядро; без него разговор работает как раньше
        self.tools = None; self.proactive = False
        self.motivations = list(self.DEFAULT_MOTIVATIONS)

    def _sce_dialogue(self, setting):
        """Диалоговый слой SCE, если он есть и включён настройкой; иначе None."""
        sce = getattr(self, "sce", None)
        if sce is None:
            return None
        try:
            return sce.dialogue if sce.config.get(setting) else None
        except Exception:
            return None

    def _sce_context(self, request):
        dialogue = self._sce_dialogue("dialogue.context")
        if dialogue is None:
            return []
        try:
            return dialogue.context_for(request)
        except Exception:
            return []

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
        reasoning_lines = getattr(self, "_reasoning_context", None) or []
        self._reasoning_context = None
        if reasoning_lines:
            system += ("\n\nЧто следует из правил владельца (проверено логикой Сима; не спорь с этим "
                       "без новых фактов, а статус «предположение» или «противоречие» передай честно):\n"
                       + "\n".join(reasoning_lines))
        sce_lines = getattr(self, "_sce_lines", None) or []
        self._sce_lines = None
        if sce_lines:
            system += ("\n\nНадёжность знаний по теме сообщения (оценка SCE). Передай честно: что "
                       "подтверждено, что известно только со слов владельца, что оспорено. Не выдавай "
                       "непроверенное за факт:\n" + "\n".join(f"• {line}" for line in sce_lines))
        owner_text = self._owner_prompt()
        if owner_text:
            system += ("\n\nЧто владелец сам рассказал о себе (это его слова; "
                       "«чего делать нельзя» — граница, которую ты не переходишь):\n" + owner_text)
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

    def _owner_prompt(self):
        owner = getattr(self, "owner", None)
        if owner is None:
            return ""
        try:
            return owner.prompt_text()
        except Exception:
            return ""

    OWNER_QUESTION = re.compile(
        r"(что|чего)\s+ты\s+(знаешь|помнишь)\s+(обо\s+мне|про\s+меня|о\s+мне)"
        r"|\bкто\s+я\b|\bкак\s+меня\s+зовут\b|\bчто\s+ты\s+обо\s+мне\s+знаешь\b",
        re.IGNORECASE,
    )

    def _owner_answer(self, request):
        """Ответ о владельце — только из того, что он сам рассказал (без догадок)."""
        if not self.OWNER_QUESTION.search(str(request or "")):
            return None
        owner = getattr(self, "owner", None)
        lines = owner.summary_lines() if owner is not None else []
        if not lines:
            return ("Я пока мало о тебе знаю: мы ещё не знакомились. "
                    "Напиши «знакомство» — это минуты три.")
        low = str(request).lower()
        if "как меня зовут" in low and owner.get("name"):
            return f"Тебя зовут {owner.get('name')}."
        text = ["Вот что ты сам мне рассказал:"]
        text.extend(f"  {number}. {label}: {value}" for number, _, label, value in lines)
        text.append("Исправить или убрать пункт — «обо мне».")
        return "\n".join(text)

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

        # Questions about the owner are answered only from what the owner said.
        owner_answer = self._owner_answer(request)
        if owner_answer:
            response = owner_answer
            source = "owner_profile"

        # A rule said in conversation is kept as a standing rule (the owner's own words).
        rule_note = None if response else self._capture_rule(request)

        # First try deterministic local reasoning over restored memory.
        local_reasoning = None if response else self._local_reasoning(request, memories)
        if local_reasoning:
            response = local_reasoning
            source = "local_reasoning"
        if rule_note:
            response = rule_note + ("\n\n" + response if response else "")
            source = "local_reasoning"

        sce_lines = [] if response else self._sce_context(request)
        if not response and self.llm is not None and self.llm.is_available():
            self._sce_lines = sce_lines
            ans = self.llm.chat(self._llm_messages(request, memories), timeout=90.0)
            if ans:
                response = ans.strip()
                source = self.llm.name

        if not response:
            response = self._local(request, memories)
            source = "local"
            asked = (local_reasoning_engine is not None
                     and local_reasoning_engine.is_question(request))
            if sce_lines and asked:
                response += ("\n\nЧто я об этом знаю и насколько надёжно:\n"
                             + "\n".join(f"• {line}" for line in sce_lines))
        self._sce_lines = None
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
        sce_hint = None
        dialogue = self._sce_dialogue("dialogue.proactive")
        if dialogue is not None:
            try:
                sce_hint = dialogue.proactive_hint()
            except Exception:
                sce_hint = None
        if sce_hint: ctx.append("Что стоит проверить (SCE): " + sce_hint)
        prompt = ("Посмотри на мою память, принципы и открытые задачи и скажи, что сейчас важно. "
                  "Одно-два предложения. Если есть незавершённое — предложи следующий безопасный шаг. По-русски.\n\n" + "\n".join(ctx))
        ans = None
        if self.llm is not None and self.llm.is_available():
            ans = self.llm.chat([{"role": "user", "content": prompt}], timeout=60.0)
        if not ans:
            if sce_hint:
                ans = sce_hint
            elif patterns:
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
        """Локальный вывод по правилам из памяти, без LLM.

        Отвечает только если вопрос касается правила; объясняет каждый шаг
        (правило -> факт -> вывод, в том числе цепочки) и честно говорит,
        каких данных не хватает. Ничего не исполняет — только сообщает.
        """
        if local_reasoning_engine is None:
            return None
        records = self._reasoning_records(memories)
        if not records:
            return None
        result = local_reasoning_engine.reason(request, records)
        if not result:
            # Nothing relevant to say ourselves: what the rules imply still helps the LLM.
            self._reasoning_context = local_reasoning_engine.context_lines(records, request)
            return None
        event = ("cognition.local_reasoning" if result["kind"] == "conclusion"
                 else "cognition.local_reasoning_gap")
        try:
            self.journal.append(event, local_reasoning_engine.journal_payload(request, result))
        except Exception:
            pass
        return result["text"]

    def _reasoning_records(self, memories=None):
        records = list(memories or [])
        vault = getattr(self, "memory", None)
        if vault is not None:
            # Для цепочек нужны все правила и свежие факты, а не только
            # то, что нашёл поиск по словам вопроса.
            for loader in (lambda: vault.by_kind("rule", 200), lambda: vault.principles(50),
                           lambda: vault.all_memories(300)):
                try:
                    records.extend(loader())
                except Exception:
                    pass
        return records

    def _capture_rule(self, request):
        """«если …, то …» в разговоре — правило владельца; храним его без угасания."""
        if local_reasoning_engine is None or not local_reasoning_engine.is_rule_statement(request):
            return None
        vault = getattr(self, "memory", None)
        if vault is None:
            return None
        def key(text):
            return re.sub(r"[\s.!]+", " ", str(text).lower().replace("ё", "е")).strip()
        try:
            known = {key(m.text) for m in vault.by_kind("rule", 500)}
        except Exception:
            known = set()
        shown = str(request).strip().rstrip(".")
        if key(request) in known:
            return f"Это правило я уже знаю: «{shown}»."
        try:
            vault.remember(str(request).strip(), kind="rule", importance=10, source="human",
                           tags=["rule", "from_dialog"])
        except Exception:
            return None
        return f"Запомнил правило: «{shown}». Буду проверять его по фактам."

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

from core.tool_registry import ToolContext, LLMToolAdapter, ToolRegistry  # noqa: E402,F401


# ============================================================
# MEMORY SYNC ENGINE
# ============================================================

from core.memory_sync import SyncContext, MemorySyncEngine  # noqa: E402,F401


# ============================================================
# NIGHT WORKER
# ============================================================

from core.night_worker import NightWorker  # noqa: E402,F401


# ============================================================
# AMBIENT LISTENER
# ============================================================

from core.ambient_listener import AmbientListener  # noqa: E402,F401


# ============================================================
# PEERS
# ============================================================

from core.p2p_network import (  # noqa: E402,F401
    Peer, PeerDirectory, P2PNetworkContext, P2PNetwork,
)


# ============================================================
# QUESTS
# ============================================================

from core.quest_board import Quest, QuestBoardContext, QuestBoard  # noqa: E402,F401


# ============================================================
# ECONOMY
# ============================================================

from core.economy import Economy, EconomyStateError  # noqa: E402,F401
from core.mandates import KINDS as MANDATE_KINDS, MandateBook, MandateError  # noqa: E402,F401
from core.translation_memory import TranslationMemory  # noqa: E402
from core.night_schedule import NightReviewWorker  # noqa: E402
from core.income_ledger import (  # noqa: E402,F401
    IncomeLedger, IncomeLedgerError, IncomeLedgerStateError, format_amount, parse_amount,
)
from core.work import WorkBoard, WorkError, WorkStateError, STATUS_RU as WORK_STATUS_RU  # noqa: E402,F401
from core.draft_tool import DraftError, translate_draft  # noqa: E402,F401
from core.service_rules import ServiceRules, ServiceRulesError  # noqa: E402,F401
from core.autopilot import Autopilot  # noqa: E402,F401
from core.service_desk import ServiceDesk  # noqa: E402,F401
from core import transfer as transfer_module  # noqa: E402


# ============================================================
# PROACTIVE WORKER
# ============================================================

from core.proactive_worker import ProactiveWorker  # noqa: E402,F401
from core.immunity_worker import ImmunityWorker  # noqa: E402,F401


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
        self._startup_quarantined = []
        self._startup_notes = []
        self.immune_cross_check = None
        self.immune_cross_check_error = None
        self.journal = EventJournal(self.root / "events.log")
        try:
            self._had_history = self.journal.verify()[1] > 0
        except Exception:
            self._had_history = True
        if getattr(self.journal, "high_water_created", False):
            # First anchoring of an existing journal (upgrade, or the anchor was
            # removed): leave a visible trace instead of re-anchoring silently.
            self.journal.append("security.journal_anchor_created", {
                "events_anchored": self.journal.verify()[1],
            })

        # SSS stores evidence; SIS anchors it. Neither authorizes actions.
        self.immune_memory = None
        self.immune_memory_error = None
        self.sis_integrity = None
        self.sis_integrity_error = None

        if ImmuneMemory is not None:
            try:
                problem = sqlite_quick_check(self.root / "immune_memory.sqlite3")
                if problem:
                    raise StartupIntegrityError(
                        "immune_memory.sqlite3 failed SQLite integrity check: " + problem
                    )
                self.immune_memory = ImmuneMemory(
                    self.root / "immune_memory.sqlite3"
                )

                if SISIntegrity is not None:
                    try:
                        problem = sqlite_quick_check(
                            self.root / "sis_integrity" / "anchors.sqlite3"
                        )
                        if problem:
                            raise StartupIntegrityError(
                                "SIS anchors.sqlite3 failed SQLite integrity check: " + problem
                            )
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
                self._startup_immune_cross_check()
            except Exception as exc:
                self.immune_memory_error = (
                    f"{type(exc).__name__}: {exc}"
                )
                if self.sis_integrity is not None:
                    try:
                        self.sis_integrity.close()
                    except Exception:
                        pass
                if self.sis_integrity_error is None:
                    # Found by the fault drill: SIS was switched off with Immune
                    # Memory and nothing said why.
                    self.sis_integrity_error = (
                        "disabled because Immune Memory is unavailable"
                    )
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
        self.continuity_witness_error = None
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
                # The witness is optional strength on top of Shadow. If it cannot be
                # opened (never created, deleted, damaged), Shadow still runs without
                # it and the owner is told loudly — asking for more protection must
                # never silently remove the protection already there.
                if os.getenv("SYMBIONT_SCA1_WITNESS", "0").strip().lower() in {
                    "1", "true", "yes", "on"
                }:
                    try:
                        if PersistentWitness is None:
                            raise RuntimeError("PersistentWitness unavailable")
                        witness = PersistentWitness(self.root / "sca1_witness.sqlite3")
                    except Exception as exc:
                        witness = None
                        self.continuity_witness_error = f"{type(exc).__name__}: {exc}"
                try:
                    try:
                        candidate_shadow = ContinuityShadow(
                            self.root,
                            self.scp_identity,
                            witness=witness,
                        )
                    except Exception as exc:
                        if witness is None or "Witness" not in type(exc).__name__ + str(exc):
                            raise
                        # The witness disagrees with the verified ledger. Shadow keeps
                        # running without it; the disagreement is told and journaled.
                        try:
                            witness.close()
                        except Exception:
                            pass
                        witness = None
                        self.continuity_witness_error = f"{type(exc).__name__}: {exc}"
                        try:
                            self.journal.append("security.sca1.witness_mismatch",
                                                {"verdict": str(exc)[:200]})
                        except Exception:
                            pass
                        candidate_shadow = ContinuityShadow(
                            self.root,
                            self.scp_identity,
                            witness=None,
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
        # What the owner said about themself; durable, does not fade like memory.
        self.owner = OwnerProfile(self.root / "owner.json", self.journal)
        # The Law (docs/LAW.md + law/law-v1.json): compared with what the owner approved.
        self.law = law_module.LawGuard(Path(__file__).resolve().parent, self.root, self.journal)
        devices_existed = (self.root / "devices.json").exists()
        self.devices = DeviceRegistry(self.root / "devices.json", self.identity.id())
        # Перенос: «передан» — этот экземпляр больше не главный (без развилки);
        # «получен» — один раз записать приход в журнал.
        self.transferred_out = transfer_module.transferred_out(self.root)
        self._journal_transfer_in()
        if not devices_existed and self._had_history:
            # Found by the fault drill: a lost devices.json silently gave this
            # device a new code. The old code cannot be recovered; say so.
            self._startup_notes.append(
                "devices.json отсутствовал — устройству выдан новый код "
                f"{self.devices.this_device()}; прежний код восстановить нельзя"
            )
        try:
            self.state = CognitiveState(self.root / "cognitive_state.json")
        except CognitiveStateError as exc:
            # Not security data: keep the damaged file aside, start from defaults,
            # and say so; never replace it silently.
            moved = quarantine_file(self.root / "cognitive_state.json")
            self._startup_quarantined.append(("cognitive_state.json", moved, str(exc)))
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
        self._guard_memory_store(self.root / "memory.sqlite3")
        self.memory = MemoryVault(self.root / "memory.sqlite3", self.journal)

        # Memory Integrity: read-only контроль целостности MemoryVault.
        # MemoryVault остаётся источником истины.
        self.memory_integrity = None
        if MemoryIntegrity is not None:
            # Seal key: derived from the SIS anchor key (Law, art. 6 addition —
            # memory is checked by independent SIS evidence, not only by its
            # own unkeyed hash chain). Without SIS the seal cannot be checked.
            seal_key = None
            if getattr(self, "sis_integrity", None) is not None:
                try:
                    seal_key = self.sis_integrity.derive_key("memory-integrity-seal/1")
                except Exception:
                    seal_key = None
            self.memory_integrity = MemoryIntegrity(
                self.memory,
                self.root / "memory.integrity.json",
                seal_key=seal_key,
                seal_required=self._memory_seal_attested,
            )
        self.memory_integrity_status = self._memory_integrity_status()

        # Owner's hybrid rule: records written through the Symbiont's own
        # paths are accepted automatically; records from outside (import,
        # sync, microphone) wait for the owner's confirmation.
        self._integrity_untrusted = threading.local()
        self._memory_integrity_record_listener = None
        if self.memory_integrity is not None:
            integrity = self.memory_integrity

            def _register_with_integrity(record):
                external = getattr(self._integrity_untrusted, "active", False)
                trusted = (not external) and record.source in integrity.TRUSTED_SOURCES
                try:
                    decision = integrity.record_new(record, trusted=trusted)
                except Exception as exc:
                    try:
                        self.journal.append(
                            "security.memory_integrity.ledger_failed",
                            {
                                "memory_id": record.memory_id,
                                "error_type": type(exc).__name__,
                            },
                        )
                    except Exception:
                        pass
                    raise
                if decision == "pending":
                    try:
                        self.journal.append(
                            "memory.integrity.pending",
                            {"memory_id": record.memory_id, "source": record.source},
                        )
                    except Exception:
                        pass

            self._memory_integrity_record_listener = _register_with_integrity
            self.memory.add_record_listener(_register_with_integrity)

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
                    graph_nodes = refresh_result.get("graph_nodes", 0)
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

        self._memory_v2_record_listener = None
        self._memory_v2_link_listener = None
        if self.memory_v2 is not None and self.memory_v2.enabled:
            def _index_committed_memory(record):
                # MemoryVault has already committed the canonical record.
                # V2 is a disposable shadow index and cannot veto that write.
                try:
                    self.memory_v2.index_record(record)
                    self.memory_v2_error = None
                except Exception as exc:
                    self.memory_v2_error = (
                        f"live_index: {type(exc).__name__}: {exc}"
                    )
                    try:
                        self.journal.append(
                            "memory.v2.live_index_failed",
                            {
                                "memory_id": record.memory_id,
                                "error_type": type(exc).__name__,
                                "mode": "canonical_vault_write_preserved",
                            },
                        )
                    except Exception:
                        pass
                    raise

            def _index_committed_link(link):
                # Link is already committed in MemoryVault. V2 remains a shadow.
                try:
                    self.memory_v2.index_link(link)
                    self.memory_v2_error = None
                except Exception as exc:
                    self.memory_v2_error = (
                        f"live_link_index: {type(exc).__name__}: {exc}"
                    )
                    try:
                        self.journal.append(
                            "memory.v2.live_link_index_failed",
                            {
                                "from_id": link.get("from_id"),
                                "to_id": link.get("to_id"),
                                "kind": link.get("kind"),
                                "error_type": type(exc).__name__,
                                "mode": "canonical_vault_link_preserved",
                            },
                        )
                    except Exception:
                        pass
                    raise

            self._memory_v2_record_listener = _index_committed_memory
            self._memory_v2_link_listener = _index_committed_link
            self.memory.add_record_listener(self._memory_v2_record_listener)
            self.memory.add_link_listener(self._memory_v2_link_listener)

        self.context = ContextBus()
        self.mind = CognitiveEngine(
            self.memory,
            self.context,
            self.journal,
            memory_v2=self.memory_v2,
        )
        self.mind.profile = self.profile
        self.mind.owner = self.owner
        # Rule watcher: a new fact or rule is checked against the owner's rules at once.
        self._rule_alerts = []
        self._rule_alert_keys = set()
        self.memory.add_record_listener(self._watch_rules)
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

        # Active immunity works on its own (owner's design). It is created
        # here but started only by the interactive Shell, so library use and
        # tests do not spawn scans. Read-only: it never evaluates patches.
        self.immunity_worker = ImmunityWorker(
            self._autonomous_immunity_scan, self.journal,
        )
        if self.background_lifecycle is not None:
            self.background_lifecycle.register(
                "immunity_worker", self.immunity_worker.stop
            )

        # SCE — собственный механизм мышления (docs/SCE.md). Читает копию
        # памяти и пишет только в своё хранилище symbiont_data/sce/. Фоновое
        # мышление включает владелец командой «мышление фон вкл».
        self.sce = None
        self.sce_worker = None
        self._sce_error = None
        try:
            from core.sce.engine import SCEngine, SCEWorker
            self.sce = SCEngine(
                self.root / "sce",
                memory_path=self.root / "memory.sqlite3",
                llm=lambda: getattr(self, "llm_provider", None),
                journal=self.journal,
            )
            self.sce_worker = SCEWorker(self.sce, self.journal)
            self.mind.sce = self.sce
            if self.background_lifecycle is not None:
                self.background_lifecycle.register("sce_worker", self.sce_worker.stop)
        except Exception as exc:
            self._sce_error = f"{type(exc).__name__}: {exc}"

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
        # Реальный доход владельца (этап 1). Отдельно от SYM: Economy ≠ IncomeLedger.
        self.income = IncomeLedger(self.root / "income.json", self.journal)
        # Единица работы (этап 1: только with_owner). Текст клиента — в work_private/.
        self.work_board = WorkBoard(self.root / "work.json", self.journal,
                                    self.root / "work_private")
        # Этап 3: правила сервиса (утверждает владелец) и автопилот в их границах.
        self.service_rules = ServiceRules(self.root / "service_rules.json", self.journal)
        # Закон, статья 18: автономия только по мандату владельца.
        self.mandates = MandateBook(self.root / "mandates.json", self.journal)
        self.autopilot = Autopilot(self.service_rules, self.work_board,
                                   lambda: getattr(self, "llm_provider", None), self.journal)
        self.translation_memory = TranslationMemory(self.root / "translation_memory.json")
        self.service_desk = ServiceDesk(self.root, self.service_rules, self.work_board,
                                        self.autopilot, self.income, self.journal,
                                        mandates=self.mandates, memory=self.translation_memory)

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
            work_board=lambda: getattr(self, "work_board", None),
        )
        self.quests = QuestBoard(quest_context)
        # TSK is optional and non-destructive:
        # Load only an existing, integrity-checked TSK state that matches the
        # fingerprint pinned in the verified EventJournal when TSK was enabled.
        # Never derive a TSK identity implicitly; enabling is an owner action
        # (enable_tsk_from_phrase).
        self.tsk = None
        self.tsk_initialization_error = None
        if TrustedSecurityKernel is not None:
            try:
                tsk_state_path = self.root / "tsk_state.json"
                if tsk_state_path.exists():
                    candidate = TrustedSecurityKernel(root=self.root, auto_create=False)
                    candidate._load_state()
                    self._verify_tsk_pin(candidate)
                    self._attach_tsk(candidate)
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
            if self.tsk is None and self.tsk_initialization_error is None:
                # The owner enabled TSK (pin in the journal) but its state is gone:
                # that is a loss to report, not a TSK that was never enabled.
                try:
                    if (
                        not (self.root / "tsk_state.json").exists()
                        and self._tsk_pin_from_journal() is not None
                    ):
                        self.tsk_initialization_error = "TSKStateMissing"
                        last_tsk = next((e.get("type") for e in reversed(self.journal.all_events())
                                         if str(e.get("type", "")).startswith("tsk.")), None)
                        if last_tsk != "tsk.state_missing":
                            self.journal.append("tsk.state_missing", {"mode": "non_destructive"})
                except Exception:
                    pass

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
            import_memory=self._import_external_memory,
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


    LLM_KEY_ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
    LLM_MAX_TOKENS_RANGE = (16, 32768)
    LLM_TEMPERATURE_RANGE = (0.0, 2.0)

    def _save_llm_config(self, provider, url="", model="", settings=None):
        # В файл попадает только ИМЯ переменной с ключом, никогда сам ключ.
        data = {"provider": provider, "url": url, "model": model}
        data.update(settings or {})
        atomic_write(self.root / "llm.json", json.dumps(data, ensure_ascii=False, indent=2))

    def _llm_settings(self):
        p = self.llm_provider
        return {
            "max_tokens": getattr(p, "max_tokens", None),
            "temperature": getattr(p, "temperature", None),
            "api_key_env": getattr(self, "_llm_key_env", ""),
        }

    @classmethod
    def _check_llm_settings(cls, max_tokens=None, temperature=None):
        if max_tokens is not None:
            lo, hi = cls.LLM_MAX_TOKENS_RANGE
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not lo <= max_tokens <= hi:
                raise ValueError(f"max_tokens — целое от {lo} до {hi}")
        if temperature is not None:
            lo, hi = cls.LLM_TEMPERATURE_RANGE
            if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) \
                    or not lo <= float(temperature) <= hi:
                raise ValueError(f"temperature — число от {lo:g} до {hi:g}")

    def _load_llm_config(self):
        cfg = self.root / "llm.json"
        if not cfg.exists():
            return
        try:
            d = json.loads(cfg.read_text(encoding="utf-8"))
            provider = d.get("provider", "")
            url = d.get("url", DEFAULT_LLM_URL)
            model = d.get("model", DEFAULT_LLM_MODEL)
            if provider and self.llm_url_problem(url):
                return
            max_tokens, temperature = d.get("max_tokens"), d.get("temperature")
            try:
                self._check_llm_settings(max_tokens, temperature)
            except ValueError:
                max_tokens = temperature = None
            key_env = d.get("api_key_env") or ""
            if key_env and not self.LLM_KEY_ENV_RE.match(key_env):
                return
            api_key = os.environ.get(key_env) if key_env else None
            if key_env and not api_key:
                self._llm_error = f"нет ключа в переменной {key_env} — LLM не подключён"
                return
            self._llm_key_env = key_env
            if provider == "openai":
                kwargs = {"api_key": api_key}
                if max_tokens is not None: kwargs["max_tokens"] = max_tokens
                if temperature is not None: kwargs["temperature"] = temperature
                self.llm_provider = OpenAIProvider(url=url, model=model, **kwargs)
                self._tool_llm_adapter.set_provider(self.llm_provider)
                self.mind.connect_llm(self.llm_provider)
            elif provider == "ollama":
                self.llm_provider = OllamaProvider(url=url, model=model,
                                                   max_tokens=max_tokens, temperature=temperature)
                self._tool_llm_adapter.set_provider(self.llm_provider)
                self.mind.connect_llm(self.llm_provider)
        except Exception:
            pass

    @staticmethod
    def llm_url_problem(url):
        """None if the LLM address is acceptable, else a reason in plain words.

        Conversations go to this address, so plain http is allowed only to this
        device; anything else must be https. Other schemes (file:, ftp:) are refused.
        """
        from urllib.parse import urlparse
        try:
            parsed = urlparse(str(url).strip())
        except ValueError:
            return "адрес не разобран"
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and host:
            return None
        if parsed.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
            return None
        if parsed.scheme == "http":
            return "незашифрованный http разрешён только для localhost — используй https"
        return f"схема «{parsed.scheme or 'нет'}» не поддерживается — нужен https"

    def llm_enable(self, url=DEFAULT_LLM_URL, model=DEFAULT_LLM_MODEL, api_key_env=""):
        problem = self.llm_url_problem(url)
        if problem:
            return False, f"LLM не подключён: {problem}"
        api_key = None
        if api_key_env:
            if not self.LLM_KEY_ENV_RE.match(api_key_env):
                return False, "Имя переменной для ключа — латиница, цифры и _, например SYMBIONT_LLM_KEY"
            api_key = os.environ.get(api_key_env)
            if not api_key:
                return False, (f"Переменная {api_key_env} пуста. Задай её в Termux сам "
                               f"(не в чате) и перезапусти симбионта.")
        if OpenAIProvider is not None:
            p = OpenAIProvider(url=url, model=model, api_key=api_key)
            if p.is_available():
                self.llm_provider = p
                self._llm_key_env = api_key_env
                self._tool_llm_adapter.set_provider(p)
                self.mind.connect_llm(p)
                self._save_llm_config("openai", url, model, self._llm_settings())
                self._llm_event("llm.connected", url, model, api_key_env)
                key_note = f" (ключ из {api_key_env})" if api_key_env else ""
                return True, f"LLM: {url} / {model}{key_note}"
        if api_key_env:
            return False, f"LLM недоступен по {url} с ключом из {api_key_env}"
        p = OllamaProvider(url=url, model=model)
        if not p.is_available():
            return False, f"LLM недоступен по {url}"
        self.llm_provider = p
        self._tool_llm_adapter.set_provider(p)
        self.mind.connect_llm(p)
        self._llm_key_env = ""
        self._save_llm_config("ollama", url, model, self._llm_settings())
        self._llm_event("llm.connected", url, model)
        return True, f"Ollama: {url} / {model}"

    def llm_configure(self, max_tokens=None, temperature=None):
        """Изменить длину ответа и температуру подключённого LLM."""
        if self.llm_provider is None:
            raise ValueError("LLM не подключён: сначала llm on <url> <model>")
        self._check_llm_settings(max_tokens, temperature)
        p = self.llm_provider
        if max_tokens is not None:
            p.max_tokens = max_tokens
        if temperature is not None:
            p.temperature = float(temperature)
        self._save_llm_config(p.name, getattr(p, "url", ""), getattr(p, "model", ""),
                              self._llm_settings())
        return self._llm_settings()


    def _llm_event(self, kind, url="", model="", key_env=""):
        """Where the owner's texts may go is history: host and model, never the key or path."""
        from urllib.parse import urlparse
        host = urlparse(url).hostname or "" if url else ""
        try:
            self.journal.append(kind, {"host": host, "model": model,
                                       "local": host in ("localhost", "127.0.0.1", "::1"),
                                       "key_from_env": bool(key_env)})
        except Exception:
            pass

    def llm_disable(self):
        was = self.llm_provider
        self._llm_key_env = ""
        self.llm_provider = None
        self._tool_llm_adapter.set_provider(None)
        self.mind.connect_llm(None)
        self._save_llm_config("none")
        if was is not None:
            self._llm_event("llm.disconnected", getattr(was, "url", ""), getattr(was, "model", ""))

    def llm_status(self):
        if self.llm_provider is None:
            status = {"enabled": False}
            if getattr(self, "_llm_error", None):
                status["error"] = self._llm_error
            return status
        settings = self._llm_settings()
        return {
            "enabled": True,
            "name": self.llm_provider.name,
            "available": self.llm_provider.is_available(),
            "url": getattr(self.llm_provider, "url", "?"),
            "model": getattr(self.llm_provider, "model", "?"),
            "max_tokens": settings["max_tokens"],
            "temperature": settings["temperature"],
            "api_key_env": settings["api_key_env"] or None,
            "api_key_loaded": bool(getattr(self.llm_provider, "has_api_key", False)),
        }

    def speak(self, text): return self.mind.think(text)

    def converse(self, text):
        """One dialogue turn owned by the Core, identical for every interface.

        The owner's words and the Symbiont's own reply both become long-term
        memory, so the Symbiont remembers what it said, not only what it heard.
        """
        mem_id = self.remember(text, kind="dialog", importance=5)
        links = self.mind.build_links(mem_id, text)
        sce_note = self._sce_message_note(mem_id, text)
        result = self.speak(text)
        reply_id = None
        reply = str(result.get("response") or "").strip()
        if sce_note:
            reply = f"{reply}\n\n{sce_note}" if reply else sce_note
            result["response"] = reply
            result["sce_note"] = sce_note
        if reply:
            try:
                reply_id = self.memory.remember(
                    reply, kind="dialog", importance=5, source="symbiont",
                    metadata={"in_reply_to": mem_id,
                              "request_id": result.get("request_id")},
                )
                self.memory.link(mem_id, reply_id, "reply", 1.0)
            except Exception as exc:
                try:
                    self.journal.append("memory.reply_store_failed", {
                        "in_reply_to": mem_id,
                        "error_type": type(exc).__name__,
                    })
                except Exception:
                    pass
        result["memory_id"] = mem_id
        result["reply_memory_id"] = reply_id
        result["links"] = links
        return result

    def _sce_message_note(self, mem_id, text):
        """SCE сразу учитывает сообщение владельца и замечает противоречие."""
        dialogue = self.mind._sce_dialogue("dialogue.notes") if getattr(self, "mind", None) else None
        if dialogue is None:
            return ""
        try:
            record = self.memory.get_by_id(mem_id)
            notes = dialogue.ingest_message(
                mem_id, text, source=getattr(record, "source", "human") or "human",
                kind=getattr(record, "kind", "dialog") or "dialog",
                created_at=getattr(record, "created_at", "") or "",
            )
            return notes.text()
        except Exception:
            return ""

    # ---------- start-up integrity: no silent fresh starts ----------

    def _guard_memory_store(self, path):
        """Refuse to start with an empty memory the journal says once existed."""
        path = Path(path)
        if not path.exists() or path.stat().st_size == 0:
            if any(e.get("type") == "memory.created" for e in self.journal.all_events()):
                raise StartupIntegrityError(
                    "memory.sqlite3 is missing or empty, but EventJournal records "
                    "saved memories; refusing to start with an empty memory"
                )
            return
        problem = sqlite_quick_check(path)
        if problem:
            raise StartupIntegrityError(
                "memory.sqlite3 failed SQLite integrity check: " + problem
            )

    def _startup_immune_cross_check(self):
        """Compare keyed SIS anchors with Immune Memory right at start.

        Immune Memory refills its facts from the journal at start, so a deleted
        database looks healthy on its own; only the keyed anchors show what is
        gone (for example scan evidence that is not in the journal).
        """
        if self.immune_memory is None or self.sis_integrity is None:
            return
        try:
            check = self.sis_integrity.cross_check(self.immune_memory)
        except Exception as exc:
            self.immune_cross_check = {"valid": None, "error_type": type(exc).__name__}
            return
        self.immune_cross_check = check
        if check.get("valid") is not False:
            return
        summary = {
            "anchors_without_evidence": len(check.get("anchors_without_evidence") or []),
            "mismatched": len(check.get("mismatched") or []),
            "unanchored_evidence": len(check.get("unanchored_evidence") or []),
        }
        # Kept apart from immune_memory_error, which successful recordings reset.
        self.immune_cross_check_error = (
            "SIS cross-check failed at start: "
            + ", ".join(f"{k}={v}" for k, v in summary.items())
        )
        try:
            self.journal.append("security.immune_cross_check_failed", summary)
        except Exception:
            pass

    def _journal_transfer_in(self):
        path = self.root / transfer_module.MARKER_IN
        if not path.exists():
            return
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
            if info.get("journaled"):
                return
            self.journal.append("continuity.transfer.imported", {
                "from_device": info.get("from_device", ""),
                "to_device": self.devices.this_device(),
                "exported_at": info.get("exported_at", ""), "files": info.get("files", 0),
            })
            info["journaled"] = True
            atomic_write(path, json.dumps(info, ensure_ascii=False, indent=2))
        except Exception:
            pass

    def transfer_export(self, out_path, passphrase):
        """Выгрузить всего симбионта в зашифрованный файл и остановить этот экземпляр."""
        if not self.devices.is_primary():
            raise transfer_module.TransferError("Выгружать можно только с главного устройства")
        manifest = transfer_module.export_symbiont(
            self.root, out_path, passphrase,
            symbiont_id=self.identity.id(), device_id=self.devices.this_device())
        transfer_module.mark_transferred(self.root, manifest)
        self.transferred_out = transfer_module.transferred_out(self.root)
        try:
            self.journal.append("continuity.transfer.exported", {
                "device": self.devices.this_device(), "files": len(manifest["files"]),
                "archive_sha256": manifest["archive_sha256"],
            })
        except Exception:
            pass
        return manifest

    def transfer_cancel(self):
        if not transfer_module.cancel_transfer(self.root):
            return False
        self.transferred_out = None
        try:
            self.journal.append("continuity.transfer.cancelled", {"device": self.devices.this_device()})
        except Exception:
            pass
        return True

    def startup_faults(self):
        """What is degraded or was set aside at start, in plain words, for the owner."""
        faults = list(self._startup_notes)
        for name, moved, reason in self._startup_quarantined:
            faults.append(f"{name} был повреждён — отложен как {Path(moved).name}, используются значения по умолчанию")
        profile = getattr(self, "profile", None)
        if getattr(profile, "quarantined", None):
            faults.append(f"agent.json был повреждён — отложен как {Path(profile.quarantined).name}, профиль по умолчанию")
        devices = getattr(self, "devices", None)
        # Law, article 6: memory changed behind the Symbiont's back is an alarm the owner
        # learns about at once, not only when asking.
        if getattr(self, "memory_integrity", None) is not None:
            integrity = self._memory_integrity_status()
            seal = integrity.get("seal") or {}
            if integrity.get("status") == "INVALID":
                parts = []
                for key, label in (("changed", "изменено"), ("removed", "пропало"),
                                   ("added", "добавлено в обход"), ("forged", "подделано отпечатков")):
                    count = len(integrity.get(key) or [])
                    if count:
                        parts.append(f"{label}: {count}")
                problems = [item for item in (seal.get("problems") or [])
                            if not str(item).startswith("подделаны отпечатки")]
                if not parts and problems:
                    parts.append("печать: " + "; ".join(problems))
                    problems = []
                message = ("Память изменена в обход Сима (" + (", ".join(parts) or "не совпадает с эталоном")
                           + ")")
                if problems:
                    message += ". Печать: " + "; ".join(problems)
                faults.append(message + ". Закон, ст. 6. Подробности: memory-integrity status")
            elif integrity.get("status") == "SEAL_UNAVAILABLE":
                faults.append("печать памяти не проверена: SIS недоступен")
        law = getattr(self, "law", None)
        if law is not None:
            if law.quarantined:
                faults.append(f"law_approval.json был повреждён — отложен как {Path(law.quarantined).name}; "
                              "утверди Закон заново: «закон утвердить»")
            state, details = law.state()
            if state == law_module.CHANGED:
                faults.append("Закон изменён без утверждения владельца: " + ", ".join(details["changed"])
                              + ". Посмотри изменения и, если согласен, «закон утвердить»")
            elif state == law_module.BROKEN:
                faults.append(f"файлы Закона повреждены или пропали: {details.get('error')}")
        owner = getattr(self, "owner", None)
        if getattr(owner, "quarantined", None):
            faults.append(f"owner.json был повреждён — отложен как {Path(owner.quarantined).name}; "
                          "знакомство можно пройти заново командой «знакомство»")
        if getattr(devices, "quarantined", None):
            faults.append(f"devices.json был повреждён — отложен как {Path(devices.quarantined).name}")
        if self.immune_memory is None and self.immune_memory_error:
            faults.append(f"иммунная память выключена: {self.immune_memory_error}")
        elif self.immune_memory_error:
            faults.append(f"иммунная память: {self.immune_memory_error}")
        if self.immune_cross_check_error:
            faults.append(
                "иммунная память не сходится с якорями SIS — часть свидетельств утрачена "
                f"или изменена ({self.immune_cross_check_error.split(': ', 1)[-1]})"
            )
        if self.sis_integrity is None and self.sis_integrity_error:
            faults.append(f"SIS выключен: {self.sis_integrity_error}")
        if self.scp_identity is None:
            faults.append("ключ узла (NodeIdentity) не загружен — подписи SCA-1 и P2P недоступны")
        if self.continuity_shadow is None and self.continuity_shadow_error:
            faults.append(f"SCA-1 Shadow выключен: {self.continuity_shadow_error}")
        witness_error = getattr(self, "continuity_witness_error", None)
        if witness_error:
            if "LOCAL_BEHIND" in witness_error or "FORK_OR_REWRITE" in witness_error:
                faults.append("ТРЕВОГА: журнал непрерывности позади свидетеля или переписан — "
                              "похоже на откат или подмену. Shadow идёт без свидетеля; "
                              f"принять это нельзя, нужен разбор ({witness_error})")
            elif "LOCAL_AHEAD_UNCONFIRMED" in witness_error:
                faults.append("свидетель SCA-1 отстал: журнал ушёл вперёд, пока свидетель был выключен. "
                              "Shadow идёт без него. Принять проверенный журнал: «свидетель принять»")
            elif "missing" in witness_error and self._witness_was_created():
                faults.append("ТРЕВОГА: база свидетеля SCA-1 была создана, а теперь её нет — "
                              "похоже на удаление. Shadow идёт без свидетеля. Новую базу создавай, "
                              "только если знаешь, куда делась старая («свидетель создать»)")
            else:
                hint = " — создать: «свидетель создать»" if "missing" in witness_error else ""
                faults.append("свидетель SCA-1 не работает, Shadow идёт без него: "
                              f"{witness_error}{hint}")
        if self.tsk is None and self.tsk_initialization_error:
            hint = " — восстанови: tsk enable" if self.tsk_initialization_error in (
                "TSKStateMissing", "TSKError", "TSKIntegrityError") else ""
            faults.append(f"TSK не загружен: {self.tsk_initialization_error}{hint}")
        return faults

    def _witness_was_created(self):
        """The journal remembers that the owner created a witness store."""
        try:
            return any(e.get("type") == "security.sca1.witness_initialized"
                       for e in self.journal.all_events())
        except Exception:
            return False

    # ---------- TSK: owner-enabled root of trust ----------

    TSK_PIN_EVENT = "tsk.enabled"

    def _tsk_pin_from_journal(self):
        """Latest TSK pin from the verified journal, or None. Raises if journal is corrupt."""
        pin = None
        for event in self.journal.all_events():
            if event.get("type") == self.TSK_PIN_EVENT and isinstance(event.get("payload"), dict):
                pin = event["payload"]
        return pin

    def _verify_tsk_pin(self, tsk):
        pin = self._tsk_pin_from_journal()
        if pin is None:
            raise TSKPinError("TSK state has no pin in EventJournal")
        if (
            pin.get("node_id") != tsk.node_id()
            or not hmac.compare_digest(
                str(pin.get("public_key_fingerprint", "")), tsk.public_key_fingerprint()
            )
        ):
            raise TSKPinError("TSK state does not match the pinned fingerprint")
        return pin

    def _attach_tsk(self, tsk):
        tsk.record_identity_observation(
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
            # Pass the live identity interface: encrypted-at-rest
            # NodeIdentity intentionally never exports its private key.
            tsk.adopt_node_identity(self.scp_identity)
        self.tsk = tsk
        self.tsk_initialization_error = None

    def enable_tsk(self, phrase=None):
        """Owner action: create a TSK root bound to the Core secret and pin it.

        With a phrase: the phrase must reproduce this Core identity exactly.
        Without a phrase: the existing secret.key is used. Both paths give the
        same TSK root, because secret.key is derived from the phrase. Neither
        the phrase nor the secret is stored in TSK or written to the journal.
        """
        if TrustedSecurityKernel is None:
            raise TSKError("TSK module is unavailable")
        core_secret = self.identity.secret_key()
        if phrase is not None:
            normalized = " ".join((phrase or "").strip().lower().split())
            if not validate_recovery_phrase(normalized):
                raise TSKError("Recovery phrase checksum is invalid")
            ids = derive_identity(derive_master_seed(normalized))
            if not (
                hmac.compare_digest(ids["symbiont_id"], self.identity.id())
                and hmac.compare_digest(ids["public_key"], str(self.identity.public_key()))
                and hmac.compare_digest(ids["secret_key"], core_secret)
            ):
                raise TSKError("Recovery phrase does not belong to this Symbiont")
            method = "core_secret_confirmed_by_phrase"
        else:
            method = "core_secret"
        if not core_secret:
            raise TSKError("Core secret is missing")

        expected = TrustedSecurityKernel.expected_root_from_core_secret(core_secret)
        state_path = self.root / "tsk_state.json"
        if self.tsk is not None:
            raise TSKError("TSK state already exists; enabling twice is refused")
        if state_path.exists():
            pin = self._tsk_pin_from_journal()
            if (
                pin is None
                or pin.get("node_id") != expected["node_id"]
                or pin.get("public_key_fingerprint") != expected["public_key_fingerprint"]
            ):
                raise TSKError("TSK state already exists; enabling twice is refused")
            # A state for the pinned key that cannot be loaded (damaged, cut,
            # or replaced by a foreign one) is set aside and rebuilt from the
            # same secret: the key comes out identical and matches the pin.
            moved = [quarantine_file(state_path).name]
            marker_path = self.root / "tsk_recovery_marker.json"
            if marker_path.exists():
                try:
                    marker_ok = json.loads(marker_path.read_text(encoding="utf-8")).get(
                        "node_id") == expected["node_id"]
                except Exception:
                    marker_ok = False
                if not marker_ok:
                    moved.append(quarantine_file(marker_path).name)
            self.journal.append("tsk.state_repaired", {
                "node_id": expected["node_id"], "set_aside": moved, "actor": "owner_shell",
            })
        # Pin first: if creation is interrupted, retrying derives the same key.
        pin = self._tsk_pin_from_journal()
        if pin is None or pin.get("node_id") != expected["node_id"]:
            self.journal.append(self.TSK_PIN_EVENT, {
                "node_id": expected["node_id"],
                "public_key_fingerprint": expected["public_key_fingerprint"],
                "core_id": self.identity.id(),
                "method": method,
                "actor": "owner_shell",
            })
        tsk = TrustedSecurityKernel.from_core_secret(core_secret, root=self.root)
        self._verify_tsk_pin(tsk)
        self._attach_tsk(tsk)
        return self.tsk_status()

    def enable_tsk_from_phrase(self, phrase):
        return self.enable_tsk(phrase)

    def _tsk_marker_method(self):
        try:
            return json.loads(
                (self.root / "tsk_recovery_marker.json").read_text(encoding="utf-8")
            ).get("method")
        except Exception:
            return None

    def tsk_status(self):
        """Read-only TSK status for the owner."""
        state_exists = (self.root / "tsk_state.json").exists()
        result = {
            "enabled": self.tsk is not None,
            "state_file": state_exists,
            "initialization_error": self.tsk_initialization_error,
        }
        try:
            pin = self._tsk_pin_from_journal()
        except Exception as exc:
            pin = None
            result["pin_error"] = type(exc).__name__
        result["pinned"] = pin is not None
        if pin is not None:
            result["pinned_node_id"] = pin.get("node_id")
        tsk = self.tsk
        if tsk is not None:
            result.update({
                "node_id": tsk.node_id(),
                "public_key_fingerprint": tsk.public_key_fingerprint(),
                "pin_matches": bool(pin) and pin.get("node_id") == tsk.node_id()
                and pin.get("public_key_fingerprint") == tsk.public_key_fingerprint(),
                "state_integrity": tsk.get_integrity_status().get("status"),
                "recovery_bound": (self.root / "tsk_recovery_marker.json").exists(),
                "derivation": (pin or {}).get("method") or self._tsk_marker_method(),
                "trusted_peers": len(tsk.list_trusted(1.0)),
                "identity_bindings": len(tsk.list_identity_bindings()),
            })
        return result

    RULE_WATCH_KINDS = frozenset({"rule", "general", "fact", "observation", "state", "event", "status"})

    def _watch_rules(self, record):
        """Сторож правил: только сообщает владельцу, ничего не делает в мире."""
        if local_reasoning_engine is None:
            return
        kind = str(getattr(record, "kind", "")).lower()
        if kind not in self.RULE_WATCH_KINDS or str(getattr(record, "source", "")).lower() == "symbiont":
            return  # dialog is answered in the reply itself by think()
        alerts = local_reasoning_engine.alerts_for_record(
            self.mind._reasoning_records(), getattr(record, "memory_id", None))
        for alert in alerts:
            if alert["key"] in self._rule_alert_keys:
                continue
            self._rule_alert_keys.add(alert["key"])
            self._rule_alerts.append(alert)
            del self._rule_alerts[:-20]
            try:
                self.journal.append("cognition.rule_alert", {
                    "rule": alert["rule"][:200], "consequence": alert["consequence"][:200],
                    "counterexample": alert["counterexample"],
                    "memory_id": getattr(record, "memory_id", None),
                })
            except Exception:
                pass
            # A phone notification only if the owner allowed notifications (Law, art. 1 and 4).
            try:
                if BODY is not None and self.permissions.check("device_notify"):
                    BODY.notify("Сим", alert["text"][:200])
            except Exception:
                pass

    def pop_rule_alerts(self):
        alerts, self._rule_alerts = list(self._rule_alerts), []
        return alerts

    def remember(self, text, kind="general", importance=5, tags=None):
        # An owner's rule ("если …, то …") is kept as a rule: it does not fade like memories.
        if (kind == "general" and local_reasoning_engine is not None
                and local_reasoning_engine.is_rule_statement(text)):
            kind, importance = "rule", max(int(importance), 10)
        return self.memory.remember(text=text, kind=kind, importance=importance,
                                    tags=tags, source="human")

    def _record_immune_evidence(self, event):
        """Persist security, economy, quest, income and work events as factual evidence."""
        event_type = str(event.get("type", ""))
        # income./work. — реальные деньги и заказы: иммунитет должен их видеть.
        if not event_type.startswith(("security.", "economy.", "quest.", "tsk.", "income.", "work.")):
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
                or payload.get("work_id")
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

    def _memory_seal_attested(self):
        """Was memory ever sealed? The journal and the SIS-anchored immune memory say.

        A deleted seal file must read as an alarm, not as "never sealed".
        """
        if getattr(self, "_memory_seal_seen", False):
            return True
        found = False
        journal = getattr(self, "journal", None)
        if journal is not None:
            try:
                found = any(
                    event.get("type") == "security.memory_integrity.sealed"
                    for event in journal.all_events()
                )
            except Exception:
                found = False
        immune = getattr(self, "immune_memory", None)
        if not found and immune is not None:
            try:
                found = any(
                    item.get("source_event_type") == "security.memory_integrity.sealed"
                    for item in immune.list_evidence()
                )
            except Exception:
                found = False
        if found:
            self._memory_seal_seen = True
        return found

    def seal_memory_integrity(self, allow_broken=False):
        """Owner: seal memory fingerprints with the SIS-derived key."""
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        result = integrity.seal(allow_broken=allow_broken)
        # security.* events become immune evidence with a SIS anchor, so the
        # fact "memory was sealed" itself cannot be quietly removed.
        self.journal.append("security.memory_integrity.sealed", {
            "actor": "owner_shell",
            "sealed_records": result["sealed_records"],
            "sealed_ledger_lines": result["sealed_ledger_lines"],
            "manifest_sha256": result["manifest_sha256"],
            "resealed_over_broken": result["resealed_over_broken"],
            "resealed_forged": result["resealed_forged"],
        })
        self._memory_seal_seen = True
        self.memory_integrity_status = integrity.baseline_status()
        return result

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

    def _import_external_memory(self, record):
        """A record from another device waits for the owner's confirmation."""
        self._integrity_untrusted.active = True
        try:
            return self.memory.import_record(record)
        finally:
            self._integrity_untrusted.active = False

    def memory_integrity_pending(self):
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        return integrity.pending()

    def confirm_memory(self, memory_id):
        """Owner: «да, это моя память»."""
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        status = integrity.confirm_pending(memory_id)
        self.memory_integrity_status = status
        self.journal.append("security.memory_integrity.owner_confirmed", {
            "memory_id": str(memory_id),
            "actor": "owner_shell",
        })
        return status

    def upgrade_memory_integrity_baseline(self):
        """Owner-triggered move from a legacy baseline; the old file is archived."""
        integrity = getattr(self, "memory_integrity", None)
        if integrity is None:
            raise RuntimeError("MemoryIntegrity unavailable")
        result = integrity.upgrade_baseline()
        self.memory_integrity_status = integrity.baseline_status()
        self.journal.append("security.memory_integrity.baseline_upgraded", {
            "memory_count": result.get("memory_count", 0),
            "version": result.get("version"),
            "actor": "owner_shell",
        })
        return self.memory_integrity_status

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

    def _autonomous_immunity_scan(self):
        """Read-only cycle for ImmunityWorker: discovery and diagnostics only."""
        report = self.run_immunity_scan()
        checks = report.get("integrity_diagnostics", {}).get("checks", [])
        scan_evidence = report.get("scan_evidence") or {}
        summary = {
            "ok": report.get("ok"),
            "errors": list(report.get("errors") or []),
            "integrity_fail": sum(item.get("status") == "FAIL" for item in checks),
            "candidate_count": int(scan_evidence.get("candidate_count", 0)),
            "result": report.get("result"),
        }
        # One cycle: the scan, then PGI's contract checks recorded as suspicions.
        try:
            summary["pgi_suspicions"] = self.record_pgi_findings().get("recorded", 0)
        except Exception as exc:
            summary["pgi_error"] = type(exc).__name__
        # Integration hardening: the joints between components, every cycle.
        try:
            from pgi.contracts import IntegrationChainProbe
            from pgi.contracts.integration_chain import finding_keys
            summary["integration_findings"] = finding_keys(IntegrationChainProbe.from_symbiont(self).check())
        except Exception as exc:
            summary["integration_error"] = type(exc).__name__
        # The immune system drills itself (pgi.sandbox.drill), when the code changed or
        # once a day: Law Gate → authority → sandbox → attack polygon → completeness →
        # suspicions → vaccine drafts → owner decision. It detects; it never accepts a
        # risk and never fixes. Only what is new and undecided becomes an alert.
        try:
            from pgi.sandbox.drill import ImmunityDrill
            drill = ImmunityDrill(self.root, law_guard=self.law, immune_memory=self.immune_memory,
                                  sis_integrity=self.sis_integrity, journal=self.journal).run()
            if drill is not None:
                summary["sandbox"] = drill
        except Exception as exc:
            summary["sandbox"] = {"ran": False, "error": type(exc).__name__}
        # Law, articles 15–17: the Law's hash and the journal are checked every cycle.
        try:
            law_report = self.law_check(record=True)
            summary["law_deviations"] = law_report.get("counts", {}).get(law_module.DEVIATION, 0)
            summary["law_alarm"] = bool(law_report.get("alarm"))
        except Exception as exc:
            summary["law_error"] = type(exc).__name__
        return summary

    PGI_RECORDED_STATUSES = ("DEVIATION", "VIOLATION", "SUSPECTED")

    def pgi_chain_reports(self):
        """Read-only: every PGI chain check this installation can run."""
        reports = []
        try:
            from pgi.contracts import (
                MemoryJournalProbe, ImmuneChainProbe, ContinuityChainProbe,
                PermissionChainProbe, default_contract, baseline_threshold,
            )
        except Exception:
            return reports
        probe = MemoryJournalProbe(self.memory, self.journal)
        try:
            window = baseline_threshold(
                probe.observed_delays(), unit="seconds",
                multiplier=PGI_TRANSITION_BASELINE_MULTIPLIER,
                floor=PGI_TRANSITION_BASELINE_FLOOR_SECONDS,
                min_samples=PGI_TRANSITION_BASELINE_MIN_SAMPLES,
            )
        except ValueError:
            window = None
        reports.append(MemoryJournalProbe(self.memory, self.journal, default_contract(window)).check())
        if self.immune_memory is not None:
            reports.append(ImmuneChainProbe(self.journal, self.immune_memory, self.sis_integrity).check())
        reports.append(ContinuityChainProbe(
            self.journal, self.continuity_shadow, self.root / "continuity" / "ledger.jsonl").check())
        reports.append(PermissionChainProbe(
            self.permissions, self.journal, smsa=self.smsa, smsa_requested=self.smsa_requested,
            permission_map=self.smsa_permission_map, policy_path=self.root / "security_policy.json",
        ).check())
        try:
            from pgi.contracts import IntegrationChainProbe
            reports.append(IntegrationChainProbe.from_symbiont(self).check())
        except Exception:
            pass
        return reports

    def record_pgi_findings(self):
        """Record PGI contract findings as anchored suspicions (hypotheses, never facts)."""
        if self.immune_memory is None or self.sis_integrity is None:
            return {"recorded": 0, "reason": "immune memory or SIS unavailable"}
        recorded = 0
        for report in self.pgi_chain_reports():
            contract = (report.get("contract") or {}).get("contract_id")
            for finding in report.get("findings") or []:
                if finding.get("status") not in self.PGI_RECORDED_STATUSES:
                    continue
                key = {"contract": finding.get("transition") or contract,
                       "record": finding.get("record_id"), "reason": finding.get("reason")}
                identity = hashlib.sha256(canonical_json(key).encode("utf-8")).hexdigest()
                evidence_id = self.immune_memory.record_evidence(
                    source_event_id="pgi-finding-" + identity,
                    source_event_type="immune.pgi.finding.candidate",
                    source_event_hash=identity,
                    evidence_kind="suspicion",
                    summary=f"PGI {finding.get('status')}: {key['contract']} {key['reason']}",
                    incident_id=identity,
                    details={**key, "status": finding.get("status"), "pgi_version": report.get("version")},
                )
                item = next((i for i in self.immune_memory.list_evidence(incident_id=identity)
                             if i.get("evidence_id") == evidence_id), None)
                if item is not None:
                    self.sis_integrity.anchor_evidence(item)
                    recorded += 1
        return {"recorded": recorded}

    def law_check(self, *, record=False):
        """Проверить статьи Закона (только чтение); отклонения — подозрения в иммунную память."""
        report = law_module.check_law(self, self.law)
        if record:
            try:
                report["evidence"] = law_module.record_deviations(
                    report, self.immune_memory, self.sis_integrity)
            except Exception as exc:
                report["evidence"] = {"recorded": 0, "error": type(exc).__name__}
        if not record:
            return report  # a plain look at the Law leaves no trace in the journal
        try:
            self.journal.append("security.law.checked", {
                "law_state": report.get("law_state"), "counts": report.get("counts", {}),
                "alarm": bool(report.get("alarm")),
                "recorded": (report.get("evidence") or {}).get("recorded"),
            })
        except Exception:
            pass
        return report

    def approve_law(self):
        """Утверждение Закона владельцем. Вызывается только командой владельца в Shell."""
        return self.law.approve(self.immune_memory, self.sis_integrity)

    def run_p2p_drill(self, *, record=True):
        """Owner-started attack drill on throw-away nodes (fresh keys, 127.0.0.1 only)."""
        sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments" / "active_immunity"))
        from p2p_drill import P2PDrill
        report = P2PDrill(Path(__file__).resolve().parent).run()
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = reports / f"p2p-drill-{stamp}.json"
        atomic_write(path, json.dumps(report, ensure_ascii=False, indent=2))
        report["report_path"] = str(path)
        if record and self.immune_memory is not None and self.sis_integrity is not None:
            report["evidence"] = P2PDrill.record(report, self.immune_memory, self.sis_integrity)
        return report

    def run_fault_drill(self, *, record=True, timeout_seconds=120):
        """Owner-started drill on temporary copies of the data folder; live data stays untouched."""
        sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments" / "active_immunity"))
        from fault_drill import FaultDrill
        report = FaultDrill(Path(__file__).resolve().parent, self.root,
                            timeout_seconds=timeout_seconds).run()
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = reports / f"fault-drill-{stamp}.json"
        atomic_write(path, json.dumps(report, ensure_ascii=False, indent=2))
        report["report_path"] = str(path)
        if record and self.immune_memory is not None and self.sis_integrity is not None:
            report["evidence"] = FaultDrill.record(report, self.immune_memory, self.sis_integrity)
        return report

    def run_mutation_drill(self, *, modules=None, count=20, rerun=False, record=True, log=None,
                           seed=None):
        """Owner-started drill: mutate a COPY of the code, check that tests notice.
        The live project is never modified; findings are suspicions only."""
        sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments" / "active_immunity"))
        from mutation_drill import MutationDrill
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        drill = MutationDrill(Path(__file__).resolve().parent, reports, log=log)
        previous_score = drill.last_score()
        only = None
        if rerun:
            only = drill.last_survivors()
            if not only:
                return {"status": "NOTHING_TO_RERUN", "findings": [], "results": []}
        report = drill.run(modules=modules, count=count, only=only, seed=seed)
        report["rerun"] = bool(rerun)
        report["previous_score"] = previous_score
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = reports / f"mutation-drill-{stamp}.json"
        atomic_write(path, json.dumps(report, ensure_ascii=False, indent=2))
        report["report_path"] = str(path)
        if record and self.immune_memory is not None and self.sis_integrity is not None:
            report["evidence"] = MutationDrill.record(report, self.immune_memory, self.sis_integrity)
        return report

    # ------------------------------------------------ лечение: Сим пишет тесты для своих дыр

    def _heal_lab(self, log=None):
        sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments" / "active_immunity"))
        from heal_lab import HealLab
        reports = self.root / "immune_reports"
        reports.mkdir(parents=True, exist_ok=True)
        return HealLab(Path(__file__).resolve().parent, reports, log=log)

    def heal_open_findings(self):
        """Пропущенные поломки из последних мутационных учений, ещё без кандидата."""
        sys.path.insert(0, str(Path(__file__).resolve().parent / "experiments" / "active_immunity"))
        from mutation_drill import MutationDrill
        reports = self.root / "immune_reports"
        drill = MutationDrill(Path(__file__).resolve().parent, reports)
        lab = self._heal_lab()
        taken = {(c["finding"]["module"], c["finding"]["line"], c["finding"].get("id"))
                 for c in lab.candidates() if c["status"] in ("ready", "applied", "rejected")}
        cache = {}
        cache_path = reports / "mutation_coverage_cache.json"
        if cache_path.is_file():
            try:
                cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except Exception:
                cache = {}
        for path in reversed(drill.previous_reports()):
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            out = []
            for r in report.get("results", []):
                if r.get("status") != "survived":
                    continue
                if (r["module"], r["line"], r["id"]) in taken:
                    continue
                out.append(({"module": r["module"], "line": r["line"], "id": r["id"],
                             "source_line": r["source_line"], "point": r["point"]},
                            MutationDrill.tests_for(cache, r["module"], r["line"]) if cache else []))
            return out
        return []

    def heal_prepare(self, count=3, attempts=3, log=None):
        lab = self._heal_lab(log=log)
        prepared = []
        for finding, tests in self.heal_open_findings()[:max(1, int(count))]:
            data = lab.prepare(self.llm_provider, finding, tests, attempts=attempts)
            prepared.append(data)
            try:
                self.journal.append("immunity.heal.prepared", {
                    "candidate": data["id"], "module": finding["module"], "line": finding["line"],
                    "status": data["status"], "attempts": len(data["attempts"]),
                    "code_sha256": data["code_sha256"]})
            except Exception:
                pass
        return prepared

    def heal_apply(self, cid):
        """Только по «да» владельца: тест пишется в tests/immune/ и проверяется заново."""
        if not self.devices.is_primary():
            raise RuntimeError("Применять можно только на главном устройстве")
        lab = self._heal_lab()
        try:
            data = lab.apply(cid, confirmed_by_owner=True)
        except Exception as exc:
            try:
                self.journal.append("immunity.heal.apply_failed", {"candidate": cid, "reason": str(exc)[:200]})
            except Exception:
                pass
            raise
        try:
            self.journal.append("immunity.heal.applied", {"candidate": cid, "path": data["applied_path"],
                                                          "code_sha256": data["code_sha256"]})
        except Exception:
            pass
        return data

    def start_service_desk(self):
        """Стойка заказов шлюза: берёт входящие из gateway/inbox (этап 3)."""
        started = self.service_desk.start()
        lifecycle = getattr(self, "background_lifecycle", None)
        if started and lifecycle is not None:
            try:
                lifecycle.register("service_desk", self.service_desk.stop)
            except Exception:
                pass
        return started

    def memory_v2_preview(self, question=None, limit=8):
        """Что сделал бы Memory V2 с настоящей памятью — только чтение, ничего не пишет.

        Строит временный индекс в памяти процесса; хранилище не меняется, отметки
        «вспоминалось» не ставятся. Нужен, чтобы решить о включении на данных.
        """
        from datetime import datetime, timezone
        from core.memory_v2_runtime import MemoryV2Runtime, vault_importance
        runtime = MemoryV2Runtime(self.memory, enabled=True, shadow=True)
        refreshed = runtime.refresh()
        records = self.memory.all_memories()
        own = [r for r in records if (r.source or "") == "symbiont" and (r.kind or "") == "dialog"]
        out = {"records": len(records), "own_replies": len(own), "indexed": refreshed.get("indexed", 0),
               "added": [], "generalizations": [], "fading": []}
        if question:
            base = self.memory.search(question, limit=MAX_MEMORY_RESULTS, mark=False)
            seen = {str(m.memory_id) for m in base}
            free = max(0, MAX_MEMORY_RESULTS - len(base))
            extra = runtime.search_records(question, limit=free * 3, exclude_ids=seen, mark_recall=False)
            out["found"] = [m.text for m in base]
            out["added"] = [m.text for m in extra[:free]]
        owner_texts = [r.text for r in records if (r.source or "") != "symbiont" and r.text]
        reflection = runtime.reflect(owner_texts)
        consolidated = runtime.consolidate(reflection)
        if consolidated is not None:
            out["generalizations"] = [c.content for c in consolidated.accepted][:limit]
        now = datetime.now(timezone.utc)
        scored = []
        for r in records:
            try:
                created = datetime.fromisoformat(str(r.created_at).replace("Z", "+00:00"))
                age = max(0.0, (now - created).total_seconds())
            except Exception:
                age = 0.0
            res = runtime.decay_score(importance=vault_importance(r.importance), activation=1.0,
                                      age_seconds=age, recall_count=int(getattr(r, "recall_count", 0) or 0))
            scored.append((res.priority, r))
        scored.sort(key=lambda item: item[0])
        out["fading"] = [(round(p, 2), r.text, r.importance, r.source) for p, r in scored[:limit]]
        return out

    def start_night_review(self):
        """Ночной разбор по расписанию — работает, только пока действует мандат night_review."""
        worker = getattr(self, "night_review", None)
        if worker is None:
            worker = self.night_review = NightReviewWorker(self.mandates, self.night_worker,
                                                           self.memory, self.journal)
        started = worker.start()
        lifecycle = getattr(self, "background_lifecycle", None)
        if started and lifecycle is not None:
            try:
                lifecycle.register("night_review", worker.stop)
            except Exception:
                pass
        return started

    def start_autonomous_immunity(self):
        """Start the autonomous immunity loop unless the owner turned it off."""
        flag = os.getenv("SYMBIONT_IMMUNITY_AUTONOMOUS", "1").strip().lower()
        if flag in {"0", "false", "no", "off"}:
            return False
        return self.immunity_worker.start()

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

        # SIS anchors are only meaningful when compared with Immune Memory.
        cross_check = None
        if self.immune_memory is not None and self.sis_integrity is not None:
            try:
                cross_check = self.sis_integrity.cross_check(self.immune_memory)
            except Exception as exc:
                cross_check = {
                    "valid": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }

        component_errors = bool(
            immune_memory_status["error"] or sis_integrity_status["error"]
        )
        integrity_failure = (
            not valid
            or immune_memory_status["verified"] is False
            or sis_integrity_status.get("valid") is False
            or count_mismatch is True
            or (cross_check is not None and cross_check.get("valid") is False)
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
            "anchor_cross_check": cross_check,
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
            "immunity_worker": self.immunity_worker.status(),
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
            "income": self.income.status(),
            "work": self.work_board.status(),
            "service": {"accepting": self.service_rules.accepting(),
                        "approved": self.service_rules.is_approved(),
                        "stopped": self.service_rules.get()["stopped"]},
            "journal": journal_status,
            "immune_memory": immune_memory_status,
            "sis_integrity": sis_integrity_status,
            "sss": sss_status,
            "continuity": (
                {**self.continuity_shadow.status(),
                 "witness_error": getattr(self, "continuity_witness_error", None)}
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
            getattr(self, "immunity_worker", None),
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
                # Memory V2 shadow-index observers on MemoryVault are Core-owned too.
                record_listener = getattr(self, "_memory_v2_record_listener", None)
                if record_listener is not None:
                    self.memory.remove_record_listener(record_listener)
                    self._memory_v2_record_listener = None
                link_listener = getattr(self, "_memory_v2_link_listener", None)
                if link_listener is not None:
                    self.memory.remove_link_listener(link_listener)
                    self._memory_v2_link_listener = None
                integrity_listener = getattr(self, "_memory_integrity_record_listener", None)
                if integrity_listener is not None:
                    self.memory.remove_record_listener(integrity_listener)
                    self._memory_integrity_record_listener = None
                # The rule watcher is Core-owned as well.
                remove_record = getattr(self.memory, "remove_record_listener", None)
                if callable(remove_record):
                    remove_record(self._watch_rules)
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

def _integration_probe(sym):
    try:
        from pgi.contracts import IntegrationChainProbe
    except Exception:
        return None
    return IntegrationChainProbe.from_symbiont(sym)


class Shell:
    COMMANDS = {
        'exit': "_cmd_exit",
        'quit': "_cmd_exit",
        'help': "_cmd_help",
        'status': "_cmd_status",
        'pgi': "_cmd_pgi",
        'permission': "_cmd_permission",
        'memory-integrity': "_cmd_memory_integrity",
        'immunity': "_cmd_immunity",
        'say': "_cmd_say",
        'remember': "_cmd_remember",
        'memory': "_cmd_memory",
        'recall': "_cmd_recall",
        'pattern': "_cmd_pattern",
        'emotions': "_cmd_emotions",
        'today': "_cmd_today",
        'links': "_cmd_links",
        'night': "_cmd_night",
        'ночь': "_cmd_night",
        'morning': "_cmd_morning",
        'утро': "_cmd_morning",
        'proactive': "_cmd_proactive",
        'проактивно': "_cmd_proactive",
        'listen': "_cmd_listen_ambient",
        'слушать': "_cmd_listen_ambient",
        'llm': "_cmd_llm",
        'name': "_cmd_name",
        'имя': "_cmd_name",
        'alias': "_cmd_alias",
        'алиас': "_cmd_alias",
        'style': "_cmd_style",
        'стиль': "_cmd_style",
        'role': "_cmd_role",
        'роль': "_cmd_role",
        'trait': "_cmd_trait",
        'черта': "_cmd_trait",
        'restore': "_cmd_restore",
        'восстановить': "_cmd_restore",
        'body': "_cmd_body",
        'тело': "_cmd_body",
        'сеть': "_cmd_network",
        'network': "_cmd_network",
        'peers': "_cmd_peers",
        'пиры': "_cmd_peers",
        'quest': "_cmd_quest",
        'квест': "_cmd_quest",
        'tools': "_cmd_tools",
        'decide': "_cmd_decide",
        'sync': "_cmd_sync",
        'food': "_cmd_food",
        'balance': "_cmd_balance",
        'доход': "_cmd_income",
        'income': "_cmd_income",
        'порог': "_cmd_threshold",
        'работа': "_cmd_work",
        'сервис': "_cmd_service",
        'мандат': "_cmd_mandate",
        'память2': "_cmd_memory_v2",
        'свидетель': "_cmd_witness",
        'witness': "_cmd_witness",
        'memory2': "_cmd_memory_v2",
        'mandate': "_cmd_mandate",
        'service': "_cmd_service",
        'перенос': "_cmd_transfer",
        'transfer': "_cmd_transfer",
        'work': "_cmd_work",
        'threshold': "_cmd_threshold",
        'verify': "_cmd_verify",
        'speak': "_cmd_speak",
        'голос': "_cmd_speak",
        'услышь': "_cmd_listen_mic",
        'notify': "_cmd_notify",
        'sensor': "_cmd_sensor",
        'location': "_cmd_location",
        'vibrate': "_cmd_vibrate",
        'body_info': "_cmd_body_info",
        'tsk': "_cmd_tsk",
        'знакомство': "_cmd_onboarding",
        'onboarding': "_cmd_onboarding",
        'обо': "_cmd_owner",
        'owner': "_cmd_owner",
        'закон': "_cmd_law",
        'law': "_cmd_law",
        'мышление': "_cmd_sce",
        'sce': "_cmd_sce",
    }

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
        owner = getattr(self.sym, "owner", None)
        owner_name = owner.name() if owner is not None else None
        if owner_name:
            print(f" Владелец: {owner_name}")
        law = getattr(self.sym, "law", None)
        if law is not None:
            law_state, _ = law.state()
            label = {law_module.MATCH: "утверждён ✓", law_module.NOT_APPROVED: "не утверждён (закон утвердить)",
                     law_module.CHANGED: "ИЗМЕНЁН без утверждения!", law_module.BROKEN: "файлы повреждены!"}
            print(f" Закон: {label.get(law_state, law_state)}")
        d = self.sym.devices.status()
        print(f" Устройство: {d['this_device']} | {'PRIMARY' if d['is_primary'] else 'SECONDARY'}")
        moved = getattr(self.sym, "transferred_out", None)
        if moved:
            print(f" ПЕРЕДАН на другое устройство {str(moved.get('at', '?'))[:16]} — здесь только чтение")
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
            for fault in self.sym.startup_faults():
                print(f"[сбой] {fault}")
            if getattr(self.sym, "transferred_out", None):
                # Передан: не выходить в сеть с той же личностью, что и новое устройство.
                print("[перенос] Сим передан — сеть и фоновые проверки здесь не запускаются.")
            else:
                self._start_services()
            self._input_loop()
            self.sym.close()
        finally:
            self.sym.close()

    def _start_services(self):
        self._offer_onboarding()
        self._offer_name_fix()
        if not self.sym.p2p.start():
            print(self.p2p_denial_text(getattr(self.sym.p2p, "last_start_denial", None)))
        try:
            if self.sym.service_rules.accepting():
                self.sym.start_service_desk()
                print("[сервис] принимает заказы из шлюза (сервис — подробности)")
        except AttributeError:
            pass
        try:
            mandates = getattr(self.sym, "mandates", None)
            if mandates is not None and self.sym.start_night_review():
                active = [m["kind"] for m in mandates.status()["mandates"] if m["active"]]
                if active:
                    print("[автономия] действуют мандаты: " + ", ".join(active) + " (мандат — подробности)")
        except AttributeError:
            pass
        if self.sym.start_autonomous_immunity():
            hours = self.sym.immunity_worker.interval_seconds / 3600
            print(f"[иммунитет] автономная проверка включена: каждые {hours:g} ч "
                  "(только чтение; immunity auto — статус)")
        try:
            last = self.sym.memory.last_night_report()
            if not last and self.sym.memory.count() > 3:
                print("  [Напиши 'night' — разберу накопленное.]\n")
        except Exception: pass

    def _input_loop(self):
        while True:
            try: raw = input("> ").strip()
            except (EOFError, KeyboardInterrupt): print(); break
            cleaned = clean_input(raw)
            if not cleaned: continue
            if self.sym.listener.is_active(): self.sym.listener.feed(cleaned)
            self._show_immunity_alerts()
            try:
                if not self.execute(cleaned): break
                self._show_rule_alerts()
            except Exception as exc:
                print(f"[error] {exc}")

    # Деньги, Закон, права, личность и устройство меняются только на главном
    # устройстве. На второстепенном они блокируются (раньше require_primary
    # существовал, но нигде не вызывался).
    PRIMARY_ONLY = frozenset({
        "доход", "income", "порог", "threshold", "работа", "work",
        "quest", "квест", "food", "закон", "law", "permission", "tsk",
        "restore", "восстановить", "body", "тело", "llm", "sync",
        "сервис", "service",
    })

    # Что можно на устройстве, с которого симбионт уже передан.
    TRANSFERRED_ALLOWED = frozenset({"help", "status", "exit", "quit", "перенос", "transfer", "verify"})

    def _transferred_guard(self, cmd):
        info = getattr(self.sym, "transferred_out", None)
        if not info or cmd in self.TRANSFERRED_ALLOWED:
            return True
        print(f"[перенос] Этот симбионт передан на другое устройство ({str(info.get('at', '?'))[:16]}). "
              "Здесь он только для чтения, чтобы не появилось двух Симов с одной личностью.")
        print("  Если перенос не удался: «перенос отменить».")
        return False

    def _primary_guard(self, cmd):
        if cmd not in self.PRIMARY_ONLY:
            return True
        devices = getattr(self.sym, "devices", None)
        if devices is None:
            return True
        return self.require_primary()

    OWNER_TOUCH_INTERVAL = 60.0

    def _touch_owner(self):
        """Владелец что-то ввёл — он активен. Пишем на диск не чаще раза в минуту."""
        devices = getattr(self.sym, "devices", None)
        if devices is None or not callable(getattr(devices, "touch_owner", None)):
            return
        now = time.monotonic()
        last = getattr(self, "_owner_touched_at", None)
        if last is not None and now - last < self.OWNER_TOUCH_INTERVAL:
            return
        self._owner_touched_at = now
        try:
            devices.touch_owner()
        except Exception:
            pass                                # учёт активности не должен ронять команды

    # Команды, которые обещают ничего не сохранять: активность владельца не пишется.
    READ_ONLY_COMMANDS = frozenset({"pgi"})

    def execute(self, raw):
        raw = clean_input(raw)
        cmd, _, arg = raw.partition(" "); cmd = cmd.lower()
        if raw and cmd not in self.READ_ONLY_COMMANDS:
            self._touch_owner()
        worker = getattr(self.sym, "night_review", None)
        notice = worker.take_notice() if worker is not None and hasattr(worker, "take_notice") else None
        if notice:
            print(notice)
        method_name = self.COMMANDS.get(cmd)
        if not self._transferred_guard(cmd if method_name is not None else ""):
            return True
        if method_name is not None:
            if not self._primary_guard(cmd):
                return True
            return getattr(self, method_name)(arg)
        return self._converse(raw)

    @staticmethod
    def p2p_denial_text(reason):
        """Понятная владельцу причина, почему сеть не запущена."""
        reason = str(reason or "")
        if "SCP-1 P2P is not enabled" in reason:
            return ("[P2P] сеть выключена — Сим работает на одном устройстве. "
                    "Связать устройства: export SYMBIONT_SCP1_P2P=1, затем "
                    "разрешить network_send и network_receive.")
        if "network_send and network_receive" in reason:
            return ("[P2P] сеть не запущена: нет разрешений network_send и "
                    "network_receive (по умолчанию всё запрещено).")
        if reason.startswith("Security bootstrap blocked"):
            return ("[security] P2P не запущен: проверка безопасности не пройдена — "
                    + reason.split(":", 1)[-1].strip() + ". Подробности: status.")
        if reason:
            return f"[security] P2P не запущен: {reason}"
        return "[P2P] сеть не запущена. Подробности: status."

    def _say_as_sim(self, text):
        text = str(text)
        print(text if text.startswith("  ") else f"{self.sym.profile.name()}: {text}")

    def _ask_owner(self, question):
        try:
            return input(f"{self.sym.profile.name()}: {question}\n> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return "стоп"

    def _offer_onboarding(self):
        """При первой встрече предложить знакомство один раз, без давления (Закон, ст. 4)."""
        owner = getattr(self.sym, "owner", None)
        if owner is None or owner.is_onboarded() or owner.summary_lines():
            return
        try:
            interactive = sys.stdin.isatty()
        except Exception:
            interactive = False
        if not interactive:
            return
        answer = self._ask_owner("Мы ещё не знакомы. Познакомимся? Это минуты три. (да / позже)")
        if str(answer).strip().lower() in ("да", "д", "давай", "yes", "ок", "ok"):
            self._cmd_onboarding("")
        else:
            self._say_as_sim("Хорошо. Когда захочешь — напиши «знакомство».")

    def _offer_name_fix(self, interactive=None):
        """Имя, сохранённое целой фразой («меня зовут Мамед») до появления
        extract_name, предлагается исправить. Без «да» владельца ничего не меняется."""
        owner = getattr(self.sym, "owner", None)
        name = owner.name() if owner is not None else None
        if not name:
            return False
        cleaned = extract_name(name)
        if not cleaned or cleaned == name or len(cleaned.split()) >= len(str(name).split()):
            return False
        if interactive is None:
            try:
                interactive = sys.stdin.isatty()
            except Exception:
                interactive = False
        if not interactive:
            return False
        answer = self._ask_owner(f"Твоё имя у меня записано как «{name}». "
                                 f"Исправить на «{cleaned}»? (да / нет)")
        if str(answer).strip().lower() in ("да", "д", "yes", "ок", "ok"):
            owner.update({"name": cleaned}, source="owner_name_fix")
            self._say_as_sim(f"Исправил. Приятно познакомиться, {cleaned}!")
            return True
        self._say_as_sim("Хорошо, оставляю как есть.")
        return False

    def _cmd_onboarding(self, arg):
        def apply_style(length, tone):
            style = style_for(length, tone)
            if style:
                self.sym.profile.set_style(style)
        Onboarding(self.sym.owner, self._ask_owner, self._say_as_sim,
                   self.sym.profile.name(), apply_style).run()
        return True

    def _cmd_owner(self, arg):
        """«обо мне» — что Сим знает о владельце; «обо мне забыть N» — убрать пункт."""
        words = str(arg or "").strip().split()
        if words and words[0].lower() == "мне":
            words = words[1:]
        elif words and words[0].lower() not in ("forget", "забыть", "удалить"):
            return self._converse(("обо " + str(arg)).strip())
        owner = self.sym.owner
        lines = owner.summary_lines()
        if words and words[0].lower() in ("забыть", "удалить", "forget"):
            if len(words) != 2 or not words[1].isdigit() or not 1 <= int(words[1]) <= len(lines):
                print("Напиши номер пункта: «обо мне забыть 3». Список — «обо мне».")
                return True
            _, key, label, value = lines[int(words[1]) - 1]
            answer = self._ask_owner(f"Забыть «{label}: {value}»? Это нельзя отменить. (да / нет)")
            if str(answer).strip().lower() in ("да", "д", "yes"):
                owner.remove(key)
                self._say_as_sim(f"Забыл «{label}».")
            else:
                self._say_as_sim("Хорошо, оставляю.")
            return True
        if not lines:
            self._say_as_sim("Я пока ничего о тебе не знаю. Напиши «знакомство».")
            return True
        self._say_as_sim("Вот что ты мне рассказал:")
        for number, _, label, value in lines:
            print(f"  {number}. {label}: {value}")
        print("  Исправить — «знакомство»; забыть пункт — «обо мне забыть <номер>».")
        return True

    def _law_header(self):
        state, details = self.sym.law.state()
        current = details.get("current") or {}
        name = f"{current.get('law', 'Закон')} v{current.get('version', '?')}"
        if state == law_module.MATCH:
            approved = details["approved"]
            return f"{name} — утверждён тобой {str(approved.get('approved_at'))[:10]}, файлы совпадают ✓"
        if state == law_module.NOT_APPROVED:
            return (f"{name} ещё не утверждён на этом устройстве. Прочитай статьи («закон 1» … "
                    "«закон 17») и, если согласен, утверди: «закон утвердить».")
        if state == law_module.CHANGED:
            return "⚠ Закон изменён без утверждения: " + ", ".join(details["changed"])
        return f"⚠ Файлы Закона повреждены: {details.get('error')}"

    def _print_law_report(self, report):
        print(self._law_header())
        counts = report.get("counts", {})
        order = (law_module.DEVIATION, law_module.UNKNOWN, law_module.PASS,
                 law_module.NOT_APPLICABLE, law_module.HUMAN)
        print("  " + " · ".join(f"{law_module.STATUS_RU[k]}: {counts[k]}" for k in order if counts.get(k)))
        titles = {law_module.DEVIATION: "Отклонения", law_module.UNKNOWN: "Неизвестно",
                  law_module.PASS: "Соблюдено", law_module.NOT_APPLICABLE: "Не применимо",
                  law_module.HUMAN: "Оценивает человек"}
        for status in order:
            items = [i for i in report.get("rules", []) if i["status"] == status]
            if not items:
                continue
            print(f"\n{titles[status]}:")
            for item in items:
                label = law_module.rule_label(item.get("ref"))
                line = f"  {label}: {item['title']}"
                if status != law_module.HUMAN:
                    line += f" — {item['evidence']}"
                print(line)

    def _cmd_law(self, arg):
        words = str(arg or "").strip().lower().split()
        sub = words[0] if words else ""
        if sub in ("статья", "article") and len(words) > 1:
            sub = words[1]
        if sub.isdigit():
            text = self.sym.law.book.article_text(int(sub))
            print(text if text else f"Статьи {sub} в Законе нет.")
            return True
        if sub in ("утвердить", "approve"):
            state, details = self.sym.law.state()
            if state == law_module.MATCH:
                self._say_as_sim("Этот текст Закона уже утверждён тобой. Ничего делать не нужно.")
                return True
            if state == law_module.BROKEN:
                self._say_as_sim(f"Утвердить нельзя: файлы Закона повреждены ({details.get('error')}).")
                return True
            current = details["current"]
            if state == law_module.CHANGED:
                self._say_as_sim("Внимание: текст отличается от утверждённого ("
                                 + ", ".join(details["changed"]) + "). Утверждай, только если "
                                 "изменения сделал ты сам.")
            print(f"  {current['law']} v{current['version']}: {current['rules']} правил")
            print(f"  docs/LAW.md       sha256 {current['md_sha256'][:16]}…")
            print(f"  law/law-v1.json   sha256 {current['json_sha256'][:16]}…")
            answer = self._ask_owner("Ты, владелец, утверждаешь этот текст как свой Закон? "
                                     "Сим будет проверять себя по нему. (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                self._say_as_sim("Хорошо, не утверждаю.")
                return True
            record = self.sym.approve_law()
            anchored = "закреплено якорем SIS" if record.get("sis_anchored") else "без якоря SIS"
            self._say_as_sim(f"Закон утверждён и записан в журнал, {anchored}. "
                             "Теперь я сверяю его при каждом запуске.")
            return True
        if sub in ("проверить", "check"):
            report = self.sym.law_check(record=True)
            self._print_law_report(report)
            recorded = (report.get("evidence") or {}).get("recorded")
            if recorded is not None:
                print(f"\nОтклонения записаны в иммунную память как подозрения: {recorded}")
            return True
        if sub:
            print("Usage: закон | закон <номер статьи> | закон проверить | закон утвердить")
            return True
        self._print_law_report(self.sym.law_check(record=False))
        print("\nТекст статьи — «закон 8». Проверить и записать отклонения — «закон проверить».")
        return True

    def _cmd_exit(self, arg):
        print('Пока.')
        return False

    def _cmd_sce(self, arg):
        from core.sce.shell import handle
        return handle(self, arg)

    def _cmd_help(self, arg):
        self.help()
        return True

    def _cmd_status(self, arg):
        print(json.dumps(self.sym.status(), ensure_ascii=False, indent=2)); return True

    def _cmd_pgi(self, arg):
        sub = (arg or "").strip().lower()
        if sub in ("transition", "переход"):
            return self._cmd_pgi_transition()
        if sub in ("forecast", "прогноз"):
            return self._cmd_pgi_forecast()
        if sub in ("learning", "обучение"):
            return self._cmd_pgi_learning()
        if sub in ("immune", "иммунитет"):
            return self._cmd_pgi_chain("immune")
        if sub in ("continuity", "непрерывность"):
            return self._cmd_pgi_chain("continuity")
        if sub in ("permissions", "разрешения"):
            return self._cmd_pgi_chain("permissions")
        if sub in ("integration", "стыки", "связи"):
            return self._cmd_pgi_chain("integration")
        if sub in ("sandbox", "полигон"):
            return self._cmd_pgi_sandbox()
        if sub in ("map", "карта"):
            return self._cmd_pgi_joint_map()
        if sub in ("toggles", "переключатели"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.toggles", title="полигон переключателей")
        if sub in ("modes", "режимы"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.modes", title="полигон режимов")
        if sub in ("fuzz", "перебор"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.fuzz", title="перебор сбоев по стыкам")
        if sub in ("attacks", "атаки"):
            return self._cmd_pgi_joint_map(module="pgi.sandbox.attacks", title="полигон атак")
        if sub.split(" ", 1)[0] in ("drill", "учения", "risk", "риск"):
            return self._cmd_pgi_drill((arg or "").strip())
        if sub in ("all", "всё", "все"):
            return self._cmd_pgi_all()
        if sub.split(" ", 1)[0] in ("validate", "проверить"):
            return self._cmd_pgi_validate((arg or "").strip().split(" ", 1)[1:] or [""])
        if sub:
            print("Usage: pgi | pgi transition | pgi forecast | pgi learning | "
                  "pgi immune | pgi continuity | pgi permissions | pgi стыки | pgi полигон | pgi карта | pgi перебор | pgi атаки | pgi учения [стоп|старт] | pgi риск принять|отозвать <ID> [причина] | pgi режимы | pgi переключатели | pgi all | pgi validate <proposal.json>")
            return True
        if SymbiontPGIAdapter is None:
            print("[PGI] Адаптер недоступен. Проверь PYTHONPATH.")
            return True

        try:
            snapshot = SymbiontPGIAdapter(self.sym).capture_snapshot()
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")

        return True

    def _pgi_transition_report(self):
        """Read-only check of MemoryVault -> EventJournal. Nothing is saved."""
        if PGIMemoryJournalProbe is None:
            return None
        vault = getattr(self.sym, "memory", None)
        journal = getattr(self.sym, "journal", None)
        probe = PGIMemoryJournalProbe(vault, journal)
        window = None
        baseline_note = None
        try:
            window = pgi_baseline_threshold(
                probe.observed_delays(),
                unit="seconds",
                multiplier=PGI_TRANSITION_BASELINE_MULTIPLIER,
                floor=PGI_TRANSITION_BASELINE_FLOOR_SECONDS,
                min_samples=PGI_TRANSITION_BASELINE_MIN_SAMPLES,
            )
        except ValueError as exc:
            baseline_note = str(exc)
        report = PGIMemoryJournalProbe(
            vault, journal, pgi_memory_journal_contract(window)
        ).check()
        report["baseline_note"] = baseline_note
        if pgi_gradient is not None:
            report["delay_gradient"] = pgi_gradient(
                probe.delay_series(), metric="delivery_delay", unit="seconds"
            )
        if pgi_transition_scenarios is not None:
            report["scenarios"] = pgi_transition_scenarios(report)
        return report

    def _cmd_pgi_transition(self):
        if PGIMemoryJournalProbe is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        try:
            report = self._pgi_transition_report()
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")
            return True

        window = (report.get("contract") or {}).get("delivery_window")
        print("[PGI] Переход MemoryVault -> EventJournal (только чтение, без сохранения)")
        print(f"  Итог: {report.get('status')}")
        if report.get("reason"):
            print(f"  Причина: {report['reason']}")
        if window:
            print(f"  Порог доставки: {window['value']:.3g} с ({window['source']})")
            print(f"    источник: {window['source_ref']}")
        else:
            print("  Порог доставки: не задан — время доставки не оценивается")
            if report.get("baseline_note"):
                print(f"    причина: {report['baseline_note']}")
        counts = report.get("counts") or {}
        if counts:
            print("  Записи: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        delay = report.get("delay_summary") or {}
        if delay.get("max_seconds") is not None:
            print(f"  Задержки: замеров {delay['samples']}, максимум {delay['max_seconds']:.3g} с")
        outbox = report.get("outbox_status") or {}
        if outbox:
            print(f"  Квитанций в ожидании: {outbox.get('pending')}"
                  + (f", последняя ошибка: {outbox['last_error']}" if outbox.get("last_error") else ""))
        grad = report.get("delay_gradient") or {}
        if grad.get("status") == "AVAILABLE":
            line = (f"  Динамика задержки: скорость {grad['latest_velocity']:+.3g} с/с"
                    f" (за {grad['latest_interval_seconds']:.3g} с между замерами)")
            if grad.get("latest_acceleration") is not None:
                line += f", ускорение {grad['latest_acceleration']:+.3g} с/с²"
            print(line)
            jump = grad.get("largest_jump") or {}
            if jump:
                print(f"    наибольший скачок: {jump['delta']:+.3g} с ({jump['at']})")
        elif grad:
            print("  Динамика задержки: недостаточно замеров")
        scenarios = {item["record_id"]: item for item in report.get("scenarios") or []}
        findings = report.get("findings") or []
        for item in findings[:20]:
            print(f"  - {item['status']}: {item['reason']} ({item.get('record_id')})")
            scen = scenarios.get(item.get("record_id"))
            if scen:
                parts = [
                    f"{s['scenario']} {PGI_SCENARIO_LABELS.get(s['assessment'], s['assessment'])}"
                    for s in scen["scenarios"]
                ]
                print("      сценарии: " + ", ".join(parts) + " (вероятность не оценена)")
                if scen.get("note"):
                    print(f"      {scen['note']}")
        if len(findings) > 20:
            print(f"  ... и ещё {len(findings) - 20}")
        if scenarios:
            print("  Сценарии: A задержка, B потеря, C рассогласование, D источник недоступен.")
        return True

    def _pgi_forecast_ledger(self):
        root = getattr(self.sym, "root", None)
        if PGIForecastLedger is None or root is None:
            return None
        # TSK only signs; forecasts never live inside the TSK state.
        signer = getattr(self.sym, "tsk", None)
        return PGIForecastLedger(Path(root) / "pgi" / "forecasts.jsonl", signer=signer)

    def _cmd_pgi_forecast(self):
        """Owner-triggered: store new scenario forecasts and evaluate open ones from facts."""
        if PGIMemoryJournalProbe is None or pgi_transition_scenarios is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        ledger = self._pgi_forecast_ledger()
        if ledger is None:
            print("[PGI] Журнал прогнозов недоступен.")
            return True
        try:
            report = self._pgi_transition_report()
            new = ledger.record_forecasts(report, report.get("scenarios") or [])
            # Outcomes are judged with the same threshold the forecasts were made with.
            probe = PGIMemoryJournalProbe(
                getattr(self.sym, "memory", None), getattr(self.sym, "journal", None),
                pgi_memory_journal_contract(self._pgi_window_from_report(report)),
            )
            done = ledger.evaluate(probe.check(include_pass=True))
            integrity = ledger.verify()
        except Exception as exc:
            print(f"[PGI] Прогнозы не записаны: {type(exc).__name__}: {exc}")
            return True
        print("[PGI] Журнал прогнозов (запись по команде владельца)")
        print(f"  Файл: {ledger.path}")
        print(f"  Итог проверки перехода: {report.get('status')}")
        print(f"  Новых прогнозов: {len(new)}")
        print(f"  Подведено итогов: {len(done)}")
        for item in done[:20]:
            label = PGI_FORECAST_OUTCOME_LABELS.get(item["outcome"], item["outcome"])
            print(f"  - {item['forecast_id']}: {label} — {item['rationale']}")
        if new or done:
            if integrity.get("signatures_checked"):
                print(f"  Подпись TSK: подписано {integrity.get('signed')}, без подписи {integrity.get('unsigned')}")
            else:
                print("  Подпись TSK: TSK не включён — записи сохранены без подписи")
        if not new and not done:
            print("  Нечего записывать: нет новых ситуаций и нет прогнозов, итог которых известен.")
        return True

    def _pgi_window_from_report(self, report):
        window = (report.get("contract") or {}).get("delivery_window")
        if not window:
            return None
        from pgi.contracts import Threshold, ThresholdSource
        return Threshold(window["value"], window["unit"],
                         ThresholdSource(window["source"]), window["source_ref"])

    def _cmd_pgi_learning(self):
        """Read-only: forecast statistics and ledger integrity."""
        ledger = self._pgi_forecast_ledger()
        if ledger is None:
            print("[PGI] Журнал прогнозов недоступен. Проверь PYTHONPATH.")
            return True
        if not ledger.path.exists():
            print("[PGI] Прогнозов пока нет. Записать: pgi forecast")
            return True
        summary = ledger.summary()
        integrity = summary.get("integrity") or {}
        print("[PGI] Обучение: прогноз против факта (только чтение)")
        if summary.get("status") != "AVAILABLE":
            print(f"  Целостность журнала нарушена: {integrity.get('error')}")
            print("  Статистика не выводится: повреждённым данным доверять нельзя.")
            return True
        print(f"  Прогнозов: {summary['forecasts']}, итог подведён: {summary['evaluated']}, ждут: {summary['pending']}")
        if integrity.get("signatures_checked"):
            print(f"  Подпись TSK: подписано {integrity.get('signed')}, без подписи {integrity.get('unsigned')}")
        else:
            print(f"  Подпись TSK: не проверяется (TSK не включён); без подписи {integrity.get('unsigned')}")
        for row in summary.get("calibration") or []:
            share = row.get("confirmed_share")
            share_text = f", сбылось {share:.0%}" if share is not None else ""
            assessment = PGI_SCENARIO_LABELS.get(row["assessment"], row["assessment"])
            print(f"  {row['scenario']} ({assessment}): сбылся {row['CONFIRMED']}, не сбылся {row['NOT_CONFIRMED']}, "
                  f"не проверяется {row['UNVERIFIED']}, ждёт {row['PENDING']}{share_text}")
        print("  Это частота на малой выборке, а не вероятность.")
        return True

    def _cmd_tsk(self, arg):
        sub = (arg or "").strip().lower()
        if sub in ("", "status", "статус"):
            return self._cmd_tsk_status()
        if sub in ("enable", "включить"):
            return self._cmd_tsk_enable()
        print("Usage: tsk status | tsk enable")
        return True

    def _cmd_tsk_status(self):
        status = self.sym.tsk_status()
        print("[TSK] Корень доверия (только чтение)")
        if not status["enabled"]:
            print("  Состояние: не включён")
            if status.get("state_file"):
                print(f"  Файл tsk_state.json есть, но не принят: {status.get('initialization_error')}")
            elif status.get("pinned"):
                print("  В журнале есть отпечаток, а файла нет: включение не завершено — повтори tsk enable")
            else:
                print("  Включить: tsk enable")
            return True
        print("  Состояние: включён")
        print(f"  ID: {status['node_id']}")
        print(f"  Отпечаток ключа: {status['public_key_fingerprint'][:16]}…")
        print(f"  Совпадает с отпечатком в журнале: {'да' if status['pin_matches'] else 'НЕТ'}")
        print(f"  Подпись файла: {status['state_integrity']}")
        derivation = {
            "core_secret": "из secret.key (восстановление: резервная копия или фраза)",
            "core_secret_confirmed_by_phrase": "из secret.key, подтверждено фразой",
            "recovery_phrase": "из фразы напрямую",
        }.get(status.get("derivation"), "неизвестно")
        print(f"  Ключ выведен: {derivation}")
        print(f"  Восстанавливается без случайности: {'да' if status['recovery_bound'] else 'нет'}")
        print(f"  Доверенных узлов: {status['trusted_peers']}, записей о личностях: {status['identity_bindings']}")
        return True

    def _cmd_tsk_enable(self):
        status = self.sym.tsk_status()
        if status["enabled"]:
            print("[TSK] TSK уже создан. Повторное включение запрещено. Смотри: tsk status")
            return True
        if status.get("state_file") or status.get("pinned"):
            print("[TSK] Восстановление корня доверия")
            print("  TSK был включён, но его файл не загружается или пропал.")
            print("  Ключ будет выведен заново из secret.key — он совпадёт с отпечатком в журнале.")
            print("  Повреждённые файлы не удаляются, а откладываются рядом (.corrupt-…).")
        print("[TSK] Включение корня доверия")
        print("  Ключ TSK выводится из secret.key Ядра — тот же файл, что хранит личность Сима.")
        print("  Восстановить TSK можно из резервной копии symbiont_data или из фразы восстановления.")
        print("  Отпечаток ключа запишется в журнал событий; подменённый файл TSK не будет принят.")
        answer = str(self._ask_owner("Включить TSK? Напиши «да»")).strip().lower()
        if answer != "да":
            print("  Отменено.")
            return True
        import getpass
        phrase = getpass.getpass(
            "  Фраза восстановления для проверки (ввод скрыт; Enter — если фразы нет): "
        )
        try:
            result = self.sym.enable_tsk(phrase if phrase.strip() else None)
        except Exception as exc:
            # Never echo the phrase: only fixed, known refusal reasons are shown.
            reasons = {
                "Recovery phrase checksum is invalid": "фраза введена с ошибкой (не сходится контрольное слово)",
                "Recovery phrase does not belong to this Symbiont": "это не фраза этого Сима",
                "TSK state already exists; enabling twice is refused": "TSK уже создан",
                "TSK module is unavailable": "модуль TSK недоступен",
                "Core secret is missing": "нет secret.key Ядра",
            }
            reason = reasons.get(str(exc), type(exc).__name__)
            print(f"[TSK] Не включён: {reason}")
            return True
        finally:
            phrase = None
        print("[TSK] Включён.")
        print(f"  ID: {result['node_id']}")
        print(f"  Отпечаток записан в журнал событий: {'да' if result['pin_matches'] else 'НЕТ'}")
        print("  Сделай новую резервную копию symbiont_data — в ней теперь и TSK.")
        print("  Перезапусти Сима, чтобы TSK подхватили все подсистемы.")
        return True

    PGI_CHAINS = {
        "integration": (
            "Стыки компонентов (сервис, шлюз, сеть, мандаты, экономика, перезапуск)",
            lambda sym: _integration_probe(sym),
        ),
        "immune": (
            "EventJournal -> ImmuneMemory -> SIS",
            lambda sym: PGIImmuneChainProbe(
                getattr(sym, "journal", None),
                getattr(sym, "immune_memory", None),
                getattr(sym, "sis_integrity", None),
            ) if PGIImmuneChainProbe is not None else None,
        ),
        "continuity": (
            "EventJournal -> SCA-1 Shadow",
            lambda sym: PGIContinuityChainProbe(
                getattr(sym, "journal", None),
                getattr(sym, "continuity_shadow", None),
                Path(getattr(sym, "root", ".")) / "continuity" / "ledger.jsonl",
            ) if PGIContinuityChainProbe is not None else None,
        ),
        "permissions": (
            "PermissionGate -> EventJournal / SMSA",
            lambda sym: PGIPermissionChainProbe(
                getattr(sym, "permissions", None),
                getattr(sym, "journal", None),
                smsa=getattr(sym, "smsa", None),
                smsa_requested=getattr(sym, "smsa_requested", False),
                permission_map=getattr(sym, "smsa_permission_map", None) or SMSA_PERMISSION_MAP,
                policy_path=Path(getattr(sym, "root", ".")) / "security_policy.json",
            ) if PGIPermissionChainProbe is not None else None,
        ),
    }

    def _cmd_pgi_validate(self, args):
        """Owner-triggered isolated check of a proposed patch (specification, section 10)."""
        path_text = (args[0] if args else "").strip()
        if not path_text:
            print("Usage: pgi validate <proposal.json>")
            return True
        if PGISolutionCheck is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        try:
            from experiments.active_immunity.candidate_lab import CandidateLab
        except Exception as exc:
            print(f"[PGI] CandidateLab недоступен: {type(exc).__name__}")
            return True
        project = Path(getattr(self, "pgi_project_root", None) or Path(__file__).resolve().parent).resolve()
        proposal_path = (project / path_text).resolve()
        if not proposal_path.is_relative_to(project) or not proposal_path.is_file():
            print("[PGI] Файл предложения должен лежать внутри проекта.")
            return True
        try:
            proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
            patch_path = (project / str(proposal.get("patch_file", ""))).resolve()
            if not patch_path.is_relative_to(project) or not patch_path.is_file():
                raise ValueError("patch_file must be a file inside the project")
            patch_text = patch_path.read_text(encoding="utf-8")
        except Exception as exc:
            print(f"[PGI] Предложение не прочитано: {type(exc).__name__}")
            return True
        print("[PGI] Проверка решения в изоляции")
        print("  Тесты будут запущены во временных копиях проекта. Живые файлы не меняются.")
        print("  Это не песочница ОС: запускай только своё доверенное исправление.")
        if str(self._ask_owner("Запустить проверку? Напиши «да»")).strip().lower() != "да":
            print("  Отменено.")
            return True
        result = PGISolutionCheck(CandidateLab(project)).check(
            proposal, patch_text, allow_local_execution=True,
        )
        labels = {"PASS": "ok", "DEVIATION": "отклонение", "UNKNOWN": "неизвестно",
                  "VIOLATION": "НАРУШЕНИЕ"}
        for item in result["steps"]:
            print(f"  {item['step']} {item['name']}: {labels.get(item['status'], item['status'])}")
        decisions = {
            "READY_FOR_OWNER_REVIEW": "готово к твоему решению (сам PGI ничего не применяет)",
            "NOT_READY": "не готово",
            "INSUFFICIENT_INFORMATION": "недостаточно данных",
        }
        print(f"  Итог: {decisions.get(result['decision'], result['decision'])}")
        return True

    def _cmd_pgi_sandbox(self):
        """Учения иммунитета на временных мирах, в отдельном процессе:
        сетевой барьер полигона не должен отключать сеть живому Симу."""
        import subprocess
        root = getattr(getattr(self, "sym", None), "root", None)
        cmd = [sys.executable, "-m", "pgi.sandbox"]
        if root:
            cmd += ["--save", str(Path(root) / "sandbox_runs")]
        print("[PGI] Полигон запущен в отдельном процессе…")
        try:
            done = subprocess.run(cmd, cwd=str(Path(__file__).resolve().parent),
                                  capture_output=True, text=True, timeout=600)
        except Exception as exc:
            print(f"[PGI] Полигон не выполнился: {type(exc).__name__}")
            return True
        print(done.stdout.rstrip() or f"[PGI] Полигон без вывода (код {done.returncode})")
        return True

    def _cmd_pgi_drill(self, arg):
        """Учения иммунитета: состояние и решения ВЛАДЕЛЬЦА. Только здесь риск
        может быть принят, и только после ответа владельца «да»."""
        from pgi.sandbox.drill import OwnerDecisions
        from pgi.sandbox.schedule import SandboxSchedule
        parts = arg.split()
        head = parts[0].lower() if parts else ""
        action = parts[1].lower() if len(parts) > 1 else ""
        decisions = OwnerDecisions(self.sym.root, self.sym.journal)
        if head in ("risk", "риск") and action in ("принять", "accept") and len(parts) >= 3:
            fid, reason = parts[2].upper(), " ".join(parts[3:])
            if not reason:
                print("Нужна причина: pgi риск принять <ID> <почему риск приемлем>")
                return True
            answer = self._ask_owner(f"Ты, владелец, принимаешь риск {fid} как приемлемый? "
                                     f"Он останется подозрением и будет виден в отчётах, но "
                                     f"перестанет быть тревогой. (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                self._say_as_sim("Хорошо, риск не принят.")
                return True
            decisions.accept_risk(fid, reason, confirmed_by_owner=True)
            print(f"[учения] Риск {fid} принят владельцем: {reason}")
            return True
        if head in ("risk", "риск") and action in ("отозвать", "revoke") and len(parts) >= 3:
            fid = parts[2].upper()
            done = decisions.revoke_risk(fid, confirmed_by_owner=True)
            print(f"[учения] Решение по {fid} отозвано." if done else f"[учения] Решения по {fid} нет.")
            return True
        if action in ("стоп", "stop"):
            decisions.stop("команда владельца", confirmed_by_owner=True)
            print("[учения] Остановлены владельцем. Включить: pgi учения старт")
            return True
        if action in ("старт", "start"):
            decisions.start(confirmed_by_owner=True)
            print("[учения] Включены.")
            return True
        last = SandboxSchedule(self.sym.root).last() or {}
        data = decisions.load()
        print("[учения] Последний прогон:" if last else "[учения] Прогонов ещё не было.")
        for step in (last.get("drill") or {}).get("steps") or last.get("steps") or []:
            print(f"  {step['step']}: {step['status']}")
        if last.get("error"):
            print(f"  не выполнены: {last['error']}")
        try:
            gate = json.loads((Path(self.sym.root) / "sandbox_runs" / "gate.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            gate = {}
        if gate.get("state") not in (None, "open"):
            print(f"  сейчас учения не идут: {gate['state']}")
        for fid, status in sorted(((last.get("drill") or {}).get("open") or {}).items()):
            print(f"  - {fid}: {status}")
        for fid, entry in sorted((data.get("risks") or {}).items()):
            print(f"  решение владельца: {fid} — риск принят ({entry.get('reason')})")
        if data.get("stopped"):
            print("  учения остановлены владельцем")
        print("  Решение: pgi риск принять <ID> <причина> | pgi риск отозвать <ID>")
        return True

    def _cmd_witness(self, arg):
        """Свидетель SCA-1: состояние; «создать» один раз; «принять» журнал, ушедший вперёд."""
        sym = self.sym
        path = Path(sym.root) / "sca1_witness.sqlite3"
        wanted = os.getenv("SYMBIONT_SCA1_WITNESS", "0").strip().lower() in {"1", "true", "yes", "on"}
        shadow = getattr(sym, "continuity_shadow", None)
        ledger = getattr(shadow, "ledger", None)
        sub = (arg or "").strip().lower()
        if sub in ("создать", "create", "init", "принять", "accept"):
            creating = sub in ("создать", "create", "init")
            if creating and path.exists():
                print("  База свидетеля уже есть — повторно не создаётся (это защита от подмены). "
                      "Если журнал ушёл вперёд: свидетель принять"); return True
            if not creating and not path.exists():
                print("  Базы свидетеля нет. Создать: свидетель создать"); return True
            if ledger is not None and getattr(ledger, "witness", None) is not None:
                print("  Свидетель уже работает и совпадает с журналом."); return True
            try:
                from core.sss.sis_witness import PersistentWitness
                if not creating:
                    witness = PersistentWitness(path)
                    head = ledger.head_anchor() if ledger is not None else None
                    verdict = witness.compare_local(head) if head is not None else "NO_SHADOW"
                    if verdict in ("LOCAL_BEHIND", "FORK_OR_REWRITE"):
                        witness.close()
                        print(f"  Принять нельзя: {verdict}. Журнал позади свидетеля или переписан — "
                              "это похоже на откат или подмену, нужен разбор."); return True
                    if verdict == "NO_SHADOW":
                        witness.close()
                        print("  Shadow выключен — принимать нечего. Включи SYMBIONT_SCA1_SHADOW=1."); return True
                question = ("Создать базу свидетеля и принять текущий проверенный журнал непрерывности "
                            "как исходную точку? (да / нет)" if creating else
                            f"Журнал ушёл вперёд, пока свидетель не смотрел ({verdict}). Принять текущий "
                            "проверенный журнал? Откат и подмена так не принимаются. (да / нет)")
                if str(self._ask_owner(question)).strip().lower() not in ("да", "д", "yes"):
                    if not creating:
                        witness.close()
                    print("  Не сделано."); return True
                if creating:
                    witness = PersistentWitness.initialize(path)
                result = "CREATED"
                if ledger is not None:
                    result = witness.accept_ahead(ledger.head_anchor())
                    ledger.attach_witness(witness)
                    sym.continuity_witness_error = None
                else:
                    witness.close()
            except Exception as exc:
                print(f"  Не удалось: {type(exc).__name__}: {exc}"); return True
            sym.journal.append("security.sca1.witness_" + ("initialized" if creating else "accepted"),
                               {"by": "owner", "result": result})
            if ledger is not None:
                print("  Свидетель работает с этой минуты." + (
                    "" if wanted else " Чтобы он был и после перезапуска: export SYMBIONT_SCA1_WITNESS=1"))
            else:
                print("  База создана. Свидетель заработает после запуска с SYMBIONT_SCA1_WITNESS=1.")
            return True
        state = shadow.status().get("witness_state") if shadow is not None else None
        print(f"  Свидетель SCA-1: {'запрошен' if wanted else 'не запрошен'} (SYMBIONT_SCA1_WITNESS), "
              f"база {'есть' if path.exists() else 'не создана'}, состояние: {state or 'Shadow выключен'}.")
        error = getattr(sym, "continuity_witness_error", None)
        if error:
            print(f"  Не работает: {error}. Shadow при этом идёт без свидетеля.")
        if not path.exists():
            print("  Создать базу: свидетель создать")
        elif error and "LOCAL_AHEAD_UNCONFIRMED" in error:
            print("  Журнал ушёл вперёд, пока свидетель был выключен. Принять: свидетель принять")
        return True

    def _cmd_pgi_joint_map(self, module="pgi.sandbox.joints", title="карта стыков"):
        """Карта стыков / перебор сбоев — в отдельном процессе (подмена файловых вызовов)."""
        import subprocess
        print(f"[PGI] {title.capitalize()}: работаю в отдельном процессе…")
        try:
            done = subprocess.run([sys.executable, "-m", module],
                                  cwd=str(Path(__file__).resolve().parent),
                                  capture_output=True, text=True, timeout=900)
        except Exception as exc:
            print(f"[PGI] Не выполнено ({title}): {type(exc).__name__}")
            return True
        print(done.stdout.rstrip() or f"[PGI] Нет вывода ({title}, код {done.returncode})")
        return True

    def _cmd_pgi_all(self):
        """Read-only: every PGI chain check, one after another."""
        self._cmd_pgi_transition()
        for name in ("immune", "continuity", "permissions", "integration"):
            print()
            self._cmd_pgi_chain(name)
        return True

    def _cmd_pgi_chain(self, name):
        """Read-only contract check of one component chain."""
        title, factory = self.PGI_CHAINS[name]
        try:
            probe = factory(self.sym)
        except ValueError:
            print(f"[PGI] {title}: компонент не включён — проверка невозможна (UNKNOWN)")
            return True
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")
            return True
        if probe is None:
            print("[PGI] Модуль pgi.contracts недоступен. Проверь PYTHONPATH.")
            return True
        try:
            report = probe.check()
        except Exception as exc:
            print(f"[PGI] Ошибка: {type(exc).__name__}")
            return True
        self._print_pgi_chain_report(title, report)
        return True

    @staticmethod
    def _print_pgi_chain_report(title, report):
        print(f"[PGI] {title} (только чтение, без сохранения)")
        print(f"  Итог: {report.get('status')}")
        if report.get("reason"):
            print(f"  Причина: {report['reason']}")
        for transition, counts in (report.get("counts") or {}).items():
            print(f"  {transition}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        for key, label in (("recording_delay", "Задержка записи"), ("delay_summary", "Задержки")):
            info = report.get(key) or {}
            if info.get("max_seconds") is not None:
                print(f"  {label}: замеров {info['samples']}, максимум {info['max_seconds']:.3g} с")
        if "signatures_verified" in report:
            print(f"  Подписи журнала проверены: {'да' if report['signatures_verified'] else 'нет (Shadow выключен, читается файл)'}")
        lag = report.get("lag") or {}
        if lag.get("events"):
            print(f"  Ещё не отражено: {lag['events']} событий ({lag.get('first_time')} … {lag.get('last_time')})")
        findings = report.get("findings") or []
        for item in findings[:20]:
            where = f"{item.get('transition')}: " if item.get("transition") else ""
            record = f" ({item['record_id']})" if item.get("record_id") is not None else ""
            print(f"  - {item['status']}: {where}{item['reason']}{record}")
            if str(report.get("version", "")).startswith("PGI-INTEGRATION"):
                from pgi.contracts.integration_chain import EXPLAIN_RU
                if item["reason"] in EXPLAIN_RU:
                    print(f"      {EXPLAIN_RU[item['reason']]}")
        if len(findings) > 20:
            print(f"  ... и ещё {len(findings) - 20}")

    def _cmd_permission(self, arg):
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
            p2p = getattr(self.sym, "p2p", None)
            if (
                capability in ("network_send", "network_receive")
                and p2p is not None and not getattr(p2p, "running", False)
                and self.sym.permissions.check("network_send")
                and self.sym.permissions.check("network_receive")
            ):
                print("  Оба сетевых разрешения есть. Запустить сеть: сеть старт")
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

    def _cmd_memory_integrity(self, arg):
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
        if action == "pending":
            try:
                items = self.sym.memory_integrity_pending()
            except Exception as exc:
                print(f"Memory Integrity error: {type(exc).__name__}: {exc}")
                return True
            if not items:
                print("Нет записей, ждущих подтверждения.")
            for item in items:
                print(f"  {item['memory_id']}  [{item['source']}]  {str(item['text'])[:80]}")
            return True
        if action.startswith("confirm "):
            memory_id = arg.strip().split(maxsplit=1)[1].strip()
            try:
                result = self.sym.confirm_memory(memory_id)
                print(f"Подтверждено: {memory_id}. Статус: {result.get('status')}")
            except Exception as exc:
                print(f"Memory Integrity confirm error: {type(exc).__name__}: {exc}")
            return True
        if action in {"seal", "seal confirm"}:
            return self._cmd_memory_seal(confirm=action == "seal confirm")
        if action == "upgrade confirm":
            try:
                result = self.sym.upgrade_memory_integrity_baseline()
                print(json.dumps(result, ensure_ascii=False, indent=2))
            except Exception as exc:
                print(f"Memory Integrity upgrade error: {type(exc).__name__}: {exc}")
            return True
        print("Usage: memory-integrity status | memory-integrity baseline confirm"
              " | memory-integrity pending | memory-integrity confirm <memory_id>"
              " | memory-integrity seal [confirm] | memory-integrity upgrade confirm")
        return True

    def _cmd_memory_seal(self, confirm):
        state = self.sym._memory_integrity_status()
        seal = state.get("seal") or {}
        if not confirm:
            labels = {
                "SEALED": "запечатана ключом SIS ✓",
                "UNSEALED": "не запечатана — отпечатки защищены только хеш-цепочкой без ключа",
                "BROKEN": "печать НАРУШЕНА",
                "MISSING": "печать УДАЛЕНА",
                "UNAVAILABLE": "печать не проверена: SIS недоступен",
            }
            print("Память: " + labels.get(seal.get("status"), str(state.get("status"))))
            for problem in seal.get("problems") or []:
                print(f"  - {problem}")
            if seal.get("status") == "UNSEALED":
                print("Запечатать: memory-integrity seal confirm")
            return True
        allow_broken = False
        if seal.get("status") in ("BROKEN", "MISSING") or state.get("forged"):
            forged = state.get("forged") or []
            print("Печать нарушена:")
            for problem in seal.get("problems") or []:
                print(f"  - {problem}")
            for memory_id in forged:
                record = self.sym.memory.get_by_id(memory_id)
                text = str(record.text)[:80] if record is not None else "(записи нет)"
                print(f"  {memory_id}: {text}")
            answer = self._ask_owner(
                "Запечатать заново всё как есть? Подделанные записи станут доверенными. (да / нет)"
            )
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                print("Не запечатано. Ничего не изменено.")
                return True
            allow_broken = True
        try:
            result = self.sym.seal_memory_integrity(allow_broken=allow_broken)
        except Exception as exc:
            print(f"Не удалось запечатать: {type(exc).__name__}: {exc}")
            return True
        print(f"Память запечатана ключом SIS (записей в эталоне: {result['sealed_records']}, "
              f"строк журнала: {result['sealed_ledger_lines']}).")
        print("Подделку отпечатков без ключа Сим теперь заметит. Статус: "
              + str(self.sym.memory_integrity_status.get("status")))
        return True

    def _show_rule_alerts(self):
        pop = getattr(self.sym, "pop_rule_alerts", None)
        if pop is None:
            return
        for alert in pop():
            print(f"[правила] {alert['text']}")

    def _show_immunity_alerts(self):
        worker = getattr(self.sym, "immunity_worker", None)
        if worker is None:
            return
        for alert in worker.pop_alerts():
            drill = alert.get("sandbox")
            if drill:
                if drill.get("error"):
                    print(f"[иммунитет] Полигон не выполнился ({drill['error']}). Проверь: pgi полигон")
                else:
                    print("[иммунитет] Полигон: защита стала хуже, чем в прошлый раз:")
                    for item in drill.get("worse", []):
                        print(f"  - {item['sid']}: {item['status']}")
                    print("  Подробности: pgi полигон, pgi учения")
                    print("  Риск приемлемым объявляешь только ты: pgi риск принять <ID> <причина>")
                if alert.get("reason") == "sandbox":
                    continue
            if alert.get("integration"):
                from pgi.contracts.integration_chain import explain
                print("[иммунитет] Нарушен стык компонентов:")
                for key in alert["integration"]:
                    print(f"  - {explain(key)}")
                print("  Подробности: pgi стыки")
                if alert.get("reason") == "integration":
                    continue
            print(f"[иммунитет] ВНИМАНИЕ: {alert.get('reason')} "
                  f"(кандидатов: {alert.get('candidate_count')}, "
                  f"сбоев целостности: {alert.get('integrity_fail')}). "
                  "Подробности: immunity scan, status")

    def _cmd_immunity(self, arg):
        action = arg.strip().lower()
        if action == "auto" or action == "auto status":
            print(json.dumps(self.sym.immunity_worker.status(), ensure_ascii=False, indent=2))
            return True
        if action == "auto on":
            self.sym.immunity_worker.start()
            print("Автономный иммунитет включён.")
            return True
        if action == "auto off":
            stopped = self.sym.immunity_worker.stop()
            print("Автономный иммунитет выключен." if stopped else "Не удалось остановить, повтори.")
            return True
        if action == "pgi":
            result = self.sym.record_pgi_findings()
            print(f"[иммунитет] Находки PGI записаны как подозрения: {result.get('recorded', 0)}"
                  + (f" ({result['reason']})" if result.get("reason") else ""))
            return True
        if action == "drill":
            return self._cmd_immunity_drill()
        if action == "p2p":
            return self._cmd_immunity_p2p()
        if action.split(" ", 1)[0] in ("heal", "лечение"):
            return self._cmd_immunity_heal(arg.strip().split()[1:])
        if action.split(" ", 1)[0] in ("mutate", "мутации"):
            return self._cmd_immunity_mutate(arg.strip().split()[1:])
        if action != "scan":
            print("Usage: immunity scan | immunity auto [on|off] | immunity pgi | immunity drill | "
                  "immunity p2p | immunity mutate [N] [модуль…] | immunity mutate повтор | "
                  "immunity heal [N | список | показать <id> | применить <id> | отклонить <id>]")
            return True
        print(json.dumps(
            self.sym.run_immunity_scan(),
            ensure_ascii=False,
            indent=2,
        ))
        return True

    def _cmd_immunity_mutate(self, words):
        rerun = bool(words) and words[0].lower() in ("повтор", "rerun")
        count, modules = 20, []
        for w in ([] if rerun else words):
            if w.isdigit():
                count = max(1, min(int(w), 500))
            else:
                modules.append(w)
        project = Path(__file__).resolve().parent
        missing = [m for m in modules if not (project / m.rstrip("/")).exists()]
        if missing:
            print(f"[иммунитет] Нет таких файлов или папок: {', '.join(missing)} "
                  "(пример: core/economy.py, pgi)")
            return True
        print("[иммунитет] Мутационные учения: Сим портит КОПИЮ своего кода и смотрит,")
        print("  заметят ли тесты. Живой код не трогается, ничего не чинится.")
        if rerun:
            print("  Режим «повтор»: только поломки, которые тесты пропустили в прошлый раз.")
        else:
            where = ", ".join(modules) if modules else "защитные модули"
            print(f"  Мутаций: {count}, где: {where}. Первый запуск дольше — Сим учится,")
            print("  какой тест какую строку проверяет (на телефоне это может занять 15–30 минут).")
        answer = self._ask_owner("Запустить? (да / нет)")
        if str(answer).strip().lower() not in ("да", "д", "yes"):
            print("  Отменено."); return True
        try:
            report = self.sym.run_mutation_drill(modules=modules or None, count=count, rerun=rerun,
                                                 log=lambda m: print("  " + m, flush=True))
        except Exception as exc:
            print(f"[иммунитет] Учения не выполнены: {type(exc).__name__}: {exc}")
            return True
        if report.get("status") == "NOTHING_TO_RERUN":
            print("  Повторять нечего: в прошлых учениях тесты заметили всё (или учений ещё не было).")
            return True
        if report.get("test_map_mode") == "imports":
            print("  Грубый режим (нет coverage). Точнее: pip install coverage")
        score, prev = report.get("score"), report.get("previous_score")
        trend = ""
        if score is not None and prev is not None and not report.get("rerun"):
            trend = f" (в прошлый раз {prev}%)"
        print(f"  Тесты заметили {report.get('killed', 0)} из "
              f"{report.get('killed', 0) + report.get('survived', 0)} поломок: "
              f"{score if score is not None else '—'}%{trend}")
        if report.get("points_uncovered"):
            total = report["points_uncovered"] + report.get("points_covered", 0)
            print(f"  Строк без единого теста среди мест для поломки: "
                  f"{report['points_uncovered']} из {total}")
        skipped = sum(r["status"] == "skip" for r in report.get("results", []))
        if skipped:
            print(f"  Пропущено {skipped}: код в этом месте изменился с прошлых учений")
        missed = [f for f in report.get("findings", []) if f["rule_id"] == "RULE-TESTS-MISS-MUTATION"]
        if missed:
            print("  Тесты НЕ заметили (подозрения; часть может быть безвредна):")
            for f in missed[:12]:
                print(f"    - {f['module']}:{f['line']}  {f['change']}   | {f['source_line'][:70]}")
            if len(missed) > 12:
                print(f"    ... и ещё {len(missed) - 12}")
        if report.get("evidence"):
            print(f"  Записано в иммунную память и SIS: {report['evidence']['findings_recorded']}")
        print(f"  Отчёт: {report.get('report_path')}")
        return True

    HEAL_STATUS_RU = {"ready": "готов, ждёт тебя", "failed": "не получился", "applied": "применён",
                      "rejected": "отклонён", "rolled_back": "откатан"}

    def _cmd_immunity_heal(self, words):
        sub = words[0].lower() if words else ""
        cid = words[1] if len(words) > 1 else ""
        try:
            lab = self.sym._heal_lab()
            if sub in ("список", "list"):
                items = lab.candidates()
                if not items:
                    print("[лечение] Кандидатов нет. Сначала: immunity mutate, потом immunity heal")
                for c in items:
                    f = c["finding"]
                    print(f"  {c['id']}  {f['module']}:{f['line']}  — {self.HEAL_STATUS_RU.get(c['status'], c['status'])}"
                          f" (попыток: {len(c['attempts'])})")
                return True
            if sub in ("показать", "show"):
                c = lab.get(cid)
                f = c["finding"]
                print(f"[лечение] {c['id']} для {f['module']}:{f['line']}  | {f['source_line'][:80]}")
                print(f"  Дыра: «{f['point']['old'].strip()}» → «{f['point']['new'].strip()}» тесты не замечали")
                print(f"  Статус: {self.HEAL_STATUS_RU.get(c['status'], c['status'])}, модель: {c.get('model')}")
                for a in c["attempts"]:
                    print(f"  попытка {a['attempt']}: {a['stage']} — {a['detail'].splitlines()[0][:90]}")
                print("--- тест ---")
                print(c["code"])
                return True
            if sub in ("применить", "apply"):
                c = lab.get(cid)
                if c["status"] != "ready":
                    print(f"[лечение] {cid}: {self.HEAL_STATUS_RU.get(c['status'], c['status'])} — применять нечего")
                    return True
                print(c["code"])
                answer = self._ask_owner(
                    f"Добавить этот тест в проект (tests/immune/test_heal_{cid}.py)? Рабочий код Сима "
                    "не меняется. После добавления Сим проверит его ещё раз в чистой копии. (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    print("Не применено."); return True
                data = self.sym.heal_apply(cid)
                print(f"[лечение] Применён и проверен: {data['applied_path']}")
                print("  Закрепи в git, когда будешь готов: git add tests/immune && git commit")
                print("  Проверить, закрылась ли дыра: immunity mutate повтор")
                return True
            if sub in ("отклонить", "reject"):
                lab.reject(cid)
                print(f"[лечение] {cid} отклонён."); return True
            if sub and not sub.isdigit():
                print("Usage: immunity heal [N] | список | показать <id> | применить <id> | отклонить <id>")
                return True
        except Exception as exc:
            print(f"[лечение] {exc}")
            return True

        count = int(sub) if sub.isdigit() else 3
        open_items = self.sym.heal_open_findings()
        if not open_items:
            print("[лечение] Лечить нечего: нет пропущенных поломок без кандидата. Сначала: immunity mutate")
            return True
        if getattr(self.sym, "llm_provider", None) is None:
            print("[лечение] Нужна модель: llm on <url> <model>. Чем сильнее модель, тем лучше тесты.")
            return True
        count = max(1, min(count, len(open_items)))
        print(f"[лечение] Сим попросит LLM написать тесты для {count} дыр из {len(open_items)}.")
        print("  Каждый тест проверяется в одноразовой копии: проходит на настоящем коде и ловит")
        print("  поломку. Если нет — Сим отправит модели ошибку и попробует ещё (до 3 раз).")
        print("  Код модели запускается в копии, но это не песочница — запускай с доверенной моделью.")
        answer = self._ask_owner("Начать? (да / нет)")
        if str(answer).strip().lower() not in ("да", "д", "yes"):
            print("  Отменено."); return True
        try:
            done = self.sym.heal_prepare(count=count, log=lambda m: print(m, flush=True))
        except Exception as exc:
            print(f"[лечение] {exc}"); return True
        ready = [c for c in done if c["status"] == "ready"]
        print(f"[лечение] Готово кандидатов: {len(ready)} из {len(done)}.")
        for c in ready:
            print(f"  {c['id']}  {c['finding']['module']}:{c['finding']['line']} — посмотреть: "
                  f"immunity heal показать {c['id']}")
        return True

    def _cmd_immunity_p2p(self):
        print("[иммунитет] P2P-полигон: Сим атакует временную копию своей сети.")
        print("  Одноразовые ключи (не твои), только 127.0.0.1, маяки в сеть не рассылаются.")
        print("  Займёт около минуты.")
        if str(self._ask_owner("Запустить? Напиши «да»")).strip().lower() != "да":
            print("  Отменено.")
            return True
        try:
            report = self.sym.run_p2p_drill()
        except Exception as exc:
            print(f"[иммунитет] P2P-полигон не выполнен: {type(exc).__name__}: {exc}")
            return True
        if report.get("status") == "UNKNOWN":
            print(f"  Проверка невозможна: {report.get('reason')}")
            return True
        effects = sum(int(s.get("effects", 0) or 0) for s in report.get("scenarios") or [])
        print(f"  Сценариев: {len(report.get('scenarios') or [])}, атак, изменивших состояние: {effects}")
        findings = report.get("findings") or []
        print(f"  Находок: {len(findings)} (это подозрения, не доказанные нарушения)")
        rules = {}
        for item in findings:
            rules.setdefault(item["rule_id"], []).append(item)
        for rule, items in sorted(rules.items()):
            print(f"  {rule}: {len(items)}")
            for item in items[:4]:
                print(f"    - {item['scenario']}: {item['detail']}")
            if len(items) > 4:
                print(f"    ... и ещё {len(items) - 4}: " + ", ".join(i["scenario"] for i in items[4:]))
        if report.get("evidence"):
            print(f"  Записано в иммунную память и SIS: {report['evidence']['findings_recorded']}")
        print(f"  Отчёт: {report.get('report_path')}")
        return True

    def _cmd_immunity_drill(self):
        print("[иммунитет] Учебный полигон: Сим ломает КОПИИ своих данных и смотрит, как запускается.")
        print("  Живые данные не трогаются. Займёт несколько минут.")
        if str(self._ask_owner("Запустить? Напиши «да»")).strip().lower() != "да":
            print("  Отменено.")
            return True
        try:
            report = self.sym.run_fault_drill()
        except Exception as exc:
            print(f"[иммунитет] Полигон не выполнен: {type(exc).__name__}: {exc}")
            return True
        print(f"  Файлов: {report.get('files')}, сценариев: {report.get('cases')}")
        findings = report.get("findings") or []
        print(f"  Находок: {len(findings)} (это подозрения, не доказанные нарушения)")
        rules = {}
        for item in findings:
            rules.setdefault(item["rule_id"], []).append(item)
        for rule, items in sorted(rules.items()):
            print(f"  {rule}: {len(items)}")
            for item in items[:6]:
                where = f"{item['file']} ({item['fault']})" if item.get("file") else "без поломки"
                print(f"    - {where}: {item['detail']}")
            if len(items) > 6:
                print(f"    ... и ещё {len(items) - 6}")
        if report.get("evidence"):
            print(f"  Записано в иммунную память и SIS: {report['evidence']['findings_recorded']}")
        print(f"  Отчёт: {report.get('report_path')}")
        return True

    def _cmd_say(self, arg):
        if not arg: print("Usage: say <text>"); return True
        result = self.sym.converse(arg)
        links = result["links"]
        print(); print(result["response"])
        if links and links[0]["strength"] >= 0.5:
            top = links[0]
            print(f"\n  [связь: «{top['with'].text[:50]}», "
                  f"общее: {', '.join(top['common'][:3])}]")
        print(f"\n  [источник: {result['source']}]"); print(); return True

    def _cmd_remember(self, arg):
        if not arg: print("Usage: remember <text>"); return True
        print(f"Memory: {self.sym.remember(arg, kind='general', importance=6)}")
        return True

    def _cmd_memory(self, arg):
        self.show_memory(arg)
        return True

    def _cmd_recall(self, arg):
        print(); print(self.sym.memory.recall_identity()); print(); return True

    def _cmd_pattern(self, arg):
        p = self.sym.mind.notice_words()
        if p:
            print("\nПовторяющееся:")
            for w, c in p: print(f"  • «{w}» — {c}")
        else: print("Пока нет паттернов.")
        print(); return True

    def _cmd_emotions(self, arg):
        e = self.sym.mind.notice_emotions()
        if e:
            print("\nЭмоции:")
            for n, c in e: print(f"  • {n} — {c}")
        else: print("Пока не вижу эмоций.")
        print(); return True

    def _cmd_today(self, arg):
        ms = self.sym.memory.memories_today()
        if ms:
            print(f"\nСегодня ({len(ms)}):")
            for m in ms: print(f"  • ({human_ago(seconds_ago(m.created_at))}) {m.text[:70]}")
        else: print("Сегодня пусто.")
        print(); return True

    def _cmd_links(self, arg):
        if not arg: print("Usage: links <word>"); return True
        found = self.sym.memory.search(arg, limit=5)
        if not found: print(f"Не помню «{arg}»."); return True
        print(f"\nСвязи «{arg}»:")
        for m in found[:3]:
            print(f"  • «{m.text[:60]}»")
            for l in self.sym.memory.links_of(m.memory_id)[:2]:
                print(f"      → {l['kind']} ({l['strength']:.2f})")
        print(); return True

    def _cmd_night(self, arg):
        print()
        print(self.sym.night_worker.run())
        print()
        return True

    def _cmd_morning(self, arg):
        rep = self.sym.memory.last_night_report()
        if rep: print(f"\nПока ты спал ({rep['report_date']}):"); print(rep["text"])
        else: print("Пусто. Запусти: night")
        print(); return True

    def _cmd_proactive(self, arg):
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

    def _cmd_listen_ambient(self, arg):
        a = arg.strip().lower()
        if a in ("on", ""):
            self.sym.listener.start(); self.sym.permissions.allow("ambient_listen")
            print("Слушание включено.\n"); return True
        if a == "off":
            self.sym.listener.stop(); self.sym.permissions.deny("ambient_listen")
            print("Слушание выключено.\n"); return True
        print("listen on | listen off"); return True

    def _cmd_llm(self, arg):
        a = arg.strip().lower()
        if not a or a == "status":
            print(json.dumps(self.sym.llm_status(), ensure_ascii=False, indent=2)); return True
        if a.startswith("on"):
            parts = arg.split()
            key_env = ""
            for part in parts[1:]:
                if part.lower().startswith(("ключ=", "key=")):
                    key_env = part.split("=", 1)[1].strip()
            parts = [x for x in parts if not x.lower().startswith(("ключ=", "key="))]
            url = parts[1] if len(parts) > 1 else DEFAULT_LLM_URL
            model = parts[2] if len(parts) > 2 else DEFAULT_LLM_MODEL
            ok, msg = self.sym.llm_enable(url=url, model=model, api_key_env=key_env)
            print(msg); return True
        if a.split(" ", 1)[0] in ("настройка", "config"):
            parts = arg.split()
            if len(parts) == 1:
                if self.sym.llm_provider is None:
                    print("LLM не подключён."); return True
                print(json.dumps(self.sym._llm_settings(), ensure_ascii=False, indent=2)); return True
            if len(parts) != 3 or parts[1].lower() not in ("max_tokens", "temperature"):
                print("llm настройка [max_tokens <число> | temperature <число>]"); return True
            try:
                if parts[1].lower() == "max_tokens":
                    settings = self.sym.llm_configure(max_tokens=int(parts[2]))
                else:
                    settings = self.sym.llm_configure(temperature=float(parts[2].replace(",", ".")))
            except ValueError as exc:
                print(f"[llm] {exc}"); return True
            print(json.dumps(settings, ensure_ascii=False, indent=2)); return True
        if a == "off": self.sym.llm_disable(); print("LLM отключён."); return True
        if a == "models":
            if self.sym.llm_provider is None: print("LLM не подключён."); return True
            m = self.sym.llm_provider.list_models(); print("Модели:", m if m else "(нет)"); return True
        print("llm [status | on <url> <model> [ключ=ПЕРЕМЕННАЯ] | off | models | "
              "настройка [max_tokens N | temperature T]]"); return True

    def _cmd_name(self, arg):
        if not arg: print(f"Имя: {self.sym.profile.name()}"); return True
        try: print(f"Имя: {self.sym.profile.set_name(arg)}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_alias(self, arg):
        if not arg: print(f"Алиасы: {', '.join(self.sym.profile.aliases())}"); return True
        try: print(f"Алиасы: {', '.join(self.sym.profile.add_alias(arg))}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_style(self, arg):
        if not arg:
            print(f"Стиль: {self.sym.profile.style()}")
            print(f"Доступно: {', '.join(AgentProfile.STYLES.keys())}"); return True
        try: print(f"Стиль: {self.sym.profile.set_style(arg)}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_role(self, arg):
        if not arg:
            print(f"Роль: {self.sym.profile.role()}")
            print(f"Доступно: {', '.join(AgentProfile.ROLES.keys())}"); return True
        try: print(f"Роль: {self.sym.profile.set_role(arg)}")
        except Exception as e: print(f"[error] {e}")
        return True

    def _cmd_trait(self, arg):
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

    def _cmd_restore(self, arg):
        if not arg: print("Usage: restore <12 слов>"); return True
        if self.sym.identity.restore_from_phrase(arg):
            print("Восстановлено. Перезапусти Symbiont."); return True
        print("Неверная фраза."); return True

    def _cmd_body(self, arg):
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

    def _cmd_network(self, arg):
        """Сеть P2P: старт только через ту же проверку безопасности, что и при запуске."""
        p2p = getattr(self.sym, "p2p", None)
        if p2p is None:
            print("[P2P] сеть недоступна в этой сборке."); return True
        sub = (arg or "").strip().lower()
        if sub in ("старт", "start", "запустить"):
            if getattr(p2p, "running", False):
                print("[P2P] сеть уже работает."); return True
            if p2p.start():
                print("[P2P] сеть запущена. Доверие — только устройствам с подтверждённой привязкой (tsk).")
            else:
                print(self.p2p_denial_text(getattr(p2p, "last_start_denial", None)))
            return True
        if sub in ("стоп", "stop", "остановить"):
            if not getattr(p2p, "running", False):
                print("[P2P] сеть и так остановлена."); return True
            p2p.stop()
            print("[P2P] сеть остановлена.")
            return True
        if sub:
            print("Usage: сеть | сеть старт | сеть стоп"); return True
        if getattr(p2p, "running", False):
            peers = getattr(self.sym, "peers", None)
            count = len(peers.list_all()) if peers is not None else 0
            print(f"[P2P] сеть работает. Известных устройств: {count}.")
        else:
            print(self.p2p_denial_text(getattr(p2p, "last_start_denial", None)))
            print("  Запустить: сеть старт")
        return True

    def _cmd_peers(self, arg):
        ps = self.sym.peers.alive()
        if not ps: print("Пиров нет."); return True
        for p in ps:
            print(f"  • {p.name} [{p.role}] ({p.peer_id[:12]}) "
                  f"{p.address}:{p.tcp_port} [{human_ago(unix_time() - p.last_seen)}]")
        return True

    QUEST_USAGE = """Квесты (этап 2: квест = действия-Work, награда — после проверки):
  квест                                    — список квестов
  квест показать <id>                      — карточка, шаги, результат
  квест <название> | <описание> | <награда> | <пир> [| <ранг>]   — отдать соседу
  квест <название> | <описание>            — свой квест без соседа
  квест шаг <id> <вид> | <текст>           — добавить действие в свой квест
  квест проверить <id>                     — прочитать результат соседа и решить
  квест оплатить <id>                      — повторить выплату за проверенный"""

    def _cmd_quest(self, arg):
        from core.quest_board import QUEST_STATUS_RU
        board = self.sym.quests
        arg = (arg or "").strip()
        if "|" in arg and arg.split(" ", 1)[0].lower() not in ("шаг", "step"):
            parts = [p.strip() for p in arg.split("|")]
            title = parts[0] if len(parts) > 0 else "Квест"
            desc = parts[1] if len(parts) > 1 else ""
            try: reward = float(parts[2]) if len(parts) > 2 else 5.0
            except Exception: reward = 5.0
            rank = parts[4] if len(parts) > 4 else ""
            if len(parts) < 4:
                q = board.create(title, desc, reward, self.sym.identity.id(), rank)
                print(f"Квест создан: {q.quest_id} (свой). Шаги: квест шаг {q.quest_id} <вид> | <текст>")
                return True
            peer_id = parts[3]
            q, result = board.delegate(title, desc, reward, peer_id, rank)
            if q: print(f"Квест {q.quest_id}: {result[:300]}")
            else: print(f"Не удалось: {result}")
            return True
        sub, _, rest = arg.partition(" ")
        sub = sub.lower(); rest = rest.strip()
        try:
            if sub in ("", "список", "list"):
                quests = board.list()
                if not quests:
                    print("Квестов нет."); print(self.QUEST_USAGE); return True
                for q in quests:
                    if q.steps and q.status == "open":
                        board.refresh_local_status(q.quest_id)
                    who = f" → {q.assignee[:12]}" if q.assignee else ""
                    print(f"  {q.quest_id}  «{q.title[:40]}»  {q.reward:g} SYM{who} — "
                          f"{QUEST_STATUS_RU.get(q.status, q.status)}")
                return True
            if sub in ("помощь", "help"):
                print(self.QUEST_USAGE); return True
            if sub in ("показать", "show"):
                q = board.get(rest)
                print(f"{q.quest_id} «{q.title}» — {QUEST_STATUS_RU.get(q.status, q.status)}")
                print(f"  Награда: {q.reward:g} SYM | создан: {q.created_at[:16]}"
                      + (f" | исполнитель: {q.assignee}" if q.assignee else ""))
                if q.description:
                    print(f"  Описание: {q.description[:300]}")
                if q.work_id:
                    print(f"  Действие: работа {q.work_id}")
                if q.steps:
                    steps, verified = board.step_status(q.quest_id)
                    from core.work import STATUS_RU
                    for wid, st in steps:
                        print(f"  шаг {wid}: {STATUS_RU.get(st, st)}")
                    print("  Все шаги проверены." if verified else "  Квест проверен, когда проверены все шаги.")
                text = board.result_text(q.quest_id)
                if text is not None and q.status == "result_ready":
                    print("--- результат соседа ---"); print(self._preview(text.encode("utf-8"), limit=1500))
                return True
            if sub in ("шаг", "step"):
                head, _, text = rest.partition("|")
                words = head.split()
                if len(words) != 2 or not text.strip():
                    print("Usage: квест шаг <id> <вид> | <текст>"); return True
                w = board.add_step(words[0], words[1], text.strip())
                print(f"Шаг добавлен: работа {w['work_id']} ({w['kind']}). Дальше — как с любой работой:")
                print(f"  работа начать {w['work_id']} → результат → проверить")
                return True
            if sub in ("проверить", "verify"):
                q = board.get(rest)
                if q.status != "result_ready":
                    print(f"[квест] Проверять нечего: {QUEST_STATUS_RU.get(q.status, q.status)}"); return True
                seen = q.result_sha256
                text = board.result_text(q.quest_id) or ""
                print(f"Квест «{q.title}» — результат от {q.assignee}:")
                print("--- результат ---"); print(self._preview(text.encode("utf-8"), limit=3000))
                answer = self._ask_owner(
                    f"Результат верный и стоит {q.reward:g} SYM? (да / отклонить / позже)")
                answer = str(answer).strip().lower()
                if answer in ("да", "д", "yes"):
                    q, message = board.verify_result(q.quest_id, confirmed_by_owner=True, seen_sha256=seen)
                    print(f"[квест] {message} — {QUEST_STATUS_RU.get(q.status, q.status)}")
                elif answer in ("отклонить", "нет", "reject"):
                    reason = self._ask_owner("Почему? (коротко)")
                    q = board.reject_result(q.quest_id, "" if str(reason).strip().lower() == "стоп" else reason)
                    print(f"[квест] {QUEST_STATUS_RU.get(q.status, q.status)}")
                else:
                    print("Оставил как есть — награда ждёт в эскроу.")
                return True
            if sub in ("оплатить", "pay"):
                q, message = board.pay(rest)
                print(f"[квест] {message}")
                return True
        except (KeyError, ValueError, PermissionError, RuntimeError, WorkError) as exc:
            print(f"[квест] {exc.args[0] if exc.args else exc}")
            return True
        print(self.QUEST_USAGE); return True

    def _cmd_tools(self, arg):
        print("Инструменты:", ", ".join(self.sym.tools.list_tools())); return True

    def _cmd_tool(self, arg):
        # Unreachable in the previous implementation: `cmd` is the first word of the
        # input and never contains a space, so this branch could not be taken.
        # Kept unregistered on purpose to preserve behaviour (see tests).
        parts = arg.split(maxsplit=1)
        name = parts[0] if parts else ""
        extra = parts[1] if len(parts) > 1 else ""
        if name == "memory_search": res = self.sym.tools.call(name, query=extra)
        elif name == "ask_llm": res = self.sym.tools.call(name, prompt=extra)
        else: res = self.sym.tools.call(name)
        print(json.dumps(res, ensure_ascii=False, indent=2)); return True

    def _cmd_decide(self, arg):
        if "|" not in arg: print("decide <ситуация> | <вариант1> | <вариант2>"); return True
        parts = [p.strip() for p in arg.split("|")]
        sit = parts[0]; opts = parts[1:] if len(parts) > 1 else ["принять", "отклонить"]
        res = self.sym.mind.decide(sit, opts, use_tools=True)
        print(f"→ {res['decision']} | {res['reason']}"); return True

    def _cmd_sync(self, arg):
        snap = self.sym.sync_engine.export_snapshot()
        out = self.sym.root / "sync_export.json"
        atomic_write(out, json.dumps(snap, ensure_ascii=False))
        print(f"Snapshot: {out} ({snap['count']} memories)"); return True

    def _cmd_sync_from(self, arg):
        # Unreachable in the previous implementation: `cmd` is the first word of the
        # input and never contains a space, so this branch could not be taken.
        # Kept unregistered on purpose to preserve behaviour (see tests).
        print("Usage: sync (без аргументов)"); return True

    def _cmd_food(self, arg):
        if self.sym.economy.allocate_food():
            print(f"Еда: +{DEFAULT_FOOD_BUDGET:.2f} {CURRENCY}")
        else: print("Сегодня уже было.")
        return True

    def _cmd_balance(self, arg):
        s = self.sym.economy.snapshot(); print(f"Баланс: {s['balance']} {s['currency']}"); return True

    # ---------------------------------------------------- реальный доход (этап 1)

    def _income_summary_lines(self):
        st = self.sym.income.threshold_status()
        cur, need = st["currency"], st["threshold_cents"]
        today = st["window_end"]
        lines = [
            f"Сегодня: {format_amount(st['per_day'][today], cur)}",
            f"За {st['days']} дн. ({st['window_start']} — {today}): "
            f"{format_amount(st['window_total_cents'], cur)}",
            f"В среднем в день: {format_amount(st['average_cents'], cur)} "
            f"(цель {format_amount(need, cur)})",
        ]
        other = [c for c in self.sym.income.status().get("totals_cents", {}) if c != cur]
        for code in other:
            lines.append(f"Есть доход в {code}: {format_amount(self.sym.income.total(code), code)} — "
                         f"цель считается в {cur}. Сменить: порог <сумма> {code}")
        if st["passed"]:
            lines.append("Порог пройден ✓")
        elif not st["enough_history"]:
            lines.append(f"Порог: мало истории — {st['history_days']} из {st['days']} дн.")
        else:
            short = max(need * st["days"] - st["window_total_cents"], 0)
            lines.append(f"Порог не пройден: не хватает {format_amount(short, cur)} за период")
        return lines

    def _cmd_income(self, arg):
        usage = ("Usage: доход                       — сводка\n"
                 "       доход список                — последние записи\n"
                 "       доход <сумма> <валюта> <номер_платежа> [заметка]\n"
                 "       пример: доход 4,50 USD fiverr-1234 резюме ka→pl")
        parts = (arg or "").split(maxsplit=3)
        if not parts:
            for line in self._income_summary_lines():
                print(line)
            return True
        if parts[0].lower() in ("список", "list"):
            entries = self.sym.income.list_entries()[-10:]
            if not entries:
                print("Записей о доходе пока нет.")
            for e in entries:
                note = f" — {e['note']}" if e["note"] else ""
                print(f"{e['received_on']}  {format_amount(e['amount_cents'], e['currency'])}"
                      f"  [{e['payment_ref']}]{note}")
            return True
        if len(parts) < 3:
            print(usage); return True
        try:
            cents = parse_amount(parts[0])
            currency = parts[1].upper()
            ref = parts[2]
            note = parts[3] if len(parts) > 3 else ""
            label = format_amount(cents, currency)
        except IncomeLedgerError as exc:
            print(f"[доход] {exc}"); print(usage); return True
        answer = self._ask_owner(
            f"Записать доход {label}, платёж «{ref}»? Это реальные деньги, "
            f"которые ты уже получил. (да / нет)")
        if answer.strip().lower() not in ("да", "yes", "y", "д"):
            print("Не записано."); return True
        try:
            entry = self.sym.income.record_income(
                cents, currency, ref, confirmed_by_owner=True, note=note)
        except IncomeLedgerError as exc:
            print(f"[доход] {exc}"); return True
        print(f"Записано: {format_amount(entry['amount_cents'], entry['currency'])} "
              f"за {entry['received_on']}")
        for line in self._income_summary_lines():
            print(line)
        return True

    def _cmd_threshold(self, arg):
        parts = (arg or "").split()
        if not parts:
            for line in self._income_summary_lines():
                print(line)
            st = self.sym.income.threshold_status()
            print(f"Дней с доходом не ниже цели: {st['days_meeting_threshold']} из {st['days']}")
            return True
        if len(parts) not in (2, 3):
            print("Usage: порог | порог <сумма> <валюта> [дней]   (пример: порог 16 PLN 14)")
            return True
        try:
            days = int(parts[2]) if len(parts) == 3 else 14
            new = self.sym.income.set_threshold(parse_amount(parts[0]), parts[1], days)
        except (IncomeLedgerError, ValueError) as exc:
            print(f"[порог] {exc}"); return True
        print(f"Цель: {format_amount(new['cents'], new['currency'])} в день, "
              f"в среднем за {new['days']} дн.")
        return True

    # ---------------------------------------------------- работа (Work, этап 1)

    WORK_USAGE = """Работа — заказы с твоей проверкой (режим with_owner):
  работа                                   — активные заказы
  работа все                               — включая оплаченные и отменённые
  работа новая <вид> [<цена> <валюта>] <файл>   — заказ из файла
  работа новая <вид> [<цена> <валюта>] | <текст> — заказ из короткого текста
  работа показать <id>                     — карточка и начало текста
  работа начать <id>
  работа результат <id> <файл>             — положить готовый перевод
  работа черновик <id> <из> <на>           — черновик перевода от LLM (ka pl, ru en…)
  работа правка <id>                       — ты поправил файл результата руками
  работа проверить <id>                    — ты читаешь результат и одобряешь
  работа сдать <id>                        — отдал клиенту
  работа оплачено <id> <платёж> [<сумма> <валюта>] — записать доход и закрыть
  работа отменить <id> [причина]
  работа удалить-данные <id>               — стереть текст клиента у закрытой работы
  работа виды [добавить <вид>]             — утверждённые виды работы
Пример: работа новая translation 20 PLN ~/storage/downloads/cv.txt"""

    @staticmethod
    def _work_line(w):
        price = format_amount(w["price"]["cents"], w["price"]["currency"]) if w["price"] else "без цены"
        title = f" «{w['title']}»" if w.get("title") else ""
        return f"{w['work_id']}  {w['kind']}{title}  {price}  — {WORK_STATUS_RU[w['status']]}"

    @staticmethod
    def _preview(data, limit=600):
        # Текст клиента или модели: без управляющих символов терминала.
        text = terminal_safe(data.decode("utf-8", errors="replace"))
        return text if len(text) <= limit else text[:limit] + f"\n… (ещё {len(text) - limit} симв.)"

    @staticmethod
    def _user_path(raw):
        return Path(os.path.expanduser(raw.strip()))

    def _cmd_work(self, arg):
        board = self.sym.work_board
        arg = (arg or "").strip()
        sub, _, rest = arg.partition(" ")
        sub = sub.lower(); rest = rest.strip()
        try:
            if sub in ("", "список", "list", "все", "all"):
                works = board.list(include_finished=sub in ("все", "all"))
                if not works:
                    print("Заказов нет. Новый: работа новая <вид> [<цена> <валюта>] <файл>")
                for w in works:
                    print(self._work_line(w))
                return True
            if sub in ("помощь", "help"):
                print(self.WORK_USAGE); return True
            if sub in ("новая", "new"):
                return self._work_new(rest)
            if sub in ("виды", "kinds"):
                parts = rest.split()
                if len(parts) == 2 and parts[0].lower() in ("добавить", "add"):
                    answer = self._ask_owner(f"Утвердить вид работы «{parts[1]}»? (да / нет)")
                    if answer.strip().lower() in ("да", "yes", "y", "д"):
                        board.approve_kind(parts[1])
                print("Утверждённые виды: " + ", ".join(board.kinds)); return True

            work_id, _, tail = rest.partition(" ")
            tail = tail.strip()
            if not work_id:
                print(self.WORK_USAGE); return True
            if sub in ("показать", "show"):
                w = board.get(work_id)
                print(self._work_line(w))
                print(f"Создана: {w['created_at'][:16]} | вход: {w['input']['bytes']} байт")
                if w.get("reject_reasons"):
                    print("Замечания: " + "; ".join(r["reason"] or "—" for r in w["reject_reasons"]))
                if not w["input"].get("purged_at"):
                    print("--- текст заказа ---")
                    print(self._preview(board.read_input(work_id)))
                    print(f"(файл: {board.private_path(work_id, 'input')})")
                return True
            if sub in ("начать", "start"):
                print(self._work_line(board.start(work_id))); return True
            if sub in ("результат", "result"):
                if not tail:
                    print("Usage: работа результат <id> <файл>"); return True
                path = self._user_path(tail)
                w = board.submit_result(work_id, path)
                print(self._work_line(w))
                print("Теперь прочитай и одобри: работа проверить " + w["work_id"]); return True
            if sub in ("черновик", "draft"):
                return self._work_draft(work_id, tail)
            if sub in ("правка", "edited"):
                w = board.get(work_id)
                if w["status"] != "result_ready":
                    print(f"[работа] Править нечего: {WORK_STATUS_RU[w['status']]}"); return True
                w = board.submit_result(work_id, board.private_path(work_id, "result"),
                                        produced_by="owner")
                print(self._work_line(w))
                print("Правка учтена. Теперь: работа проверить " + w["work_id"]); return True
            if sub in ("проверить", "verify"):
                return self._work_verify(work_id)
            if sub in ("сдать", "deliver"):
                print(self._work_line(board.deliver(work_id))); return True
            if sub in ("оплачено", "paid"):
                return self._work_paid(work_id, tail)
            if sub in ("отменить", "cancel"):
                answer = self._ask_owner(f"Отменить работу {work_id}? (да / нет)")
                if answer.strip().lower() in ("да", "yes", "y", "д"):
                    print(self._work_line(board.cancel(work_id, tail)))
                else:
                    print("Не отменено.")
                return True
            if sub in ("удалить-данные", "purge"):
                answer = self._ask_owner(
                    f"Стереть текст клиента и результат работы {work_id}? Это нельзя отменить. (да / нет)")
                if answer.strip().lower() in ("да", "yes", "y", "д"):
                    board.purge_private(work_id)
                    print("Данные стёрты, хеши остались для истории.")
                else:
                    print("Ничего не стёрто.")
                return True
        except (WorkError, IncomeLedgerError) as exc:
            print(f"[работа] {exc}"); return True
        print(self.WORK_USAGE)
        return True

    def _work_new(self, rest):
        text = None
        if "|" in rest:
            rest, _, text = rest.partition("|")
            text = text.strip()
        parts = rest.split()
        if not parts or (text is None and len(parts) < 2):
            print(self.WORK_USAGE); return True
        kind = parts[0]
        price_cents = currency = None
        tail = parts[1:]
        if len(tail) >= 2 and tail[1].isalpha() and len(tail[1]) == 3:
            price_cents = parse_amount(tail[0]); currency = tail[1]
            tail = tail[2:]
        if text is not None:
            if tail:
                print(self.WORK_USAGE); return True
            source = text
        else:
            if len(tail) != 1:
                print(self.WORK_USAGE); return True
            source = self._user_path(tail[0])
        w = self.sym.work_board.create(kind, source, price_cents=price_cents, currency=currency)
        print("Создана: " + self._work_line(w))
        print(f"Дальше: работа начать {w['work_id']}")
        return True

    def _work_draft(self, work_id, tail):
        board = self.sym.work_board
        langs = tail.split()
        if len(langs) != 2:
            print("Usage: работа черновик <id> <из> <на>   (пример: работа черновик w1a2b3c ka pl)")
            return True
        w = board.get(work_id)
        if w["status"] != "in_progress":
            print(f"[работа] Черновик делается для работы «в работе», сейчас: "
                  f"{WORK_STATUS_RU[w['status']]}. Сначала: работа начать {w['work_id']}")
            return True
        provider = getattr(self.sym, "llm_provider", None)
        text = board.read_input(work_id).decode("utf-8", errors="replace")

        def progress(n, total):
            print(f"  перевожу кусок {n} из {total}…", flush=True)

        try:
            draft = translate_draft(provider, text, langs[0], langs[1], progress=progress)
        except DraftError as exc:
            print(f"[черновик] {exc}"); return True
        model = getattr(provider, "model", "?")
        w = board.submit_result(work_id, draft, produced_by=f"llm:{model}")
        print(self._work_line(w))
        print(f"Черновик от {model} лежит в: {board.private_path(work_id, 'result')}")
        print("Прочитай его. Если поправишь файл руками — работа правка " + w["work_id"])
        print("Потом: работа проверить " + w["work_id"])
        return True

    def _work_verify(self, work_id):
        board = self.sym.work_board
        w = board.get(work_id)
        seen = w.get("proof", {}).get("result_sha256", "")
        if w["status"] != "result_ready" or not seen:
            print(f"[работа] Проверять нечего: {WORK_STATUS_RU[w['status']]}"); return True
        if str(w.get("proof", {}).get("produced_by", "")).startswith("llm:"):
            print("ВНИМАНИЕ: это черновик модели — прочитай целиком, а не только начало.")
        print("--- результат ---")
        print(self._preview(board.read_result(work_id), limit=2000))
        print(f"(полностью: {board.private_path(work_id, 'result')})")
        answer = self._ask_owner(
            "Ты сам прочитал результат и он готов для клиента? (да / доработать / позже)")
        answer = answer.strip().lower()
        if answer in ("да", "yes", "y", "д"):
            w = board.verify(work_id, confirmed_by_owner=True, seen_sha256=seen)
            print(self._work_line(w)); print(f"Дальше: работа сдать {w['work_id']}")
        elif answer in ("доработать", "нет", "no", "rework"):
            reason = self._ask_owner("Что исправить? (коротко)")
            w = board.reject(work_id, reason if reason.strip().lower() != "стоп" else "")
            print(self._work_line(w)); print(f"Дальше: работа начать {w['work_id']}")
        else:
            print("Оставил как есть, проверишь позже.")
        return True

    def _work_paid(self, work_id, tail):
        board = self.sym.work_board
        parts = tail.split()
        if len(parts) not in (1, 3):
            print("Usage: работа оплачено <id> <платёж> [<сумма> <валюта>]"); return True
        w = board.get(work_id)
        if w["status"] != "delivered":
            print(f"[работа] Оплату отмечают после сдачи, сейчас: {WORK_STATUS_RU[w['status']]}")
            return True
        ref = parts[0]
        if len(parts) == 3:
            cents, currency = parse_amount(parts[1]), parts[2].upper()
        elif w["price"]:
            cents, currency = w["price"]["cents"], w["price"]["currency"]
        else:
            print("У работы нет цены — укажи сумму: работа оплачено <id> <платёж> <сумма> <валюта>")
            return True
        label = format_amount(cents, currency)
        answer = self._ask_owner(
            f"Ты получил {label} за работу {w['work_id']}, платёж «{ref}»? (да / нет)")
        if answer.strip().lower() not in ("да", "yes", "y", "д"):
            print("Не записано."); return True
        self.sym.income.record_income(cents, currency, ref, confirmed_by_owner=True,
                                      work_id=w["work_id"], note=w.get("title", ""))
        w = board.mark_paid(w["work_id"], ref, self.sym.income)
        print(self._work_line(w))
        for line in self._income_summary_lines():
            print(line)
        return True

    # ---------------------------------------------------- сервис (этап 3)

    SERVICE_USAGE = """Сервис переводов (этап 3):
  сервис                          — состояние
  сервис правила                  — все правила
  сервис настроить <ключ> <знач.> — изменить правило (снимает утверждение)
  сервис утвердить                — ты утверждаешь правила: без этого Сим заказы не берёт
  сервис стоп [причина]           — стоп-кран: вся автономная работа останавливается
  сервис старт                    — снова работать
  сервис проба <из> <на> | <текст> — проверить автопилот на своём тексте
  сервис заказы                   — заказы клиентов из шлюза
  сервис оплачено <заказ> [номер] — деньги пришли: перевод уходит клиенту
  сервис отказать <заказ> [почему]
  сервис сбои [повторить]         — сообщения клиентов, которые не удалось обработать
  сервис доставка [ок]            — ответы, отправленные повторно после сбоя связи
  сервис журнал [дописать]        — заказы, которых нет в журнале событий
  сервис шлюз                     — включить приём заказов прямо сейчас
Как платить клиенту, пиши сам здесь, в Термуксе (не в чате с ИИ):
  сервис настроить payment_instructions BLIK на номер …"""

    def _cmd_memory_v2(self, arg):
        """Предпросмотр Memory V2 на настоящей памяти. Ничего не записывает."""
        try:
            data = self.sym.memory_v2_preview((arg or "").strip() or None)
        except Exception as exc:
            print(f"  Memory V2: ошибка {type(exc).__name__}: {exc}"); return True
        share = (100 * data["own_replies"] // data["records"]) if data["records"] else 0
        print(f"[Memory V2] предпросмотр — только чтение, память не меняется")
        print(f"  Воспоминаний: {data['records']}, из них ответов самого Сима: {data['own_replies']} ({share}%)")
        if "found" in data:
            print(f"  Обычный поиск нашёл: {len(data['found'])}")
            for text in data["found"][:5]:
                print(f"    • {' '.join(text.split())[:90]}")
            if data["added"]:
                print(f"  Memory V2 добавил бы ещё {len(data['added'])} по ассоциации:")
                for text in data["added"]:
                    print(f"    + {' '.join(text.split())[:90]}")
            else:
                print("  Memory V2 ничего бы не добавил.")
        if data["generalizations"]:
            print("  Предложил бы обобщить (из твоих слов):")
            for text in data["generalizations"]:
                print(f"    ≈ {' '.join(text.split())[:110]}")
        else:
            print("  Обобщений не нашёл — мало повторяющихся наблюдений.")
        if data["fading"]:
            print("  Первые кандидаты на забывание (ничего не удаляется):")
            for priority, text, importance, source in data["fading"]:
                who = "Сим" if source == "symbiont" else "ты"
                print(f"    - {priority:.2f} [важн. {importance}, {who}] {' '.join(text.split())[:70]}")
        print("  С вопросом: память2 <вопрос> — сравнение поиска с Memory V2 и без")
        return True

    def _cmd_mandate(self, arg):
        """Мандаты автономии (Закон, статья 18). Утверждает и снимает только владелец."""
        book = getattr(self.sym, "mandates", None)
        if book is None:
            print("Мандаты недоступны в этой сборке."); return True
        words = (arg or "").strip().split()
        sub = words[0].lower() if words else ""
        try:
            if sub in ("", "статус", "status"):
                st = book.status()
                if st["stopped"]:
                    print(f"  СТОП-КРАН: {st['stop_reason']} (снова включить: мандат старт)")
                if st["quarantined"]:
                    print(f"  Файл мандатов был испорчен и отложен: {st['quarantined']}")
                for m in st["mandates"]:
                    if not m["configured"]:
                        state = "не задан"
                    elif m["active"]:
                        state = f"действует до {m['expires_on']}, сегодня {m['used_today']} из {m['daily_limit']}"
                    else:
                        state = f"не действует: {m['reason']}"
                    print(f"  {m['kind']:<19} {state}\n      {m['what']}")
                print("  Задать: мандат настроить <вид> [лимит в сутки] [дней]; затем: мандат утвердить <вид>")
                return True
            if sub in ("настроить", "set"):
                if len(words) < 2:
                    print("Usage: мандат настроить <вид> [лимит в сутки] [дней]"); return True
                limit = int(words[2]) if len(words) > 2 else None
                days = int(words[3]) if len(words) > 3 else 30
                m = book.configure(words[1], limit, days)
                print(f"  {m['kind']}: до {m['daily_limit']} в сутки, до {m['expires_on']}. "
                      f"Пока НЕ утверждён: мандат утвердить {m['kind']}")
                return True
            if sub in ("утвердить", "approve"):
                if len(words) < 2:
                    print("Usage: мандат утвердить <вид>"); return True
                kind = words[1]
                m = next((x for x in book.status()["mandates"] if x["kind"] == kind), None)
                if m is None or not m["configured"]:
                    print(f"  Сначала: мандат настроить {kind}"); return True
                print(f"  {kind}: {m['what']}")
                print(f"  Лимит: {m['daily_limit']} в сутки. Срок: до {m['expires_on']}. Закон, статья 18.")
                answer = self._ask_owner("Ты, владелец, разрешаешь Симу делать это самому в этих "
                                         "границах? (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    self._say_as_sim("Хорошо, не утверждаю."); return True
                book.approve(kind, confirmed_by_owner=True)
                print(f"  Мандат {kind} утверждён. Остановить всё: мандат стоп")
                return True
            if sub in ("отозвать", "revoke"):
                if len(words) < 2:
                    print("Usage: мандат отозвать <вид>"); return True
                book.revoke(words[1]); print(f"  Мандат {words[1]} отозван.")
                return True
            if sub in ("стоп", "stop"):
                book.stop(" ".join(words[1:])); print("  Стоп-кран: вся автономия по мандатам остановлена.")
                return True
            if sub in ("старт", "start"):
                book.start(confirmed_by_owner=True); print("  Мандаты снова действуют (в своих границах).")
                return True
            print("Usage: мандат | мандат настроить <вид> [лимит] [дней] | мандат утвердить <вид> | "
                  "мандат отозвать <вид> | мандат стоп | мандат старт")
        except (MandateError, ValueError) as exc:
            print(f"  {exc}")
        return True

    def _threshold_currency_warning(self, service_currency):
        """Порог дохода считает только свою валюту: доход сервиса в другой
        валюте в порог не попадёт никогда."""
        income = getattr(self.sym, "income", None)
        threshold = getattr(income, "threshold", None) if income is not None else None
        if not isinstance(threshold, dict) or not threshold.get("currency"):
            return None
        if threshold["currency"] == service_currency:
            return None
        return (f"  [!] Порог дохода в {threshold['currency']}, а сервис берёт {service_currency} — "
                f"оплаты не засчитаются в порог. Поставь порог в {service_currency}: "
                f"порог <сумма> {service_currency}")

    def _cmd_service(self, arg):
        rules = self.sym.service_rules
        sub, _, rest = (arg or "").strip().partition(" ")
        sub = sub.lower(); rest = rest.strip()
        try:
            if sub in ("", "статус", "status"):
                r = rules.get()
                state = ("принимает заказы" if rules.accepting() else
                         "ОСТАНОВЛЕН стоп-краном" if r["stopped"] else "правила не утверждены")
                total, _ = self.sym.autopilot.today_counts()
                print(f"Сервис: {state} (правила {rules.fingerprint()})")
                print(f"  Автономно сегодня: {total} из {r['daily_limit_orders']}, "
                      f"сам — до {r['autonomous_max_chars']} символов"
                      + ("" if r["autonomous"] else " (автономия выключена)"))
                if rules.load_error:
                    print(f"  [!] Файл правил был повреждён: {rules.load_error}")
                if not r["payment_instructions"]:
                    print("  Не указано, как клиенту платить: сервис настроить payment_instructions <текст>")
                if getattr(self.sym, "llm_provider", None) is None:
                    print("  LLM не подключён — автопилот работать не сможет (llm on …)")
                warning = self._threshold_currency_warning(r["currency"])
                if warning:
                    print(warning)
                desk = getattr(self.sym, "service_desk", None)
                if desk is not None:
                    waiting = desk.orders()
                    claims = sum(1 for _, c in waiting if c)
                    print(f"  Приём из шлюза: {'включён' if desk.running() else 'выключен'}; "
                          f"открытых заказов: {len(waiting)}, сообщили об оплате: {claims}")
                print(self.SERVICE_USAGE); return True
            if sub in ("правила", "rules"):
                for key, value in sorted(rules.get().items()):
                    print(f"  {key}: {value}")
                print("  Утверждены: " + ("да" if rules.is_approved() else "нет"))
                return True
            if sub in ("настроить", "set"):
                key, _, value = rest.partition(" ")
                if not key or not value.strip():
                    print("Usage: сервис настроить <ключ> <значение>"); return True
                was = rules.is_approved()
                new = rules.set(key, value.strip())
                print(f"  {key} = {new}")
                if was:
                    print("  Утверждение снято — проверь правила и: сервис утвердить")
                return True
            if sub in ("утвердить", "approve"):
                for key, value in sorted(rules.get().items()):
                    print(f"  {key}: {value}")
                answer = self._ask_owner("Утверждаешь эти правила? Сим будет брать заказы и делать "
                                         "короткие переводы сам в их границах. (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    print("Не утверждено."); return True
                rules.approve(confirmed_by_owner=True)
                print(f"Правила утверждены ({rules.fingerprint()}).")
                return True
            if sub in ("сбои", "failed"):
                desk = getattr(self.sym, "service_desk", None)
                failed = desk.failed_messages() if desk is not None else []
                if rest.lower() in ("повторить", "retry"):
                    print(f"  Возвращено в обработку: {desk.retry_failed() if desk else 0}.")
                    return True
                if not failed:
                    print("  Необработанных сообщений нет."); return True
                print(f"  Не удалось обработать: {len(failed)} (лежат в {desk.failed}).")
                for path in failed[:10]:
                    print(f"    {path.name}")
                print("  Повторить обработку: сервис сбои повторить")
                return True
            if sub in ("доставка", "delivery"):
                desk = getattr(self.sym, "service_desk", None)
                pending = desk.ambiguous_deliveries() if desk is not None else []
                if rest.lower() in ("ок", "ok", "проверено"):
                    print(f"  Отмечено как проверенное: {desk.acknowledge_ambiguous() if desk else 0}.")
                    return True
                if not pending:
                    print("  Спорных доставок нет."); return True
                print(f"  Ответ отправлен повторно после сбоя связи: {len(pending)}. Клиент мог получить "
                      "его дважды; второй экземпляр помечен «(повторная отправка)».")
                for entry in pending[-10:]:
                    when = datetime.fromtimestamp(float(entry.get("at") or 0)).strftime("%d.%m %H:%M")
                    print(f"    {when}  клиент {entry.get('client')}  ({entry.get('error')})")
                print("  Если всё в порядке: сервис доставка ок")
                return True
            if sub in ("журнал", "journal"):
                desk = getattr(self.sym, "service_desk", None)
                board = getattr(desk, "board", None) or getattr(self.sym, "work_board", None)
                missing = board.journal_missing() if board is not None else None
                if missing is None:
                    print("  Журнала у доски работ нет."); return True
                if rest.lower() in ("дописать", "backfill"):
                    if not missing:
                        print("  Дописывать нечего."); return True
                    answer = self._ask_owner(f"Дописать в журнал {len(missing)} пропущенных заказов? "
                                             "Записи будут помечены как поздние. (да / нет)")
                    if str(answer).strip().lower() in ("да", "д", "yes"):
                        print(f"  Дописано: {board.backfill_journal(confirmed_by_owner=True)}.")
                    return True
                if not missing:
                    print("  Все заказы есть в журнале."); return True
                print(f"  Заказов нет в журнале: {len(missing)} ({', '.join(missing[:10])}).")
                print("  Журнал не записался (диск?). Дописать поздние записи: сервис журнал дописать")
                return True
            if sub in ("память", "memory"):
                tm = getattr(self.sym, "translation_memory", None)
                if tm is None:
                    print("  Памяти переводов нет в этой сборке."); return True
                if rest.lower() in ("очистить", "clear"):
                    answer = self._ask_owner("Очистить память переводов? Фразы, проверенные тобой, "
                                             "забудутся. (да / нет)")
                    if str(answer).strip().lower() in ("да", "д", "yes"):
                        print(f"  Забыто фраз: {tm.forget_all()}.")
                    return True
                st = tm.status()
                print(f"  Память переводов: {st['phrases']} проверенных тобой фраз "
                      "(исходник клиента хранится только как хеш).")
                print("  Переводит сама только по мандату translation_memory. Очистить: сервис память очистить")
                return True
            if sub in ("стоп", "stop"):
                rules.stop(rest)
                print("Стоп-кран нажат: автономная работа остановлена. Снова: сервис старт")
                return True
            if sub in ("старт", "start"):
                rules.start()
                print("Сервис снова работает." if rules.accepting() else
                      "Стоп-кран снят, но правила не утверждены: сервис утвердить")
                return True
            if sub in ("проба", "try"):
                return self._service_try(rest)
            if sub in ("заказы", "orders"):
                desk = self.sym.service_desk
                desk.process_inbox()
                items = desk.orders()
                if not items:
                    print("Открытых заказов из шлюза нет.")
                for w, claim in items:
                    paid = f" | клиент сообщил об оплате: {claim['ref']}" if claim else ""
                    who = "автопилот" if w.get("rules_fingerprint") and w["mode"] == "within_rules" else "тебе"
                    print(f"  {self._work_line(w)} ({who}){paid}")
                return True
            if sub in ("оплачено", "paid"):
                parts = rest.split()
                if not parts:
                    print("Usage: сервис оплачено <заказ> [номер платежа]"); return True
                desk = self.sym.service_desk
                w = self.sym.work_board.get(parts[0])
                claim = desk._claims().get(w["work_id"]) or {}
                ref = parts[1] if len(parts) > 1 else claim.get("ref", "")
                price = format_amount(w["price"]["cents"], w["price"]["currency"]) if w["price"] else "?"
                answer = self._ask_owner(f"Ты видишь у себя {price} за заказ {w['work_id']} "
                                         f"(платёж «{ref or '?'}»)? Перевод сразу уйдёт клиенту. (да / нет)")
                if str(answer).strip().lower() not in ("да", "д", "yes"):
                    print("Не подтверждено."); return True
                w = desk.confirm_payment(w["work_id"], ref, confirmed_by_owner=True)
                print(self._work_line(w))
                for line in self._income_summary_lines():
                    print(line)
                return True
            if sub in ("отказать", "decline"):
                work_id, _, reason = rest.partition(" ")
                answer = self._ask_owner(f"Отменить заказ {work_id} и сообщить клиенту? (да / нет)")
                if str(answer).strip().lower() in ("да", "д", "yes"):
                    print(self._work_line(self.sym.service_desk.decline(work_id, reason.strip())))
                else:
                    print("Оставил.")
                return True
            if sub in ("шлюз", "gateway"):
                if not rules.accepting():
                    print("Сначала утверди правила: сервис утвердить"); return True
                self.sym.start_service_desk()
                print(f"Приём заказов включён. Папка шлюза: {self.sym.service_desk.dir}")
                print("Сам бот запускается отдельно (в другой сессии Termux):")
                print("  python -m gateway.telegram_bot --root " + str(self.sym.root))
                return True
        except (ServiceRulesError, WorkError) as exc:
            print(f"[сервис] {exc}"); return True
        print(self.SERVICE_USAGE); return True

    def _service_try(self, rest):
        head, _, text = rest.partition("|")
        langs = head.split()
        if len(langs) != 2 or not text.strip():
            print("Usage: сервис проба <из> <на> | <текст>"); return True
        rules, pilot, board = self.sym.service_rules, self.sym.autopilot, self.sym.work_board
        text = text.strip()
        ok, why = pilot.decide("translation", len(text), client="owner-test")
        meta = {"src": langs[0].lower(), "dst": langs[1].lower(), "client": "owner-test"}
        if ok:
            w = board.create("translation", text, mode="within_rules", origin="owner",
                             rules_fingerprint=rules.fingerprint(), meta=meta, title="проба автопилота")
            w = pilot.run(w["work_id"])
        else:
            print(f"  Сам не возьмётся: {why}")
            w = board.create("translation", text, origin="owner", meta=meta, title="проба (владельцу)")
        print(self._work_line(w))
        if w["status"] in ("verified", "result_ready"):
            print("--- перевод ---"); print(self._preview(board.read_result(w["work_id"]), limit=1500))
            back = getattr(pilot, "last_back_translation", None) if ok else None
            if back:
                print("--- обратный перевод (для проверки смысла) ---")
                print(self._preview(back.encode("utf-8"), limit=1500))
        if w["status"] == "verified":
            print(f"  Проверки пройдены: {', '.join(w['proof']['checks'])} — клиенту ушло бы сразу.")
        elif w["mode"] == "with_owner" and ok:
            last = w["history"][-1].get("reason", "")
            print(f"  Автопилот передал тебе: {last}")
        return True

    # ---------------------------------------------------- перенос на новое устройство

    TRANSFER_USAGE = """Перенос Сима на новое устройство (ноутбук, другой телефон):
  перенос                     — состояние
  перенос выгрузить [файл]    — на СТАРОМ устройстве: весь Сим в один зашифрованный файл
  перенос отменить            — если перенос не удался: снова работать здесь
На НОВОМ устройстве, до первого запуска:
  python symbiont_core.py --import-transfer <файл>"""

    def _read_secret(self, prompt):
        import getpass
        try:
            return getpass.getpass(prompt)
        except (EOFError, KeyboardInterrupt):
            print()
            return ""

    def _default_transfer_path(self):
        stamp = time.strftime("%Y%m%d_%H%M")
        downloads = Path(os.path.expanduser("~/storage/downloads"))
        base = downloads if downloads.is_dir() else Path.cwd()
        return base / f"sim_transfer_{stamp}.symtr"

    def _cmd_transfer(self, arg):
        sub, _, rest = (arg or "").strip().partition(" ")
        sub = sub.lower()
        if sub in ("", "статус", "status"):
            info = getattr(self.sym, "transferred_out", None)
            if info:
                print(f"Передан {str(info.get('at', '?'))[:16]}, файл: {info.get('archive', '?')}")
                print("Здесь только чтение. Если перенос не удался — «перенос отменить».")
            else:
                print("Сим работает на этом устройстве.")
            print(self.TRANSFER_USAGE); return True
        if sub in ("выгрузить", "export"):
            if getattr(self.sym, "transferred_out", None):
                print("[перенос] Уже выгружен. Повторить можно после «перенос отменить»."); return True
            if not self.require_primary():
                return True
            out = self._user_path(rest) if rest.strip() else self._default_transfer_path()
            print("После выгрузки Сим на этом устройстве перейдёт в режим «только чтение»,")
            print("а работать будет там, куда ты его загрузишь. Пароль придумай сам и запомни:")
            print("без него файл не открыть. Не пиши пароль в чат и никому его не показывай.")
            answer = self._ask_owner(f"Выгрузить Сима в {out}? (да / нет)")
            if str(answer).strip().lower() not in ("да", "д", "yes"):
                print("Отменено."); return True
            first = self._read_secret("Пароль переноса (не виден при вводе): ")
            second = self._read_secret("Повтори пароль: ")
            if first != second:
                print("[перенос] Пароли не совпали. Ничего не выгружено."); return True
            try:
                manifest = self.sym.transfer_export(out, first)
            except transfer_module.TransferError as exc:
                print(f"[перенос] {exc}"); return True
            print(f"Готово: {out} ({len(manifest['files'])} файлов).")
            print("Перенеси файл на новое устройство и там, ДО первого запуска:")
            print(f"  python symbiont_core.py --import-transfer {out.name}")
            print("Здесь Сим теперь только для чтения.")
            return True
        if sub in ("отменить", "cancel"):
            if not getattr(self.sym, "transferred_out", None):
                print("Отменять нечего — Сим работает здесь."); return True
            answer = self._ask_owner(
                "Отменить перенос и снова работать на этом устройстве? Делай это, ТОЛЬКО если "
                "на новом устройстве Сим не загружен или ты его удалил — иначе будет два Сима. (да / нет)")
            if str(answer).strip().lower() in ("да", "д", "yes"):
                self.sym.transfer_cancel()
                print("Перенос отменён. Сим снова работает здесь.")
            else:
                print("Оставил как есть.")
            return True
        print(self.TRANSFER_USAGE); return True

    def _cmd_verify(self, arg):
        valid, count = self.sym.journal.verify()
        print(f"Journal {'OK' if valid else 'FAILED'}: {count} events"); return True

    def _cmd_speak(self, arg):
        if not arg: print("Usage: speak <text>"); return True
        if not self.require_permission("device_speak"): return True
        if BODY is not None and BODY.speak(arg): print(f"Произнесено: {arg}")
        else: print("Тело не поддерживает голос.")
        return True

    def _cmd_listen_mic(self, arg):
        if not self.require_permission("microphone"): return True
        if BODY is None: print("Тело не подключено."); return True
        text = BODY.listen()
        if text:
            print(f"Услышано: {text}")
            self.sym.remember(text, kind="dialog", importance=5)
            self.sym.mind.think(text)
        else: print("Тишина.")
        return True

    def _cmd_notify(self, arg):
        if not arg: print("Usage: notify <text>"); return True
        if not self.require_permission("device_notify"): return True
        if BODY is not None and BODY.notify("Сим", arg): print("Уведомление отправлено.")
        else: print("Уведомления недоступны.")
        return True

    def _cmd_sensor(self, arg):
        if not self.require_permission("sensor_read"): return True
        if BODY is None: print("Тело не подключено."); return True
        print(json.dumps(BODY.sensor(arg or "accelerometer"), ensure_ascii=False, indent=2))
        return True

    def _cmd_location(self, arg):
        if not self.require_permission("location_read"): return True
        if BODY is None: print("Тело не подключено."); return True
        print(json.dumps(BODY.location(), ensure_ascii=False, indent=2))
        return True

    def _cmd_vibrate(self, arg):
        if not self.require_permission("device_vibrate"): return True
        if BODY is not None and BODY.vibrate(200): print("Вибрация.")
        else: print("Вибрация недоступна.")
        return True

    def _cmd_body_info(self, arg):
        if BODY is None: print("Тело не подключено.")
        else: print(json.dumps(BODY.info(), ensure_ascii=False, indent=2))
        return True

    def _converse(self, raw):
        # Если не команда — как разговор
        result = self.sym.converse(raw)
        links = result["links"]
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
  знакомство          — познакомиться (или обновить ответы)
  обо мне             — что я знаю о тебе с твоих слов; «обо мне забыть N»
  закон               — соблюдаю ли я Закон; «закон 8» — статья; «закон утвердить»; «закон проверить»
  мышление            — SCE: наблюдать, думать, связи, сценарии, стратегии, эксперименты (мышление помощь)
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
  сеть [старт|стоп]   — P2P: состояние, запустить после разрешений, остановить
  мандат [настроить|утвердить|отозвать|стоп|старт] — автономия по Закону, статья 18
  память2 [вопрос]   — что сделал бы Memory V2 с твоей памятью (только чтение)
  peers / quest <t>|<d>|<r>|<peer>|<rank>
  tools / tool <name> / decide <s>|<o1>|<o2>
  sync — snapshot памяти
  restore <12 слов>
  llm status|on|off|models
  memory-integrity status
  pgi                 — диагностический снимок PGI (без сохранения)
  pgi transition      — проверка перехода MemoryVault -> EventJournal (без сохранения)
  pgi forecast        — записать прогнозы сценариев и подвести итоги (пишет pgi/forecasts.jsonl)
  pgi learning        — статистика прогнозов и проверка журнала (только чтение)
  pgi immune          — проверка цепочки EventJournal -> ImmuneMemory -> SIS (без сохранения)
  pgi continuity      — проверка зеркала EventJournal -> SCA-1 Shadow (без сохранения)
  pgi permissions     — проверка разрешений PermissionGate -> журнал / SMSA (без сохранения)
  pgi all             — все проверки цепочек подряд (без сохранения)
  pgi validate <файл> — проверка исправления во временных копиях (по подтверждению)
  tsk status          — состояние корня доверия TSK (только чтение)
  tsk enable          — включить TSK (из secret.key, фраза — по желанию; один раз)
  memory-integrity baseline confirm — создать исходный манифест (однократно)
  immunity scan       — сканирование активной защиты
  immunity pgi        — записать находки PGI в иммунную память (как подозрения)
  immunity drill      — учебный полигон: сбои на копиях данных (по подтверждению)
  immunity p2p        — P2P-полигон: атаки на временную копию сети (по подтверждению)
  доход [список | <сумма> <валюта> <платёж> [заметка]] — реальный доход
  порог [<сумма> <валюта> [дней]] — цель дохода (по умолчанию 4 USD за 14 дн.)
  работа [помощь]     — заказы: новая → начать → результат → проверить → сдать → оплачено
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

def startup_failure_message(exc, root):
    """Plain-words explanation when Symbiont refuses to start on damaged data."""
    text = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, IdentityError) or "Identity" in type(exc).__name__:
        what = "личность Сима (identity.json / secret.key) повреждена или неполна"
    elif "EventJournal" in str(exc):
        what = "журнал событий (events.log) повреждён, обрезан или удалён"
    elif "memory.sqlite3" in str(exc):
        what = "память Сима (memory.sqlite3) пропала или повреждена"
    elif "malformed" in str(exc) or "DatabaseError" in text:
        what = "одна из баз данных повреждена"
    else:
        what = "данные Сима не прошли проверку при запуске"
    return "\n".join([
        "",
        "[СТОП] Сим не запущен: " + what + ".",
        "  Ничего не перезаписано и не создано заново — так задумано,",
        "  чтобы история и личность не подменились пустыми.",
        f"  Папка данных: {root}",
        f"  Подробности: {text[:300]}",
        "  Что делать: восстанови папку данных из резервной копии,",
        "  а повреждённую сохрани отдельно — она может понадобиться для разбора.",
        "",
    ])


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--root", default=str(ROOT_DIR))
    parser.add_argument("--restore", default=None)
    parser.add_argument("--tui", action="store_true",
                        help="терминальный интерфейс с вкладками (нужно: pip install textual)")
    parser.add_argument("--import-transfer", default=None,
                        help="загрузить Сима из файла переноса (.symtr) в пустую папку данных")
    args = parser.parse_args()

    if args.import_transfer:
        import getpass
        try:
            passphrase = getpass.getpass("Пароль переноса: ")
            manifest = transfer_module.import_symbiont(args.import_transfer, Path(args.root), passphrase)
        except transfer_module.TransferError as exc:
            print(f"[перенос] {exc}")
            raise SystemExit(2)
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(1)
        print(f"Сим загружен: {len(manifest['files'])} файлов, выгружен {str(manifest.get('created_at', ''))[:16]}.")
        print("Это устройство теперь главное. Запусти: python symbiont_core.py")
        return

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

    try:
        sym = Symbiont(Path(args.root))
    except Exception as exc:
        print(startup_failure_message(exc, Path(args.root)))
        raise SystemExit(2)
    if args.tui:
        try:
            from ui import tui
        except ImportError:
            sym.close()
            print("Для интерфейса нужна библиотека Textual: pip install textual")
            raise SystemExit(2)
        tui.run(sym)
        return
    Shell(sym).run()


if __name__ == "__main__":
    main(
)
