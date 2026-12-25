"""Economy subsystem (extracted from symbiont_core.py without behaviour changes)."""

from __future__ import annotations

import copy
import json
import threading
import uuid
from dataclasses import asdict
from datetime import datetime, timezone

from core.constants import CURRENCY, DEFAULT_FOOD_BUDGET
from core.provenance import guard
from core.utils import atomic_write, now_iso
from core.wallet import Wallet


class EconomyStateError(RuntimeError):
    """Persisted economy state is unreadable or invalid."""


import math

# Потолок одной операции и баланса. NaN, бесконечность или переполнение
# в кошельке записались бы на диск, и при следующем запуске Economy отказалась
# бы загружаться — Сим не стартовал бы вовсе.
MAX_AMOUNT = 1e12


def _valid_amount(value):
    """Число > 0, конечное, не больше MAX_AMOUNT; иначе None."""
    if isinstance(value, bool):
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(amount) or amount <= 0 or amount > MAX_AMOUNT:
        return None
    return amount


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

    def _fits(self, incoming):
        """Баланс и итог поступлений останутся конечными и в пределах."""
        return (self.wallet.balance + incoming <= MAX_AMOUNT
                and math.isfinite(self.wallet.lifetime_received + incoming))

    def credit(self, amount, reason):
        guard("economy.wallet")             # плата за квест от соседа приходит через receive_quest_payment
        amount = _valid_amount(amount)
        if amount is None: raise ValueError("Credit > 0, конечное, не больше MAX_AMOUNT")
        with self.lock:
            if not self._fits(amount): raise ValueError("Баланс вышел бы за MAX_AMOUNT")
            self.wallet.balance += amount
            self.wallet.lifetime_received += amount
            self._commit_event("economy.credit", {"amount": amount, "reason": reason})

    def debit(self, amount, reason):
        guard("economy.wallet")
        amount = _valid_amount(amount)
        if amount is None: raise ValueError("Debit > 0, конечное, не больше MAX_AMOUNT")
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
        reward = _valid_amount(reward)

        if not quest_id or reward is None:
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

            if _valid_amount(execution_reward) is None:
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

            if not self._fits(execution_reward):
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
