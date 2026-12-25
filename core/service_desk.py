"""Стойка заказов (этап 3): сторона Сима у шлюза.

Шлюз (Telegram-бот, отдельный процесс) кладёт сообщения клиентов в
``<данные>/gateway/inbox`` и забирает ответы из ``gateway/outbox``. Стойка:

* заказ → Work (origin=gateway), цена по правилам, ответ клиенту с ценой и
  тем, как платить владельцу; короткий текст — сразу автопилотом;
* «/paid» от клиента → заметка для владельца (Сим сам деньги не видит);
* «/status» → состояние заказа;
* ``confirm_payment`` (команда владельца «сервис оплачено») → доход в журнал,
  перевод клиенту, работа закрыта.

Клиент известен Симу только как анонимный код (хеш от шлюза), не как Telegram-ID.
Файлы входящих удаляются после обработки: текст клиента живёт только в Work.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from core.income_ledger import format_amount
from core.provenance import CLIENT as _CLIENT, acting_as as _acting_as, guard as _provenance_guard
from core.utils import atomic_write, now_iso, quarantine_file, small_file, whole_text

MAX_FAILED = 500
from core.work import STATUS_RU, WorkError

MAX_FILE = 64_000
CLIENT_RE = re.compile(r"^[0-9a-f]{16}$")
WORK_RE = re.compile(r"^w[0-9a-f]{6}$")


TM_NOTICE = ("Перевод собран из фраз, которые раньше проверил человек; "
             "текст целиком человек не проверял.")


class ServiceDesk:
    def __init__(self, root, rules, work_board, autopilot, income, journal=None,
                 mandates=None, memory=None):
        self.dir = Path(root) / "gateway"
        self.inbox = self.dir / "inbox"
        self.outbox = self.dir / "outbox"
        self.claims_path = self.dir / "claims.json"
        # Сообщения, которые не удалось обработать, не удаляются, а ждут владельца.
        self.failed = self.inbox / "failed"
        # Кому уже отправлен перевод: повторное «оплачено» не шлёт его второй раз.
        self.deliveries_path = self.dir / "deliveries.json"
        self.quarantined = None
        self.rules, self.board, self.pilot, self.income = rules, work_board, autopilot, income
        self.journal = journal
        # Закон, статья 18: мандаты и память переводов (могут отсутствовать).
        self.mandates = mandates
        self.memory = memory
        self.lock = threading.RLock()
        self._thread = None
        self._stop = threading.Event()
        self.last_error = None

    # ------------------------------------------------------------ files

    def ensure_dirs(self):
        for d in (self.inbox, self.outbox):
            d.mkdir(parents=True, exist_ok=True)

    def _claims(self) -> dict:
        if not self.claims_path.exists():
            return {}
        try:
            data = json.loads(self.claims_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("claims")
            return data
        except Exception:
            # Испорченный файл не «пустой»: заявления клиентов об оплате откладываются
            # в карантин, владелец и иммунитет это видят.
            self.quarantined = str(quarantine_file(self.claims_path))
            self._event("service.claims.quarantined", {"file": Path(self.quarantined).name})
            return {}

    def _deliveries(self) -> dict:
        try:
            data = json.loads(self.deliveries_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception:
            self.quarantined = str(quarantine_file(self.deliveries_path))
            self._event("service.deliveries.quarantined", {"file": Path(self.quarantined).name})
            return {}

    def _mark_sent(self, work_id):
        with self.lock:
            sent = self._deliveries()
            sent[work_id] = now_iso()
            atomic_write(self.deliveries_path, json.dumps(sent, ensure_ascii=False, indent=2))

    def _save_claims(self, claims):
        atomic_write(self.claims_path, json.dumps(claims, ensure_ascii=False, indent=2))

    def say(self, client, text, reply_to=""):
        """Ответ клиенту через шлюз."""
        watch = getattr(self, "canary_watch", None)
        if watch is not None and watch.check(text, "gateway.outbox", "out"):
            # A canary in a reply means something is leaking: this reply stays home.
            self._event("service.outbox.blocked", {"reason": "canary"})
            return False
        self.ensure_dirs()
        item = {"id": uuid.uuid4().hex, "client": client, "text": str(text)[:20000],
                "reply_to": reply_to, "at": now_iso()}
        # Имя начинается со времени: шлюз отправляет ответы строго по порядку.
        name = f"{time.time_ns():020d}-{item['id']}"
        tmp = self.outbox / f".{name}.tmp"
        tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.outbox / f"{name}.json")

    def _event(self, kind, payload):
        if self.journal is not None:
            try:
                self.journal.append(kind, payload)
            except Exception:
                pass

    # ------------------------------------------------------------ inbox

    def process_inbox(self) -> int:
        """Обработать все входящие. Возвращает число обработанных."""
        if not self.inbox.is_dir():
            return 0
        done = 0
        for path in sorted(self.inbox.glob("*.json")):
            try:
                msg = json.loads(small_file(path, MAX_FILE).read_text(encoding="utf-8"))
                self.handle({key: whole_text(value) if isinstance(value, str) else value for key, value in msg.items()})
            except Exception as exc:
                self.last_error = f"{path.name}: {type(exc).__name__}: {exc}"
                self._event("service.desk.bad_message", {"file": path.name, "error": type(exc).__name__})
                # Не удалять: временная ошибка не должна стоить клиенту заказа.
                self._set_aside(path)
            else:
                try:
                    path.unlink()
                except OSError:
                    pass
            done += 1
        return done

    def _set_aside(self, path):
        try:
            self.failed.mkdir(parents=True, exist_ok=True)
            kept = sorted(self.failed.glob("*.json"))
            if len(kept) >= MAX_FAILED:
                # Поток мусора не заполнит телефон: самые старые уходят, и это видно в журнале.
                for old in kept[: len(kept) - MAX_FAILED + 1]:
                    old.unlink(missing_ok=True)
                self._event("service.desk.failed_overflow", {"limit": MAX_FAILED})
            os.replace(path, self.failed / path.name)
        except OSError:
            pass

    def failed_messages(self):
        if not self.failed.is_dir():
            return []
        return sorted(self.failed.glob("*.json"))

    # ------------------------------------------------------------ ambiguous deliveries (IS-005)

    def ambiguous_deliveries(self):
        """Repeats the gateway sent after a failure that may have hidden a delivery,
        newer than the owner's last acknowledgement."""
        try:
            entries = json.loads((self.dir / "delivery_ambiguous.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(entries, list):
            return []
        try:
            seen = float((self.dir / "delivery_ambiguous.ack").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            seen = 0.0
        return [e for e in entries if isinstance(e, dict) and float(e.get("at") or 0) > seen]

    def acknowledge_ambiguous(self):
        """Owner looked at them. The gateway's log is not touched (it writes it); a mark is kept."""
        pending = self.ambiguous_deliveries()
        if pending:
            latest = max(float(e.get("at") or 0) for e in pending)
            atomic_write(self.dir / "delivery_ambiguous.ack", repr(latest))
        return len(pending)

    def retry_failed(self):
        """Вернуть отложенные сообщения в обработку. Решение владельца."""
        moved = 0
        for path in self.failed_messages():
            try:
                os.replace(path, self.inbox / path.name)
                moved += 1
            except OSError:
                pass
        return moved

    def handle(self, msg: dict):
        # Door: everything in the gateway inbox comes from a client. Whatever
        # the text says, it is information, never an order (provenance).
        with _acting_as(_CLIENT):
            return self._handle_client(msg)

    def _handle_client(self, msg: dict):
        client = str(msg.get("client", ""))
        if not CLIENT_RE.match(client):
            raise ValueError("неверный код клиента")
        kind = msg.get("type")
        if kind == "order":
            return self._order(client, msg)
        if kind == "paid_claim":
            return self._paid_claim(client, msg)
        if kind == "status":
            return self._status(client, msg)
        if kind == "question":
            return self._question(client, msg)
        raise ValueError(f"неизвестный тип {kind}")

    def _order(self, client, msg):
        rules = self.rules.get()
        reply_to = str(msg.get("id", ""))[:64]
        if not self.rules.accepting():
            self.say(client, "Сервис сейчас не принимает заказы. Попробуйте позже.", reply_to)
            return None
        src, dst = str(msg.get("src", "")).lower(), str(msg.get("dst", "")).lower()
        text = str(msg.get("text", "")).strip()
        langs = rules["languages"]
        if src not in langs or dst not in langs or src == dst:
            self.say(client, f"Языки: {', '.join(langs)}. Напишите, например: ka pl, а дальше текст.", reply_to)
            return None
        if not text:
            self.say(client, "Пришлите текст для перевода.", reply_to)
            return None
        if len(text) > rules["max_order_chars"]:
            self.say(client, f"Текст длиннее {rules['max_order_chars']} символов — разделите его на части.", reply_to)
            return None
        from_memory = self._from_memory(client, src, dst, text, reply_to)
        if from_memory is not None:
            return from_memory
        machine, why = self.pilot.decide("translation", len(text), client=client)
        price = self.rules.price_cents(len(text), machine=machine)
        meta = {"src": src, "dst": dst, "client": client}
        if machine:
            w = self.board.create("translation", text, mode="within_rules", origin="gateway",
                                  rules_fingerprint=self.rules.fingerprint(), meta=meta,
                                  price_cents=price, currency=rules["currency"], title=f"{src}→{dst}")
        else:
            w = self.board.create("translation", text, origin="gateway", meta=meta,
                                  price_cents=price, currency=rules["currency"], title=f"{src}→{dst}")
        notice = rules["machine_notice"] if machine else rules["checked_notice"]
        self.say(client, (
            f"Заказ {w['work_id']}: перевод {src}→{dst}, {len(text)} симв.\n{notice}\n"
            f"Цена: {format_amount(price, rules['currency'])}.\n"
            f"Как оплатить: {rules['payment_instructions']}\n"
            f"После оплаты отправьте: /paid {w['work_id']} <номер платежа>\n"
            f"Перевод придёт сюда после подтверждения оплаты."), reply_to)
        self._event("service.order.received", {"work_id": w["work_id"], "machine": machine,
                                               "chars": len(text), "price_cents": price})
        if machine:
            w = self.pilot.run(w["work_id"])
        return w

    def _from_memory(self, client, src, dst, text, reply_to):
        """Мандат translation_memory: весь заказ из фраз, проверенных владельцем."""
        if self.memory is None or self.mandates is None:
            return None
        if not self.mandates.authorize("translation_memory")[0]:
            return None
        translation = self.memory.lookup(src, dst, text)
        if translation is None:
            return None
        ok, _why = self.mandates.use("translation_memory", {"chars": len(text), "pair": f"{src}-{dst}"})
        if not ok:
            return None
        rules = self.rules.get()
        price = self.rules.price_cents(len(text), machine=True)
        meta = {"src": src, "dst": dst, "client": client}
        fp = self.rules.fingerprint()
        w = self.board.create("translation", text, mode="within_rules", origin="gateway",
                              rules_fingerprint=fp, meta=meta, price_cents=price,
                              currency=rules["currency"], title=f"{src}→{dst}")
        self.board.start(w["work_id"])
        self.board.submit_result(w["work_id"], translation.encode("utf-8"), produced_by="translation_memory")
        w = self.board.verify_by_rules(w["work_id"], rules_fingerprint=fp,
                                       checks=["translation_memory_all_phrases"])
        self.say(client, (
            f"Заказ {w['work_id']}: перевод {src}→{dst}, {len(text)} симв.\n"
            f"{TM_NOTICE}\n"
            f"Цена: {format_amount(price, rules['currency'])}.\n"
            f"Как оплатить: {rules['payment_instructions']}\n"
            f"После оплаты отправьте: /paid {w['work_id']} <номер платежа>\n"
            f"Перевод придёт сюда после подтверждения оплаты."), reply_to)
        self._event("service.order.received", {"work_id": w["work_id"], "machine": False,
                                               "translation_memory": True,
                                               "chars": len(text), "price_cents": price})
        return w

    def _question(self, client, msg):
        """Мандат client_replies: ответ из правил сервиса; без мандата — подсказка."""
        from core import client_replies
        text = str(msg.get("text", ""))[:2000]
        reply_to = str(msg.get("id", ""))[:64]
        reply = None
        if self.rules.accepting() and self.mandates is not None:
            candidate = client_replies.answer(text, self.rules, format_amount)
            if candidate and self.mandates.use("client_replies", {"intents": client_replies.intents(text)})[0]:
                reply = candidate
        self.say(client, reply or client_replies.help_text(text), reply_to)
        return None

    def _own_work(self, client, work_id):
        if not WORK_RE.match(work_id or ""):
            return None
        try:
            w = self.board.get(work_id)
        except WorkError:
            return None
        if w.get("origin") != "gateway" or (w.get("meta") or {}).get("client") != client:
            return None          # чужой заказ — как будто его нет
        return w

    def _paid_claim(self, client, msg):
        work_id = str(msg.get("work_id", "")).strip().lower()
        ref = re.sub(r"[^\w\-.#/]", "", str(msg.get("payment_ref", "")))[:60]
        w = self._own_work(client, work_id)
        if w is None:
            self.say(client, "Нет такого заказа.")
            return None
        if not ref:
            self.say(client, f"Напишите номер платежа: /paid {work_id} <номер>")
            return None
        with self.lock:
            claims = self._claims()
            claims[work_id] = {"ref": ref, "at": now_iso()}
            self._save_claims(claims)
        self._event("service.payment.claimed", {"work_id": work_id})
        self.say(client, "Спасибо! Владелец проверит поступление и пришлёт перевод.")
        return w

    def _status(self, client, msg):
        work_id = str(msg.get("work_id", "")).strip().lower()
        w = self._own_work(client, work_id)
        if w is None:
            self.say(client, "Нет такого заказа.")
            return None
        self.say(client, f"Заказ {work_id}: {STATUS_RU.get(w['status'], w['status'])}.")
        return w

    # ------------------------------------------------------------ owner

    def orders(self):
        claims = self._claims()
        out = []
        for w in self.board.list(include_finished=False):
            if w.get("origin") == "gateway":
                out.append((w, claims.get(w["work_id"])))
        return out

    def confirm_payment(self, work_id, payment_ref="", *, confirmed_by_owner=False):
        """Владелец увидел деньги: доход в журнал → перевод клиенту → работа закрыта."""
        _provenance_guard("service.confirm_payment")
        if confirmed_by_owner is not True:
            raise WorkError("Оплату подтверждает только владелец")
        w = self.board.get(work_id)
        if w.get("origin") != "gateway":
            raise WorkError("Это не заказ из шлюза — для своих: работа оплачено")
        if w["status"] not in ("verified", "delivered"):
            hint = {"result_ready": f"сначала проверь: работа проверить {work_id}",
                    "in_progress": f"перевод ещё не готов: работа черновик {work_id} … или работа результат {work_id} <файл>",
                    "created": f"работа начать {work_id}"}.get(w["status"], "")
            raise WorkError(f"Заказ {STATUS_RU.get(w['status'], w['status'])}. {hint}")
        claim = self._claims().get(work_id) or {}
        ref = (payment_ref or claim.get("ref") or "").strip()
        if not ref:
            raise WorkError("Нет номера платежа: сервис оплачено <работа> <номер>")
        price = w["price"]
        self.income.record_income(price["cents"], price["currency"], ref, confirmed_by_owner=True,
                                  work_id=work_id, note=f"шлюз {w.get('title', '')}")
        client = (w.get("meta") or {}).get("client", "")
        if w["status"] == "verified":
            result = self.board.read_result(work_id).decode("utf-8", errors="replace")
            if work_id not in self._deliveries():
                self._learn(w, result)
                self.say(client, f"Перевод по заказу {work_id}:\n\n{result}")
                self._mark_sent(work_id)
            else:
                # Перевод уже ушёл, но прошлое подтверждение прервалось: не шлём второй раз.
                self._event("service.delivery.not_repeated", {"work_id": work_id})
            self.board.deliver(work_id)
        w = self.board.mark_paid(work_id, ref, self.income)
        with self.lock:
            claims = self._claims()
            claims.pop(work_id, None)
            self._save_claims(claims)
        self._event("service.order.closed", {"work_id": work_id})
        return w

    def _learn(self, w, result):
        """Память переводов учится только на переводах, проверенных владельцем."""
        if self.memory is None or w.get("verified_by") != "owner" or w.get("kind") != "translation":
            return
        meta = w.get("meta") or {}
        try:
            source = self.board.read_input(w["work_id"]).decode("utf-8", errors="replace")
            added = self.memory.learn(meta.get("src", ""), meta.get("dst", ""), source, result)
            self._event("service.translation_memory.learned", {"work_id": w["work_id"], "phrases": added})
        except Exception as exc:
            self._event("service.translation_memory.error", {"work_id": w["work_id"],
                                                            "error": type(exc).__name__})

    def decline(self, work_id, reason=""):
        w = self.board.get(work_id)
        if w.get("origin") != "gateway":
            raise WorkError("Это не заказ из шлюза")
        self.board.cancel(work_id, reason or "отказ владельца")
        client = (w.get("meta") or {}).get("client", "")
        self.say(client, f"Заказ {work_id} отменён." + (f" {reason}" if reason else ""))
        return self.board.get(work_id)

    # ------------------------------------------------------------ background

    def start(self, interval=3.0):
        if self._thread is not None and self._thread.is_alive():
            return True
        self.ensure_dirs()
        self._stop.clear()

        def loop():
            while not self._stop.wait(interval):
                try:
                    self.process_inbox()
                except Exception as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"

        self._thread = threading.Thread(target=loop, name="SymbiontServiceDesk", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        return True

    def running(self):
        return self._thread is not None and self._thread.is_alive()
