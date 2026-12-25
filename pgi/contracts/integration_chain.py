"""Read-only probe of the joints between Symbiont components (integration hardening).

Every check here is a class of defect that was found by hand on 12-13 Dec 2026
and fixed. The immune system now looks for each class on its own, every cycle,
so a regression is caught without another manual audit:

* state -> reload: an owner approval must survive a restart. Defect found:
  service rules re-sorted a list on load, the fingerprint changed and the
  owner's approval was silently dropped. Checked on throw-away copies of the
  state files — live files are never opened for writing.
* service -> income threshold: both in one currency. Defect found: threshold
  in USD, service in PLN, so the income goal could never be met.
* permissions -> P2P: both network permissions granted means the network can
  run. Defect found: P2P could never start after the owner granted them.
* service -> gateway queues: orders waiting in the inbox mean the desk is not
  running; replies waiting in the outbox mean the bot is offline; a payment
  claim waiting a day is money the owner has not looked at.
* service -> LLM: the autopilot is switched on but no model is connected.
* mandate -> worker: the night_review mandate is active but its worker is
  stopped; a mandate is about to expire.
* economy -> disk: wallet values are finite. Defect found: NaN/Infinity was
  accepted, written to disk, and the Core then refused to start at all.
* state file -> quarantine: a state file was found corrupt and set aside.

Findings are observations (PGI), never permissions: nothing is fixed here.
"""
from __future__ import annotations

import math
import shutil
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .transition import TransitionContract, TransitionStatus, overall_status

SCHEMA = "PGI-TRANSITION-CHECK/1"
VERSION = "PGI-INTEGRATION-CHAIN-PROBE/0.1"

QUEUE_STALE = timedelta(minutes=15)
CLAIM_STALE = timedelta(hours=24)
MANDATE_WARN_DAYS = 3


def _contract(cid, version, source, target, description, ref):
    return TransitionContract(contract_id=cid, version=version, source_component=source,
                              target_component=target, correlation_key="component",
                              expected_event_type="state", source_ref=ref, description=description)


STATE_RELOAD = _contract("persisted_state->reload", "STATE-RELOAD/1", "OwnerApproval", "RestartedCore",
                         "An approval written to disk is still valid after loading it again.",
                         "core/service_rules.py, core/mandates.py")
CURRENCY = _contract("service->income_threshold", "ONE-CURRENCY/1", "ServiceRules", "IncomeLedger",
                     "The income goal counts the currency the service is paid in.",
                     "core/service_rules.py; core/income_ledger.py")
NETWORK = _contract("permissions->p2p", "NETWORK-START/1", "PermissionGate", "P2PNetwork",
                    "Both network permissions granted means P2P runs (or says why not).",
                    "symbiont_core.py: Shell._cmd_network")
QUEUES = _contract("service->gateway", "GATEWAY-QUEUES/1", "ServiceDesk", "TelegramGateway",
                   "Inbox and outbox do not hold old files; payment claims are looked at.",
                   "core/service_desk.py; gateway/telegram_bot.py")
AUTOPILOT = _contract("service->llm", "AUTOPILOT-LLM/1", "Autopilot", "LLMProvider",
                      "An enabled autopilot has a language model connected.",
                      "core/autopilot.py")
MANDATE = _contract("mandate->worker", "MANDATE-WORKER/1", "MandateBook", "NightReviewWorker",
                    "An active mandate has its worker running; expiry is announced ahead.",
                    "core/mandates.py; core/night_schedule.py")
FINITE = _contract("economy->disk", "FINITE-STATE/1", "Economy", "economy.json",
                   "Wallet values are finite and within MAX_AMOUNT.", "core/economy.py")
QUARANTINE = _contract("state_file->quarantine", "NO-QUARANTINE/1", "StateFile", "Loader",
                       "No state file was found corrupt and set aside.",
                       "core/mandates.py; core/translation_memory.py")
JOURNAL = _contract("work->journal", "JOURNAL-COMPLETE/1", "WorkBoard", "EventJournal",
                    "Every work on disk has its «work.created» event in the journal.",
                    "core/work.py: WorkBoard._commit, journal_missing")
CONTRACTS = (STATE_RELOAD, CURRENCY, NETWORK, QUEUES, AUTOPILOT, MANDATE, FINITE, QUARANTINE, JOURNAL)


class IntegrationChainProbe:
    def __init__(self, root, *, service_rules=None, service_desk=None, income=None, permissions=None,
                 p2p=None, llm_provider=None, mandates=None, night_review=None, economy=None,
                 translation_memory=None):
        self.root = Path(root)
        self.service_rules = service_rules
        self.service_desk = service_desk
        self.income = income
        self.permissions = permissions
        self.p2p = p2p
        self.llm_provider = llm_provider
        self.mandates = mandates
        self.night_review = night_review
        self.economy = economy
        self.translation_memory = translation_memory

    @classmethod
    def from_symbiont(cls, sym):
        return cls(getattr(sym, "root", "."),
                   service_rules=getattr(sym, "service_rules", None),
                   service_desk=getattr(sym, "service_desk", None),
                   income=getattr(sym, "income", None),
                   permissions=getattr(sym, "permissions", None),
                   p2p=getattr(sym, "p2p", None),
                   llm_provider=getattr(sym, "llm_provider", None),
                   mandates=getattr(sym, "mandates", None),
                   night_review=getattr(sym, "night_review", None),
                   economy=getattr(sym, "economy", None),
                   translation_memory=getattr(sym, "translation_memory", None))

    # ------------------------------------------------------------ checks

    def _state_reload(self, add):
        cid = STATE_RELOAD.contract_id
        with tempfile.TemporaryDirectory(prefix="pgi-reload-") as tmp:
            tmp = Path(tmp)
            rules = self.service_rules
            path = getattr(rules, "path", None)
            if rules is None or path is None or not Path(path).exists():
                add(cid, "service_rules", TransitionStatus.NOT_APPLICABLE, "NO_SERVICE_RULES_FILE")
            else:
                copy = tmp / "service_rules.json"
                shutil.copyfile(path, copy)
                try:
                    reloaded = type(rules)(copy)
                    same_fp = reloaded.fingerprint() == rules.fingerprint()
                    same_ok = bool(reloaded.is_approved()) == bool(rules.is_approved())
                except Exception as exc:
                    add(cid, "service_rules", TransitionStatus.DEVIATION, "RELOAD_FAILED",
                        error_type=type(exc).__name__)
                else:
                    if same_fp and same_ok:
                        add(cid, "service_rules", TransitionStatus.PASS, "APPROVAL_SURVIVES_RELOAD")
                    else:
                        add(cid, "service_rules", TransitionStatus.DEVIATION,
                            "FINGERPRINT_CHANGES_ON_RELOAD" if not same_fp else "APPROVAL_LOST_ON_RELOAD")
            book = self.mandates
            path = getattr(book, "path", None)
            if book is None or path is None or not Path(path).exists():
                add(cid, "mandates", TransitionStatus.NOT_APPLICABLE, "NO_MANDATES_FILE")
            else:
                copy = tmp / "mandates.json"
                shutil.copyfile(path, copy)
                try:
                    live = {m["kind"]: m["approved"] for m in book.status()["mandates"]}
                    again = {m["kind"]: m["approved"]
                             for m in type(book)(copy, None, today=book.today).status()["mandates"]}
                except Exception as exc:
                    add(cid, "mandates", TransitionStatus.DEVIATION, "RELOAD_FAILED",
                        error_type=type(exc).__name__)
                else:
                    lost = sorted(k for k, ok in live.items() if ok and not again.get(k))
                    if lost:
                        add(cid, "mandates", TransitionStatus.DEVIATION, "APPROVAL_LOST_ON_RELOAD", kinds=lost)
                    else:
                        add(cid, "mandates", TransitionStatus.PASS, "APPROVAL_SURVIVES_RELOAD")

    def _currency(self, add):
        cid = CURRENCY.contract_id
        threshold = getattr(self.income, "threshold", None)
        if self.service_rules is None or not isinstance(threshold, dict):
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_SERVICE_OR_THRESHOLD")
            return
        if not self.service_rules.is_approved() and not getattr(self.income, "entries", None):
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "SERVICE_NOT_IN_USE")   # у нового Сима — всегда
            return
        service = self.service_rules.get().get("currency")
        if threshold.get("currency") == service:
            add(cid, None, TransitionStatus.PASS, "SAME_CURRENCY", currency=service)
        else:
            add(cid, None, TransitionStatus.DEVIATION, "THRESHOLD_CURRENCY_DIFFERS",
                threshold=threshold.get("currency"), service=service)

    def _network(self, add):
        cid = NETWORK.contract_id
        gate, p2p = self.permissions, self.p2p
        if gate is None or p2p is None:
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_GATE_OR_P2P")
            return
        granted = bool(gate.check("network_send")) and bool(gate.check("network_receive"))
        running = bool(getattr(p2p, "running", False))
        if not granted:
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NETWORK_NOT_PERMITTED")
        elif running:
            add(cid, None, TransitionStatus.PASS, "P2P_RUNNING")
        else:
            add(cid, None, TransitionStatus.DEVIATION, "P2P_PERMITTED_NOT_RUNNING",
                denial=str(getattr(p2p, "last_start_denial", "") or "")[:120])

    def _queues(self, add, now):
        cid = QUEUES.contract_id
        desk = self.service_desk
        if desk is None or self.service_rules is None:
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_SERVICE_DESK")
            return

        def stale(folder):
            if not Path(folder).is_dir():
                return []
            out = []
            for path in Path(folder).glob("*.json"):
                try:
                    age = now - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                except OSError:
                    continue
                if age > QUEUE_STALE:
                    out.append(path)
            return out

        accepting = bool(self.service_rules.accepting())
        old_in = stale(desk.inbox)
        if old_in and accepting:
            add(cid, "inbox", TransitionStatus.DEVIATION, "INBOX_NOT_PROCESSED", files=len(old_in))
        else:
            add(cid, "inbox", TransitionStatus.PASS, "INBOX_FRESH")
        failed = list(desk.failed_messages()) if hasattr(desk, "failed_messages") else []
        if failed:
            add(cid, "inbox_failed", TransitionStatus.SUSPECTED, "INBOX_MESSAGES_FAILED", files=len(failed))
        else:
            add(cid, "inbox_failed", TransitionStatus.PASS, "NO_FAILED_MESSAGES")
        corrupt = sorted(Path(desk.dir).glob("bot_state.json.corrupt-*")) if Path(desk.dir).is_dir() else []
        if corrupt:
            add(cid, "gateway_state", TransitionStatus.SUSPECTED, "GATEWAY_STATE_WAS_CORRUPT", files=len(corrupt))
        else:
            add(cid, "gateway_state", TransitionStatus.PASS, "GATEWAY_STATE_INTACT")
        old_out = stale(desk.outbox)
        if old_out:
            add(cid, "outbox", TransitionStatus.SUSPECTED, "OUTBOX_NOT_DELIVERED", files=len(old_out))
        else:
            add(cid, "outbox", TransitionStatus.PASS, "OUTBOX_FRESH")
        ambiguous = desk.ambiguous_deliveries() if hasattr(desk, "ambiguous_deliveries") else []
        if ambiguous:
            add(cid, "outbox", TransitionStatus.SUSPECTED, "DELIVERY_AMBIGUOUS", messages=len(ambiguous))
        else:
            add(cid, "outbox_repeats", TransitionStatus.PASS, "NO_AMBIGUOUS_DELIVERY")
        try:
            sent = desk._deliveries() if hasattr(desk, "_deliveries") else {}
            stuck = [wid for wid in sent if (desk.board.get(wid) or {}).get("status") == "verified"]
        except Exception:
            stuck = []
        if stuck:
            add(cid, "delivery", TransitionStatus.SUSPECTED, "DELIVERY_SENT_NOT_CLOSED", works=len(stuck))
        else:
            add(cid, "delivery", TransitionStatus.PASS, "DELIVERIES_CLOSED")
        try:
            waiting = 0
            for work, claim in desk.orders():
                if not claim or work.get("status") == "delivered":
                    continue
                at = datetime.fromisoformat(str(claim.get("at")).replace("Z", "+00:00"))
                if now - at > CLAIM_STALE:
                    waiting += 1
            if waiting:
                add(cid, "payment_claims", TransitionStatus.SUSPECTED, "PAYMENT_CLAIM_WAITING", claims=waiting)
            else:
                add(cid, "payment_claims", TransitionStatus.PASS, "NO_OLD_CLAIMS")
        except Exception as exc:
            add(cid, "payment_claims", TransitionStatus.UNKNOWN, "CLAIMS_UNREADABLE",
                error_type=type(exc).__name__)

    def _autopilot(self, add):
        cid = AUTOPILOT.contract_id
        if self.service_rules is None:
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_SERVICE_RULES")
            return
        rules = self.service_rules.get()
        if not (self.service_rules.accepting() and rules.get("autonomous")):
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "AUTOPILOT_OFF")
        elif self.llm_provider is None:
            add(cid, None, TransitionStatus.DEVIATION, "AUTOPILOT_WITHOUT_LLM")
        else:
            add(cid, None, TransitionStatus.PASS, "LLM_CONNECTED")

    def _mandates(self, add, today):
        cid = MANDATE.contract_id
        book = self.mandates
        if book is None:
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_MANDATES")
            return
        for m in book.status()["mandates"]:
            if not m["active"]:
                continue
            days_left = (date.fromisoformat(m["expires_on"]) - today).days
            if days_left <= MANDATE_WARN_DAYS:
                add(cid, m["kind"], TransitionStatus.SUSPECTED, "MANDATE_EXPIRES_SOON",
                    expires_on=m["expires_on"])
            if m["kind"] == "night_review":
                worker = self.night_review
                running = worker is not None and callable(getattr(worker, "running", None)) and worker.running()
                if running:
                    add(cid, "night_review", TransitionStatus.PASS, "WORKER_RUNNING")
                else:
                    add(cid, "night_review", TransitionStatus.DEVIATION, "NIGHT_REVIEW_WORKER_STOPPED")

    def _finite(self, add):
        cid = FINITE.contract_id
        wallet = getattr(self.economy, "wallet", None)
        if wallet is None:
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_ECONOMY")
            return
        from core.economy import MAX_AMOUNT
        bad = []
        for name in ("balance", "lifetime_received", "lifetime_spent"):
            value = getattr(wallet, name, 0.0)
            try:
                value = float(value)
            except (TypeError, ValueError):
                bad.append(name)
                continue
            if not math.isfinite(value) or value < 0 or (name == "balance" and value > MAX_AMOUNT):
                bad.append(name)
        if bad:
            add(cid, "wallet", TransitionStatus.VIOLATION, "WALLET_NOT_FINITE", fields=bad)
        else:
            add(cid, "wallet", TransitionStatus.PASS, "WALLET_FINITE")

    def _quarantine(self, add):
        cid = QUARANTINE.contract_id
        for name, obj in (("mandates", self.mandates), ("translation_memory", self.translation_memory),
                          ("service_desk", self.service_desk), ("service_rules", self.service_rules)):
            if obj is None:
                continue
            if getattr(obj, "quarantined", None):
                add(cid, name, TransitionStatus.SUSPECTED, "STATE_FILE_QUARANTINED")
            else:
                add(cid, name, TransitionStatus.PASS, "STATE_FILE_LOADED")

    def _work_integrity(self, add):
        board = getattr(self.service_desk, "board", None)
        errors = getattr(board, "integrity_errors", None)
        if errors is None:
            return
        if errors:
            add(QUARANTINE.contract_id, "work_private", TransitionStatus.SUSPECTED, "WORK_DATA_CORRUPT",
                files=len(errors))
        else:
            add(QUARANTINE.contract_id, "work_private", TransitionStatus.PASS, "WORK_DATA_INTACT")

    def _journal(self, add):
        cid = JOURNAL.contract_id
        board = getattr(self.service_desk, "board", None)
        if board is None or not hasattr(board, "journal_missing"):
            add(cid, None, TransitionStatus.NOT_APPLICABLE, "NO_WORK_BOARD")
            return
        missing = board.journal_missing()
        if missing is None:
            add(cid, "work_board", TransitionStatus.NOT_APPLICABLE, "NO_JOURNAL")
        elif missing:
            add(cid, "work_board", TransitionStatus.SUSPECTED, "JOURNAL_WRITE_FAILED", works=len(missing))
        else:
            add(cid, "work_board", TransitionStatus.PASS, "JOURNAL_COMPLETE")

    # ------------------------------------------------------------ report

    def check(self, now: datetime | None = None, include_pass: bool = False) -> dict:
        now = now or datetime.now(timezone.utc)
        findings = []

        def add(transition, record_id, status, reason, **extra):
            findings.append({"transition": transition, "record_id": record_id,
                             "status": status, "reason": reason, **extra})

        for name, run in (("state", lambda: self._state_reload(add)),
                          ("currency", lambda: self._currency(add)),
                          ("network", lambda: self._network(add)),
                          ("queues", lambda: self._queues(add, now)),
                          ("autopilot", lambda: self._autopilot(add)),
                          ("mandates", lambda: self._mandates(add, now.date())),
                          ("finite", lambda: self._finite(add)),
                          ("quarantine", lambda: self._quarantine(add)),
                          ("journal", lambda: self._journal(add)),
                          ("work_integrity", lambda: self._work_integrity(add))):
            try:
                run()
            except Exception as exc:
                add(f"integration:{name}", None, TransitionStatus.UNKNOWN, "CHECK_FAILED",
                    error_type=type(exc).__name__)

        counts = defaultdict(lambda: defaultdict(int))
        for item in findings:
            counts[item["transition"]][item["status"].value] += 1
        shown = [{**item, "status": item["status"].value} for item in findings
                 if include_pass or item["status"] not in (TransitionStatus.PASS,
                                                           TransitionStatus.NOT_APPLICABLE)]
        return {
            "schema": SCHEMA, "version": VERSION,
            "contracts": [c.to_dict() for c in CONTRACTS],
            "observed_at": now.isoformat(), "action": "NONE",
            "semantics": "Integration joints; findings are observations, not permissions.",
            "status": overall_status(i["status"] for i in findings).value,
            "counts": {k: dict(v) for k, v in counts.items()},
            "findings": shown, "findings_omitted": len(findings) - len(shown),
        }


EXPLAIN_RU = {
    "FINGERPRINT_CHANGES_ON_RELOAD": "после перезапуска изменится отпечаток правил — утверждение слетит",
    "APPROVAL_LOST_ON_RELOAD": "после перезапуска пропадёт твоё утверждение",
    "RELOAD_FAILED": "сохранённое состояние не загружается заново",
    "THRESHOLD_CURRENCY_DIFFERS": "цель дохода в другой валюте, чем сервис — оплаты в неё не засчитаются",
    "P2P_PERMITTED_NOT_RUNNING": "сеть разрешена, но не работает (сеть старт)",
    "INBOX_NOT_PROCESSED": "заказы клиентов лежат дольше 15 минут — стойка заказов не работает",
    "OUTBOX_NOT_DELIVERED": "ответы клиентам не уходят дольше 15 минут — Telegram-бот, похоже, выключен",
    "PAYMENT_CLAIM_WAITING": "клиент сообщил об оплате больше суток назад — проверь (сервис заказы)",
    "AUTOPILOT_WITHOUT_LLM": "автопилот включён, а языковая модель не подключена",
    "MANDATE_EXPIRES_SOON": "мандат скоро истечёт",
    "NIGHT_REVIEW_WORKER_STOPPED": "мандат ночного разбора действует, а разбор не запущен",
    "WALLET_NOT_FINITE": "в кошельке испорченное число — Сим может не запуститься",
    "STATE_FILE_QUARANTINED": "файл состояния был испорчен и отложен",
    "INBOX_MESSAGES_FAILED": "есть сообщения клиентов, которые не удалось обработать (сервис сбои)",
    "GATEWAY_STATE_WAS_CORRUPT": "состояние шлюза было испорчено; восстановлено из копии или шлюз остановлен",
    "DELIVERY_SENT_NOT_CLOSED": "перевод клиенту ушёл, но заказ не закрыт — повтори «сервис оплачено»",
    "DELIVERY_AMBIGUOUS": "ответ клиенту пришлось отправить повторно после сбоя связи — клиент мог получить "
                          "его дважды (сервис доставка)",
    "JOURNAL_WRITE_FAILED": "есть заказы, которых нет в журнале событий — журнал не записался (сервис журнал)",
    "WORK_DATA_CORRUPT": "текст клиента испортился на диске — файл отложен, работа остановлена",
    "CHECK_FAILED": "проверку не удалось выполнить",
    # Контракты цепочек: память, иммунная память, SIS, разрешения, SCA-1.
    "RECORD_BYPASSED_OUTBOX_EVENT_PRESENT": "запись попала в память в обход очереди журнала",
    "RECORD_BYPASSED_OUTBOX_EVENT_MISSING": "запись появилась в памяти, а журнал о ней не знает",
    "EVENT_BEFORE_RECEIPT": "событие о записи старше самой записи: время переводили или подменили",
    "DUPLICATE_EVENTS": "об одной записи памяти в журнале несколько событий",
    "ACKNOWLEDGED_BUT_EVENT_MISSING": "журнал уже записывал эту запись памяти, а события в нём нет: похоже на откат журнала",
    "DELIVERY_OVERDUE": "запись памяти слишком долго не попадает в журнал",
    "EVENT_WITHOUT_RECORD": "журнал помнит запись, которой в памяти нет, хотя её никто не забывал",
    "EVENT_NOT_RECORDED_NO_RETRY": "событие журнала не дошло до иммунной памяти",
    "EVIDENCE_HASH_DIFFERS_FROM_EVENT": "событие в журнале не такое, каким его запомнила иммунная память",
    "EVIDENCE_TYPE_DIFFERS_FROM_EVENT": "событие в журнале другого вида, чем запомнила иммунная память",
    "EVIDENCE_WITHOUT_JOURNAL_EVENT": "иммунная память помнит событие, которого в журнале уже нет: похоже на откат журнала",
    "EVIDENCE_NOT_ANCHORED": "свидетельство в иммунной памяти осталось без печати SIS",
    "ANCHOR_DIFFERS_FROM_EVIDENCE": "свидетельство изменили после того, как SIS его опечатал",
    "ANCHOR_WITHOUT_EVIDENCE": "SIS опечатал свидетельство, которого в иммунной памяти уже нет",
    "JOURNALED_UNKNOWN_CAPABILITY": "журнал помнит разрешение, которого Сим не знает",
    "GATE_CHANGE_NOT_JOURNALED": "разрешение изменилось, а журнал об этом не знает",
    "SMSA_RUNTIME_DIFFERS_FROM_CORE": "SMSA и Сим разрешают разное",
    "SMSA_GRANT_OUTSIDE_CORE_CONTROL": "SMSA разрешает то, чем Сим не управляет",
    "SMSA_OWNER_POLICY_GRANT_OUTSIDE_CORE_CONTROL": "в security_policy.json разрешено то, чем Сим не управляет",
    "SMSA_OWNER_POLICY_GRANTS_WHAT_CORE_DENIES": "в security_policy.json разрешено то, что Сим запрещает",
    "MIRROR_HASH_DIFFERS_FROM_EVENT": "SCA-1 помнит событие не таким, какое оно в журнале",
    "MIRROR_TYPE_DIFFERS_FROM_EVENT": "SCA-1 помнит событие другого вида, чем в журнале",
    "MIRROR_ORDER_DIFFERS_FROM_JOURNAL": "порядок событий в SCA-1 и в журнале разный",
    "MIRROR_WITHOUT_JOURNAL_EVENT": "SCA-1 помнит событие, которого в журнале нет",
    "JOURNAL_EVENT_SKIPPED_INSIDE_MIRROR": "SCA-1 пропустил событие журнала",
    "MIRRORED_MORE_THAN_ONCE": "SCA-1 записал одно событие несколько раз",
    "SHADOW_DEGRADED_TAIL_NOT_MIRRORED": "SCA-1 после сбоя отстал от журнала",
    "ACTIVE_SHADOW_BEHIND_JOURNAL": "SCA-1 отстаёт от журнала",
}


def explain(key):
    """'transition|record|REASON' → строка для владельца."""
    transition, record, reason = (key.split("|") + ["", ""])[:3]
    what = EXPLAIN_RU.get(reason, reason)
    where = "" if record in ("", "None") else f" ({record})"
    return f"{what}{where}"


def finding_keys(report):
    """Stable identities of the problems in a report (for "is this new?")."""
    return sorted(f"{f['transition']}|{f.get('record_id')}|{f['reason']}"
                  for f in report.get("findings") or []
                  if f.get("status") in ("DEVIATION", "VIOLATION", "SUSPECTED"))
