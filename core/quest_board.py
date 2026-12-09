"""Quest board subsystem (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import math
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.constants import BATTERY_MIN, CURRENCY
from core.utils import now_iso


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
