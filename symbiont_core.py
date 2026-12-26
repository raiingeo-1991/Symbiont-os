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
from types import SimpleNamespace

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
    from core.sss.evidence_cursor import EvidenceDelivery, STARTUP_CATCH_UP_LIMIT
except Exception:
    EvidenceDelivery = None
    STARTUP_CATCH_UP_LIMIT = 0

try:
    from core.sss.sar_shadow import SARShadow
except Exception:
    SARShadow = None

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
    from core.body import PermittedBody, get_body
    BODY = get_body()
except Exception:
    BODY = None
    PermittedBody = None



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
from core.body_registry import Bodies, this_device  # noqa: E402,F401
import core.body_registry as _body_registry  # noqa: E402
_body_registry.set_hardware_body_getter(lambda: BODY)  # late-bound: reads this module's BODY
from core.agent_profile import AgentProfile  # noqa: E402,F401
from core.owner_profile import OwnerProfile  # noqa: E402,F401
from core.onboarding import Onboarding, extract_name, style_for  # noqa: E402,F401
from core import hearing  # noqa: E402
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
from core import provenance as _provenance  # noqa: E402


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

# CognitiveEngine (мышление Сима) живёт в core/cognition.py.
from core.cognition import CognitiveEngine  # noqa: E402,F401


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

import core.symbiont as _symbiont_parts  # noqa: E402
_symbiont_parts.bind_core(sys.modules[__name__])
from core.symbiont.immunity import ImmunityMixin  # noqa: E402
from core.symbiont.lifecycle import LifecycleMixin  # noqa: E402
from core.symbiont.memory import MemoryMixin  # noqa: E402
from core.symbiont.llm import LLMMixin  # noqa: E402
from core.symbiont.tsk import TSKMixin  # noqa: E402


class Symbiont(ImmunityMixin, LifecycleMixin, MemoryMixin, LLMMixin, TSKMixin):
    def __init__(self, root=ROOT_DIR, show_recovery_phrase=True):
        """Сборка Симбионта по шагам. Порядок шагов важен — см. описание каждого шага."""
        self._init_foundation(root)
        self._init_immune_memory()
        self._init_identity()
        self._init_owner_and_law()
        self._init_permissions_and_bodies()
        self._init_memory()
        self._init_mind()
        self._init_economy()
        self._init_smsa()
        self._init_quests()
        self._init_tsk()
        self._init_network()
        self._init_tools_and_sync()
        self._init_canaries()
        self._init_adaptive_immunity()
        self.llm_provider = None
        self._load_llm_config()
        self.started_at = now_iso()
        self.journal.append("symbiont.initialized",
                            {"version": CORE_VERSION, "id": self.identity.id()})
        # SAR в режиме тени (WP-SAR): оценивает уже существующие проверки и пишет
        # смену состояния в журнал. Полномочий нет: ничего не блокирует и не разрешает.
        self.sar_shadow = None
        self.sar_shadow_error = None
        if SARShadow is not None:
            try:
                self.sar_shadow = SARShadow(self, events=self.__dict__.pop("_start_events", None))
                self.sar_shadow.evaluate()
            except Exception as exc:
                self.sar_shadow_error = f"{type(exc).__name__}: {exc}"
        if show_recovery_phrase and self.identity.recovery_phrase:
            print("\n" + "!" * 60)
            print("  ЗАПИШИ RECOVERY PHRASE (больше не покажется):")
            print(f"  {self.identity.recovery_phrase}")

    def _init_foundation(self, root):
        """Шаг 1 из 13. Папка данных, флаги остановки, журнал событий."""
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)      # память и ключи — не для других пользователей компьютера
        except OSError:
            pass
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
        self.evidence_delivery_error = None
        self.journal = EventJournal(self.root / "events.log")
        journal = self.journal

        def _record_provenance_refusal(gate, origin):
            # A refused order from outside is security evidence (domain
            # "security."), so the immune system sees every attempt.
            journal.append("security.provenance.refused",
                           {"gate": str(gate), "origin": str(origin or "unlabeled")})

        self._provenance_refusal_listener = _record_provenance_refusal
        _provenance.add_refusal_listener(_record_provenance_refusal)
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

    def _init_immune_memory(self):
        """Шаг 2 из 13. Иммунная память и SIS. Может намеренно остановить запуск (StartupIntegrityError)."""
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

        # Курсор доставки доказательств (WP-SAR-03.4): догоняет события, которые
        # слушатель не смог записать, и честно говорит, где доставка встала.
        # Без полномочий: только доставка в ImmuneMemory/SIS, ничего не пропускает.
        self.evidence_delivery = None
        if EvidenceDelivery is not None:
            try:
                self.evidence_delivery = EvidenceDelivery(
                    self.root / "immune_evidence.cursor.json",
                    self.journal,
                    lambda: self.immune_memory,
                    lambda: self.sis_integrity,
                )
                self.evidence_delivery.catch_up(max_events=STARTUP_CATCH_UP_LIMIT)
            except Exception as exc:
                self.evidence_delivery_error = f"{type(exc).__name__}: {exc}"

    def _init_identity(self):
        """Шаг 3 из 13. Личность, NodeIdentity (до SCA-1: иначе Shadow примет HMAC за Ed25519), Shadow непрерывности."""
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

    def _init_owner_and_law(self):
        """Шаг 4 из 13. Профиль, владелец, Закон, устройства, перенос, когнитивное состояние."""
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

    def _init_permissions_and_bodies(self):
        """Шаг 5 из 13. Единственный PermissionGate — до тел и жизненного цикла SCA-1."""
        # One authoritative gate is created before Body/SCA-1 lifecycle wiring.
        self.permissions = PermissionGate()
        # Keep the authoritative Core capability transitions auditable even
        # when the optional SMSA compatibility facade is disabled.
        self.permissions.add_listener(self._record_security_capability_change)
        self.permissions.add_listener(self._stop_what_lost_permission)
        self.body = PermittedBody(lambda: BODY, self.permissions.check) if PermittedBody is not None else None
        self.bodies = Bodies(self.root / "bodies.json", default_body=this_device())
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

    def _init_memory(self):
        """Шаг 6 из 13. MemoryVault, целостность памяти, Memory V2."""
        self._guard_memory_store(self.root / "memory.sqlite3")
        self.memory = MemoryVault(self.root / "memory.sqlite3", self.journal)

        # Memory Integrity: read-only контроль целостности MemoryVault.
        # MemoryVault остаётся источником истины.
        self.memory_integrity = None
        if MemoryIntegrity is not None:
            # Seal key: derived from the SIS anchor key (Law, art. 6 addition —
            # memory is checked by independent SIS evidence, not only by its
            # own unkeyed hash chain). Without its key the seal cannot be checked.
            seal_key = self.sis_key("memory-integrity-seal/1")
            self.memory_integrity = MemoryIntegrity(
                self.memory,
                self.root / "memory.integrity.json",
                seal_key=seal_key,
                seal_required=self._memory_seal_attested,
            )
            # Unconfirmed external records remain in the canonical Vault for
            # review/export, but are not eligible for cognitive retrieval.
            # Records changed behind the Symbiont's back are not used either.
            self.memory.set_excluded_memory_ids_provider(self._untrusted_memory_ids)
            # The owner decided to forget, but the power went out before the deletion.
            try:
                self.memory.forget(self.memory_integrity.unfinished_forgetting())
            except Exception:
                pass        # a broken ledger is reported by the status below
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

    def _init_mind(self):
        """Шаг 7 из 13. Мышление, сторож правил, фоновые работники (созданы, не запущены), SCE, ночной работник."""
        self.context = ContextBus()
        self.context.on_fault = lambda topic, module, exc: self.journal.append(
            "context.exchange_failed", {"topic": topic, "module": module, "error_type": type(exc).__name__})
        self.mind = CognitiveEngine(
            self.memory,
            self.context,
            self.journal,
            memory_v2=self.memory_v2,
        )
        self.mind.profile = self.profile
        self.mind.owner = self.owner
        self.mind.forget_records = self.forget_memories
        # Rule watcher: a new fact or rule is checked against the owner's rules at once.
        self._rule_alerts = []
        self._rule_alert_keys = set()
        self.memory.add_record_listener(self._watch_rules)
        self.memory.add_record_listener(self.mind.aliases.add)
        if self.mind.shelves is not None:
            self.memory.add_record_listener(self.mind.shelves.add)
        self._restore_meaning()
        self.mind.state = self.state
        self.proactive_worker = ProactiveWorker(self.mind, self.journal)
        self.background_lifecycle = (
            BackgroundLifecycle() if BackgroundLifecycle is not None else None
        )
        if self.background_lifecycle is not None:
            self.background_lifecycle.register(
                "proactive_worker", self.proactive_worker.stop
            )
            if self.mind.habits is not None:
                self.background_lifecycle.register("habits", self.mind.habits.stop)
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
                llm=self.guarded_llm,
                journal=self.journal,
            )
            self.sce.store.silence(self.memory.forgotten_ids())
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
        self.listener = AmbientListener(self.mind, self.memory, self.journal,
                                        allowed=lambda: self.permissions.check("ambient_listen"))
        if self.background_lifecycle is not None:
            self.background_lifecycle.register("ambient_listener", self.listener.stop)

    def _init_economy(self):
        """Шаг 8 из 13. Экономика, доход, работа, правила сервиса, мандаты, автопилот, стойка заказов."""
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
                                   self.guarded_llm, self.journal)
        self.translation_memory = TranslationMemory(self.root / "translation_memory.json")
        self.service_desk = ServiceDesk(self.root, self.service_rules, self.work_board,
                                        self.autopilot, self.income, self.journal,
                                        mandates=self.mandates, memory=self.translation_memory)

    def _init_smsa(self):
        """Шаг 9 из 13. SMSA (зеркало разрешений) и SecureSettlement."""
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

    def _init_quests(self):
        """Шаг 10 из 13. Соседи и доска квестов (узкий контекст с поздней привязкой)."""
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

    def _init_tsk(self):
        """Шаг 11 из 13. TSK: только проверенное состояние, закреплённое в журнале."""
        # TSK is optional and non-destructive:
        # Load only an existing, integrity-checked TSK state that matches the
        # fingerprint pinned in the verified EventJournal when TSK was enabled.
        # Never derive a TSK identity implicitly; enabling is an owner action
        # (enable_tsk_from_phrase).
        self.tsk = None
        self.tsk_initialization_error = None
        self.tsk_seal_state = None
        if TrustedSecurityKernel is not None:
            try:
                tsk_state_path = self.root / "tsk_state.json"
                if tsk_state_path.exists():
                    candidate = TrustedSecurityKernel(root=self.root, auto_create=False)
                    candidate._load_state()
                    self._verify_tsk_pin(candidate)
                    self._check_tsk_seal()
                    candidate.state_observer = self._write_tsk_seal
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

    def _init_network(self):
        """Шаг 12 из 13. P2P (узкий контекст с поздней привязкой) и проверка безопасности перед сетью."""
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

    def _init_canaries(self):
        """Канарейки (идея 4): выводятся из ключа SIS; без ключа их нет."""
        self.canaries = None
        self.canary_error = None
        try:
            from core.canaries import PURPOSE, CanaryWatch, derive_canaries
            key = self.sis_key(PURPOSE)
            if key is None:
                self.canary_error = "нет ключа SIS"
                return
            self.canaries = CanaryWatch(derive_canaries(key), on_trip=self._on_canary_trip)
            if self.canaries.plant_bait(self.root):
                self.journal.append("canary.planted", {"bait": "file"})
            if getattr(self, "p2p", None) is not None:
                self.p2p.canary_watch = self.canaries
            if getattr(self, "service_desk", None) is not None:
                self.service_desk.canary_watch = self.canaries
        except Exception as exc:
            self.canaries = None
            self.canary_error = type(exc).__name__

    def _init_adaptive_immunity(self):
        """Приобретённый иммунитет (идея 3): учится на отказах дверей, меток и канареек."""
        self.adaptive_immunity = None
        try:
            from core.adaptive_immunity import AdaptiveImmunity

            def trusted_addresses():
                tsk = getattr(self, "tsk", None)
                out = set()
                for peer in self.peers.list_all():
                    node_id = getattr(peer, "node_id", "")
                    if tsk is not None and node_id and tsk.is_trusted(node_id):
                        out.add(str(peer.address))
                return out

            learner = AdaptiveImmunity(
                self.root, self.journal, mandates=getattr(self, "mandates", None),
                p2p=getattr(self, "p2p", None), trusted_addresses=trusted_addresses,
                on_proposal=self._tell_about_attack,
            )
            # Журнал читается один раз на двоих: его же ждёт SAR.
            self._start_events = self.journal.all_events()
            try:
                learner.replay(self._start_events)
            except Exception as exc:
                learner.last_error = f"replay: {type(exc).__name__}: {exc}"
            self.journal.add_listener(learner.observe)
            self.adaptive_immunity = learner
            lifecycle = getattr(self, "background_lifecycle", None)
            if lifecycle is not None:
                lifecycle.register("adaptive_immunity", learner.stop)
        except Exception as exc:
            self.adaptive_immunity = None
            self.adaptive_immunity_error = type(exc).__name__

    def _tell_about_attack(self, proposal):
        """Узнанная атака идёт владельцу тем же путём, что и остальные тревоги иммунитета."""
        from core.adaptive_immunity import what_happened
        self.immunity_worker._alert("attack", {"what": what_happened(proposal), "pattern": proposal["pattern"],
                                               "before": self.attack_history(proposal)})

    def attack_history(self, proposal):
        """Что иммунная память помнит о такой же атаке: сколько раз была, когда в последний раз, что решил владелец.

        None — такого ещё не было.
        """
        try:
            before = [item["details"] for item in self.immune_memory.list_evidence(incident_id=proposal["signature"])
                      if item["source_event_type"] == "immune.antibody.proposed"
                      and item["details"]["payload"]["proposal"] != proposal.get("id")
                      and item["details"]["payload"].get("origin") == "SELF"]
            if not before:
                return None
            verdicts = [item["details"]["payload"]["status"] for alarm in before
                        for item in self.immune_memory.list_evidence(incident_id=alarm["payload"]["proposal"])]
            return {"times": len(before), "last": before[-1]["at"], "verdict": verdicts[-1] if verdicts else None}
        except Exception as exc:                    # память выключена или испорчена: тревога важнее
            return {"error": type(exc).__name__}

    def _on_canary_trip(self, kinds, where, direction):
        # Only the kinds and the place: the canary value itself is never logged.
        self.journal.append("security.canary.tripped", {
            "kinds": list(kinds), "where": str(where), "direction": str(direction),
        })

    def canary_status(self):
        watch = getattr(self, "canaries", None)
        tripped = 0
        try:
            tripped = sum(1 for e in self.journal.all_events()
                          if e.get("type") == "security.canary.tripped")
        except Exception:
            pass
        return {
            "enabled": watch is not None,
            "error": getattr(self, "canary_error", None),
            "bait_present": (self.root / "secret.key.bak").exists(),
            "tripped_events": tripped,
        }

    def _init_tools_and_sync(self):
        """Шаг 13 из 13. Инструменты и синхронизация памяти."""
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
                {"capability": str(capability), "enabled": bool(enabled),
                 "origin": _provenance.describe()},
            )
        except Exception:
            # A journal failure is surfaced by SecurityBootstrap as critical;
            # never grant or revoke a capability based on observer success.
            pass
        if str(capability) == "external_ai":
            if enabled:
                # Granting this capability is an explicit owner action. Only now
                # may a previously saved remote provider be reattached.
                if getattr(self, "llm_provider", None) is None:
                    self._load_llm_config()
            else:
                # Revocation must take effect immediately for cognition, SCE,
                # tools and workers, while preserving the owner's saved config.
                detach = getattr(self, "_detach_remote_llm", None)
                if callable(detach):
                    detach(reason="owner_permission_denied")

    def _stop_what_lost_permission(self, capability, enabled):
        """Отозванное разрешение останавливает и то, что уже работает (Закон, статья 1), а не только новые запуски."""
        if enabled:
            return
        worker = {"network_send": "p2p", "network_receive": "p2p", "ambient_listen": "listener"}.get(str(capability))
        part = getattr(self, worker, None) if worker else None
        if part is not None and (part.running if worker == "p2p" else part.is_active()):
            part.stop()

    def _sync_all_permissions_to_smsa(self):
        for core_cap, value in self.permissions.snapshot().items():
            self._sync_permission_to_smsa(core_cap, value)


    # ---------- start-up integrity: no silent fresh starts ----------

    # ---------- TSK: owner-enabled root of trust ----------

    RULE_WATCH_KINDS = frozenset({"rule", "general", "fact", "observation", "state", "event", "status"})

    def hear(self, samples, rate):
        """Звук вокруг: что это и что из этого следует по правилам владельца («если разбилось стекло, то …»).

        Ни звука, ни того, что услышано, на диске не остаётся (Закон, статья 9).
        """
        sound = hearing.recognize(samples, rate)
        if sound.kind not in ("", "тихо"):
            self.listener.notice(sound.text)
            self._watch_rules(SimpleNamespace(text=sound.text, kind="observation", source="sensor", created_at=now_iso(),
                                              memory_id="sound-" + uuid.uuid4().hex), passing=True)
        return sound

    def _watch_rules(self, record, passing=False):
        """Сторож правил: только сообщает владельцу, ничего не делает в мире. passing — в памяти этого нет: звук."""
        if local_reasoning_engine is None:
            return
        kind = str(getattr(record, "kind", "")).lower()
        if kind not in self.RULE_WATCH_KINDS or str(getattr(record, "source", "")).lower() == "symbiont":
            return  # dialog is answered in the reply itself by think()
        alerts = local_reasoning_engine.alerts_for_record(
            self.mind._reasoning_records() + ([record] if passing else []), getattr(record, "memory_id", None),
            meant=self.mind.told_by_modules("meant"))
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
                    self.body.notify("Сим", alert["text"][:200])
            except Exception:
                pass

    def pop_rule_alerts(self):
        alerts, self._rule_alerts = list(self._rule_alerts), []
        return alerts

    PGI_RECORDED_STATUSES = ("DEVIATION", "VIOLATION", "SUSPECTED")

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

    # ------------------------------------------------ лечение: Сим пишет тесты для своих дыр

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

# ============================================================
# SHELL
# ============================================================

# Shell (команды владельца) живёт в ui/shell.py. Имя symbiont_core.Shell
# сохраняется для tests, scripts и ui/tui.py.
import ui.shell as _shell_module  # noqa: E402
_shell_module.bind_core(sys.modules[__name__])
from ui.shell import Shell, _integration_probe  # noqa: E402,F401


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
        assert sym.listener.start() is False        # без разрешения не слушает
        sym.permissions.allow("ambient_listen"); sym.listener.start(); assert sym.listener.is_active() is True
        sym.permissions.deny("ambient_listen"); assert sym.listener.is_active() is False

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
        "  Что делать: восстанови Сима из копии (файл sim_kopiya_….symtr):",
        "    python symbiont_core.py --restore-copy <файл>",
        "  Нынешняя папка при этом не сотрётся, а отодвинется в сторону.",
        "",
    ])


def _agree_to_copy(found, here):
    """Показать, кто в копии. Чужого Сима ставить вместо своего — только после отдельного «да»."""
    from core.utils import terminal_safe
    print(f"В копии: записей в памяти {found['memories']}, событий в журнале {found['events']}, "
          f"сделана {terminal_safe(str(found['created_at']))[:16]} (UTC).")
    if not here or here == found["symbiont_id"]:
        return True
    print("ВНИМАНИЕ: это ДРУГОЙ Сим, не твой. Его память, правила и личность собрал тот, кто сделал файл.")
    print(f"  здесь живёт {terminal_safe(here)}, в копии {terminal_safe(str(found['symbiont_id']))}")
    return input("Поставить чужого Сима вместо своего? (да / нет): ").strip().lower() in ("да", "yes")


def restore_copy(archive, root):
    """--restore-copy: вернуть Сима из копии, даже если нынешний не запускается."""
    import getpass
    from core.utils import terminal_safe
    try:
        if root.exists() and any(root.iterdir()):
            print(f"В {root} уже есть данные. Они не сотрутся: папка будет переименована,")
            print("а на её место встанет Сим из копии. Всё, что рассказано после копии, останется")
            print("только в переименованной папке. Сначала закрой Сима, если он запущен.")
            if input("Продолжить? (да / нет): ").strip().lower() not in ("да", "д", "yes"):
                print("Отменено, ничего не изменилось.")
                return
        passphrase = getpass.getpass("Пароль копии: ")
        print("Проверяю копию пробным запуском…")
        manifest, aside = transfer_module.restore_backup(Path(archive).expanduser(), root, passphrase, _agree_to_copy)
    except (transfer_module.TransferError, OSError) as exc:
        print(f"[копия] {exc}")
        print("Нынешняя папка данных не изменена.")
        raise SystemExit(2)
    except (EOFError, KeyboardInterrupt):
        print()
        raise SystemExit(1)
    print(f"Сим восстановлен из копии от {terminal_safe(str(manifest.get('created_at', '')))[:16]} (UTC).")
    if aside is not None:
        print(f"Прежняя папка: {aside}. Не запускай Сима из неё: их станет двое.")
    print("Запусти: python symbiont_core.py")


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--root", default=str(ROOT_DIR))
    parser.add_argument("--restore", default=None)
    parser.add_argument("--tui", action="store_true",
                        help="терминальный интерфейс с вкладками (нужно: pip install textual)")
    parser.add_argument("--web", action="store_true",
                        help="чат и консоль разработчика в браузере (только с этого устройства)")
    parser.add_argument("--port", type=int, default=8765,
                        help="порт для --web (по умолчанию 8765)")
    parser.add_argument("--import-transfer", default=None,
                        help="загрузить Сима из файла переноса (.symtr) в пустую папку данных")
    parser.add_argument("--restore-copy", default=None, metavar="ФАЙЛ",
                        help="восстановить Сима из копии, сделанной командой «копия»")
    args = parser.parse_args()

    if args.restore_copy:
        restore_copy(args.restore_copy, Path(args.root))
        return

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
    if args.web:
        from ui import web
        web.run(sym, sys.modules[__name__], port=args.port)
        return
    Shell(sym).run()


if __name__ == "__main__":
    main(
)
