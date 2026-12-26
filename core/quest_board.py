"""Quest board subsystem (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.constants import BATTERY_MIN, CURRENCY
from core.utils import now_iso
from core.provenance import PEER as _PEER, acting_as as _acting_as, guard as _provenance_guard


@dataclass
class Quest:
    quest_id: str; title: str; description: str; reward: float; creator: str
    status: str = "open"; assignee: Optional[str] = None
    created_at: str = field(default_factory=now_iso)
    completed_at: Optional[str] = None
    required_rank: str = ""
    # Этап 2: квест — это список действий-Work. У делегированного квеста одно
    # действие (work_id), у собственного — шаги (steps).
    work_id: Optional[str] = None
    steps: List[str] = field(default_factory=list)
    result_sha256: Optional[str] = None
    verified_at: Optional[str] = None


# Статусы квеста. «verified» отдельно от «result_ready» — Закон, ст. 14:
# записанный результат ещё не доказанный, награда — только за проверенный.
QUEST_STATUS_RU = {
    "open": "открыт",
    "result_ready": "результат ждёт твоей проверки",
    "verified": "проверен, ждёт выплаты соседу",
    "completed": "выполнен и оплачен",
    "rejected": "результат отклонён, награда возвращена",
    "failed": "сосед недоступен, награда возвращена",
    "frozen": "заморожен — нужен разбор",
}
QUEST_TASK_KIND = "quest_task"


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
    # Этап 2 (необязательно для старых контекстов): доска работ Work.
    work_board: Callable[[], Any] = lambda: None


class QuestBoard:
    def __init__(self, context: QuestBoardContext):
        if not isinstance(context, QuestBoardContext):
            raise TypeError("QuestBoard requires QuestBoardContext")
        self.context = context
        self.lock = threading.RLock(); self.quests: Dict[str, Quest] = {}
        self._incoming_lock = threading.RLock()
        self._quests_path = None
        self._quests_error = None
        self._incoming_status = {}
        self._incoming_history_error = None
        self._pending_results: Dict[str, str] = {}
        journal_path = self.context.journal_path()
        self._incoming_db_path = (
            Path(str(journal_path) + ".incoming.sqlite3")
            if journal_path is not None else None
        )
        if journal_path is not None:
            self._quests_path = Path(str(journal_path) + ".quests.json")
            self._load_quests()
        try:
            if self._incoming_db_path is None:
                raise RuntimeError("durable quest claim storage requires a file-backed EventJournal")
            self._incoming_db_path.parent.mkdir(parents=True, exist_ok=True)
            self._prepare_incoming_db()
            self._sync_incoming_status_from_journal()
        except Exception as exc:
            self._incoming_history_error = f"{type(exc).__name__}: {exc}"

    def _prepare_incoming_db(self, patience=15.0):
        """Завести таблицу заданий, даже если в ту же секунду это делает другой процесс.

        Смену режима журнала SQLite при занятой базе не ждёт, а сразу отвечает «database is locked», сколько бы ни
        стоял timeout. Один такой ответ при запуске — и Сим до перезапуска отказывался от всех чужих заданий.
        """
        until = time.monotonic() + patience
        while True:
            db = sqlite3.connect(str(self._incoming_db_path), timeout=patience)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS incoming_quests ("
                    "quest_id TEXT PRIMARY KEY, "
                    "status TEXT NOT NULL CHECK(status IN ('started','done')), "
                    "updated_at TEXT NOT NULL)"
                )
                db.commit()
                return
            except sqlite3.OperationalError as exc:
                if not re.search(r"locked|busy", str(exc)) or time.monotonic() >= until:
                    raise
            finally:
                db.close()
            time.sleep(0.02)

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

    # ------------------------------------------------------------ persistence (этап 2)

    def _load_quests(self):
        path = self._quests_path
        if path is None or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            known = {f.name for f in fields(Quest)}
            for item in data.get("quests", []):
                q = Quest(**{k: v for k, v in item.items() if k in known})
                if q.status not in QUEST_STATUS_RU:
                    raise ValueError(f"unknown quest status {q.status}")
                self.quests[q.quest_id] = q
        except Exception as exc:
            # Не перезаписывать то, что не смогли прочитать.
            self._quests_error = f"{type(exc).__name__}: {exc}"

    def _save_quests(self):
        if self._quests_path is None or self._quests_error is not None:
            return
        with self.lock:
            data = {"version": 1, "quests": [asdict(q) for q in self.quests.values()]}
        tmp = self._quests_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._quests_path)

    def _board(self):
        try:
            return self.context.work_board()
        except Exception:
            return None

    def get(self, quest_id):
        with self.lock:
            q = self.quests.get(str(quest_id).strip())
        if q is None:
            raise KeyError(f"Нет квеста {quest_id}")
        return q

    def list(self):
        with self.lock:
            return sorted(self.quests.values(), key=lambda q: q.created_at)

    def create(self, title, description, reward, creator, required_rank=""):
        _provenance_guard("quest.create")  # reserves escrow: money leaves the wallet
        if reward < 0: raise ValueError("Reward >= 0")
        q = Quest("quest-" + uuid.uuid4().hex[:10], title.strip(), description.strip(),
                  float(reward), creator, required_rank=required_rank)
        with self.lock:
            self.quests[q.quest_id] = q
            self.context.append_event("quest.created", asdict(q))
        self._save_quests()
        return q

    # ------------------------------------------------------------ шаги квеста (этап 2)

    def add_step(self, quest_id, kind, input_data, title=""):
        """Действие квеста = Work с quest_id. Проверка — как у любой работы."""
        board = self._board()
        if board is None:
            raise RuntimeError("Доска работ недоступна")
        q = self.get(quest_id)
        if q.work_id is not None:
            raise ValueError("У делегированного квеста одно действие — его выполняет сосед")
        if q.status not in ("open",):
            raise ValueError(f"Квест уже {QUEST_STATUS_RU.get(q.status, q.status)}")
        w = board.create(kind, input_data, quest_id=q.quest_id, title=title)
        with self.lock:
            q.steps.append(w["work_id"])
            self.context.append_event("quest.step.added", {
                "quest_id": q.quest_id, "work_id": w["work_id"], "kind": w["kind"]})
        self._save_quests()
        return w

    def step_status(self, quest_id):
        """[(work_id, статус Work)] и «проверен ли квест целиком»."""
        q = self.get(quest_id)
        board = self._board()
        steps = []
        for wid in q.steps:
            try:
                steps.append((wid, board.get(wid)["status"]))
            except Exception:
                steps.append((wid, "missing"))
        done = {"verified", "delivered", "paid"}
        verified = bool(steps) and all(st in done for _, st in steps)
        return steps, verified

    def refresh_local_status(self, quest_id):
        """Собственный квест становится «проверен», когда проверены все шаги."""
        q = self.get(quest_id)
        if q.work_id is not None or not q.steps or q.status != "open":
            return q
        _, verified = self.step_status(quest_id)
        if verified:
            with self.lock:
                q.status = "verified"
                q.verified_at = now_iso()
                q.completed_at = q.verified_at
                self.context.append_event("quest.verified", {"quest_id": q.quest_id,
                                                             "steps": list(q.steps)})
            self._save_quests()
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

        # Этап 2: делегирование передаёт Work. Действие существует с самого начала.
        board = self._board()
        work = None
        if board is not None:
            try:
                work = board.create(QUEST_TASK_KIND, q.description or q.title,
                                    quest_id=q.quest_id, title=q.title[:200], assignee=peer_id)
                board.start(work["work_id"])
                q.work_id = work["work_id"]
            except Exception:
                work = None
        self._save_quests()

        packet = {
            "action": "QUEST_OFFER",
            "quest_id": q.quest_id,
            "title": q.title,
            "description": q.description,
            "reward": q.reward,
            "creator": q.creator,
            "required_rank": required_rank,
        }
        if work is not None:
            packet["work_id"] = work["work_id"]
            packet["kind"] = work["kind"]
            packet["input_sha256"] = work["input"]["sha256"]

        resp = self.context.send_to_peer(peer_id, packet)

        if resp and resp.get("status") == "COMPLETED":
            # Закон, ст. 14: записанный результат — ещё не доказанный.
            # Награда остаётся в эскроу до проверки владельцем.
            result = str(resp.get("result", ""))
            q.assignee = peer_id
            q.result_sha256 = hashlib.sha256(result.encode("utf-8")).hexdigest()
            stored = False
            if work is not None:
                try:
                    board.submit_result(work["work_id"], result or "(пустой ответ)",
                                        produced_by=f"peer:{peer_id}"[:200])
                    stored = True
                except Exception:
                    stored = False
            if not stored:
                self._pending_results[q.quest_id] = result
            q.status = "result_ready"
            self.context.append_event("quest.delegated.result_ready", {
                "quest_id": q.quest_id, "peer": peer_id, "work_id": q.work_id,
                "result_sha256": q.result_sha256})
            self._save_quests()
            return q, f"Результат получен, награда ждёт в эскроу. Проверь: квест проверить {q.quest_id}"

        # Peer unavailable / rejected: return reserved reward.
        settlement.refund(q.quest_id)
        q.status = "failed"
        if work is not None:
            try:
                board.cancel(work["work_id"], "сосед недоступен")
            except Exception:
                pass
        self._save_quests()
        return q, "Пир недоступен"

    # ------------------------------------------------------------ проверка результата (этап 2)

    def result_text(self, quest_id):
        q = self.get(quest_id)
        board = self._board()
        if q.work_id and board is not None:
            try:
                return board.read_result(q.work_id).decode("utf-8", errors="replace")
            except Exception:
                pass
        return self._pending_results.get(q.quest_id)

    def verify_result(self, quest_id, *, confirmed_by_owner=False, seen_sha256=""):
        """Владелец проверил результат соседа. Только после этого — выплата."""
        _provenance_guard("quest.verify_result")
        if confirmed_by_owner is not True:
            raise PermissionError("Проверить результат квеста может только владелец")
        q = self.get(quest_id)
        if q.status != "result_ready":
            raise ValueError(f"Квест {QUEST_STATUS_RU.get(q.status, q.status)} — проверять нечего")
        if not q.result_sha256 or seen_sha256 != q.result_sha256:
            raise ValueError("Результат изменился после просмотра — посмотри ещё раз")
        board = self._board()
        if q.work_id and board is not None:
            w = board.get(q.work_id)
            board.verify(q.work_id, confirmed_by_owner=True,
                         seen_sha256=w["proof"]["result_sha256"])
        with self.lock:
            q.status = "verified"
            q.verified_at = now_iso()
            self.context.append_event("quest.result.verified", {
                "quest_id": q.quest_id, "work_id": q.work_id, "result_sha256": q.result_sha256})
        self._save_quests()
        return self.pay(quest_id)

    def pay(self, quest_id):
        """Выплата за проверенный результат. Можно повторить, если сосед был недоступен."""
        _provenance_guard("quest.pay")
        q = self.get(quest_id)
        if q.status != "verified" or not q.assignee:
            raise ValueError(f"Квест {QUEST_STATUS_RU.get(q.status, q.status)} — платить нечего")
        settlement = self.context.get_settlement()
        payment_packet = {
            "action": "QUEST_PAYMENT", "quest_id": q.quest_id, "creator": q.creator,
            "worker": q.assignee, "reward": q.reward, "currency": CURRENCY,
        }
        payment_resp = self.context.send_to_peer(q.assignee, payment_packet)
        if not (payment_resp and payment_resp.get("status") == "PAYMENT_RECEIVED"):
            self.context.append_event("quest.payment.pending", {"quest_id": q.quest_id,
                                                                "peer": q.assignee})
            return q, "Сосед сейчас недоступен — награда ждёт в эскроу. Повтори: квест оплатить " + q.quest_id
        finalized = self.context.finalize_payment(q.quest_id, worker_node=q.assignee)
        if finalized is False:
            if settlement is not None:
                settlement.freeze(q.quest_id,
                                  "Verified quest paid but escrow finalization failed")
            q.status = "frozen"
            self._save_quests()
            return q, "Выплата получена соседом, но эскроу не закрыт — квест заморожен"
        with self.lock:
            q.status = "completed"
            q.completed_at = now_iso()
            self.context.append_event("quest.delegated.done", {
                "quest_id": q.quest_id, "peer": q.assignee, "work_id": q.work_id,
                "result_sha256": q.result_sha256, "verified_at": q.verified_at})
        self._save_quests()
        return q, "Проверено и оплачено"

    def reject_result(self, quest_id, reason=""):
        """Владелец не принял результат: работа отменяется, награда возвращается."""
        q = self.get(quest_id)
        if q.status != "result_ready":
            raise ValueError(f"Квест {QUEST_STATUS_RU.get(q.status, q.status)} — отклонять нечего")
        settlement = self.context.get_settlement()
        refunded = settlement.refund(q.quest_id) if settlement is not None else False
        board = self._board()
        if q.work_id and board is not None:
            try:
                board.reject(q.work_id, reason[:200])
                board.cancel(q.work_id, "результат квеста отклонён владельцем")
            except Exception:
                pass
        with self.lock:
            q.status = "rejected" if refunded is not False else "frozen"
            self.context.append_event("quest.result.rejected", {
                "quest_id": q.quest_id, "reason": str(reason)[:200], "refunded": refunded is not False})
        self._save_quests()
        return q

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
            started = {"quest_id": quest_id, "from": sender}
            work_id = packet.get("work_id")
            if isinstance(work_id, str) and 0 < len(work_id) <= 64:
                started["work_id"] = work_id          # этап 2: действие-Work заказчика
            self.context.append_event("quest.incoming.started", started)
        except Exception:
            # The durable SQLite claim remains started: fail closed on retry.
            raise
        self._incoming_status[str(quest_id)] = "started"
        # Слова соседа — задание, а не разговор с владельцем: память ему не открывается.
        with _acting_as(_PEER):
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
