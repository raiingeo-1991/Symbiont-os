"""Telegram-шлюз Сима — отдельный процесс (этап 3).

    export SYMBIONT_TG_TOKEN=…   # токен от @BotFather — только в Termux, не в чате
    python -m gateway.telegram_bot --root symbiont_data

Граница: этот процесс НЕ импортирует ядро Сима и не знает его ключей, памяти,
кошелька и сети. Он только:
* кладёт сообщения клиентов в  <root>/gateway/inbox/*.json;
* отправляет ответы из          <root>/gateway/outbox/*.json.
Клиент для Сима — анонимный код (хеш chat_id с солью шлюза). Связь кода с
настоящим chat_id хранится только здесь, в gateway/bot_state.json.

Формат для клиента:
    ka pl            ← первая строка: с какого и на какой язык
    текст…           ← дальше текст (или в той же строке после языков)
    /paid <заказ> <номер платежа>
    /status <заказ>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = "https://api.telegram.org/bot{token}/{method}"
LANGS = ("ru", "ka", "az", "tr", "en", "pl")
MAX_TEXT = 4000
REPEAT_MARK = "(повторная отправка) "
AMBIGUOUS_LOG = "delivery_ambiguous.json"
MAX_AMBIGUOUS = 200
ORDERS_PER_HOUR = 5
MESSAGES_PER_HOUR = 30
# Общий потолок на всех клиентов: сотня аккаунтов не завалит очередь заказов.
ALL_ORDERS_PER_HOUR = 60
ALL_INBOX_PER_HOUR = 300
HELP = (
    "Здравствуйте! Я принимаю заказы на перевод.\n"
    "Языки: ru ka az tr en pl.\n\n"
    "Напишите в первой строке пару языков, а ниже текст, например:\n"
    "ka pl\nGamarjoba, me var Nino\n\n"
    "Я отвечу ценой и тем, как оплатить.\n"
    "После оплаты: /paid <номер заказа> <номер платежа>\n"
    "Узнать состояние: /status <номер заказа>\n\n"
    "Hello! Send a language pair on the first line (e.g. \"ka en\") and the text below it."
)
PAIR_RE = re.compile(r"^\s*(" + "|".join(LANGS) + r")\s*(?:[>\-→ ]|to)\s*(" + "|".join(LANGS) + r")\b[\s:]*",
                     re.I)


def parse(text: str):
    """→ ("help"|"order"|"paid"|"status"|"unknown", данные)."""
    text = (text or "").strip()
    if not text:
        return "unknown", {}
    low = text.lower()
    if low.startswith(("/start", "/help")):
        return "help", {}
    if low.startswith("/paid"):
        parts = text.split()
        return "paid", {"work_id": parts[1].lower() if len(parts) > 1 else "",
                        "payment_ref": " ".join(parts[2:])[:60]}
    if low.startswith("/status"):
        parts = text.split()
        return "status", {"work_id": parts[1].lower() if len(parts) > 1 else ""}
    m = PAIR_RE.match(text)
    if m:
        body = text[m.end():].strip()
        return "order", {"src": m.group(1).lower(), "dst": m.group(2).lower(), "text": body}
    return "unknown", {}


def quarantine_file(path):
    """Испорченный файл — в сторону как <имя>.corrupt-<время>, байты не теряются."""
    path = Path(path)
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + f"{time.time_ns() % 1_000_000_000:09d}Z"
    target = path.with_name(f"{path.name}.corrupt-{stamp}")
    os.replace(path, target)
    return target


class GatewayStateError(RuntimeError):
    """Состояние шлюза испорчено, и восстановить его нечем."""


class Gateway:
    def __init__(self, root, token, http=None, now=time.time):
        self.dir = Path(root) / "gateway"
        self.inbox = self.dir / "inbox"
        self.outbox = self.dir / "outbox"
        self.state_path = self.dir / "bot_state.json"
        self.token = token
        self.http = http or self._http
        self.now = now
        self.restored_from_backup = None
        for d in (self.inbox, self.outbox):
            d.mkdir(parents=True, exist_ok=True)
        self.state = self._load()

    # ------------------------------------------------------------ state

    def _read_state(self, path):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("salt"), str) or not data["salt"]:
            raise ValueError("состояние шлюза без соли")
        return data

    def _load(self):
        """Состояние шлюза. Испорченный файл НЕ заменяется чистым листом.

        Новая соль сменила бы коды всех клиентов (ответы по старым заказам
        некуда отправить), а offset 0 заставил бы Telegram прислать старые
        сообщения ещё раз (повторные заказы). Поэтому: испорченный файл — в
        карантин, состояние — из резервной копии; нет копии — шлюз не стартует.
        """
        backup = self.state_path.with_name(self.state_path.name + ".bak")
        if not self.state_path.exists() and not backup.exists():
            data = {}                                  # первый запуск
        else:
            try:
                data = self._read_state(self.state_path)
            except Exception:
                damaged = None
                if self.state_path.exists():
                    damaged = quarantine_file(self.state_path)
                try:
                    data = self._read_state(backup)
                except Exception:
                    raise GatewayStateError(
                        f"Состояние шлюза повреждено"
                        + (f" (отложено: {damaged.name})" if damaged else "")
                        + ", резервной копии нет. Шлюз не запущен, чтобы не сменить коды клиентов "
                        "и не принять старые сообщения повторно. Восстанови bot_state.json или, "
                        "если согласен начать с чистого листа, удали его и запусти снова.") from None
                self.restored_from_backup = damaged.name if damaged else "bot_state.json"
                print(f"[шлюз] состояние восстановлено из резервной копии; испорченный файл: "
                      f"{self.restored_from_backup}", file=sys.stderr)
        data.setdefault("salt", secrets.token_hex(16))
        data.setdefault("offset", 0)
        data.setdefault("clients", {})        # код → chat_id
        data.setdefault("hits", {})           # код → [время сообщений]
        data.setdefault("orders", {})         # код → [время заказов]
        data.setdefault("global", {})         # "orders"/"inbox" → [время]
        return data

    def _save(self):
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state), encoding="utf-8")
        if self.state_path.exists():
            # Прошлое целое состояние — резервная копия на случай порчи.
            try:
                self._read_state(self.state_path)
            except Exception:
                # Файл испортился, пока бот работал: состояние в памяти верное и будет
                # записано, а испорченные байты откладываются — порча диска не пропадает молча.
                quarantine_file(self.state_path)
            else:
                os.replace(self.state_path, self.state_path.with_name(self.state_path.name + ".bak"))
        os.replace(tmp, self.state_path)

    def client_code(self, chat_id) -> str:
        code = hashlib.sha256(f"{self.state['salt']}:{chat_id}".encode()).hexdigest()[:16]
        self.state["clients"][code] = chat_id
        return code

    def _rate_ok(self, code, bucket, limit):
        now = self.now()
        times = [t for t in self.state[bucket].get(code, []) if now - t < 3600]
        ok = len(times) < limit
        if ok:
            times.append(now)
        self.state[bucket][code] = times
        return ok

    def _prune(self):
        """Забыть счётчики, в которых нет событий за последний час: иначе файл
        состояния растёт с каждым новым собеседником бота."""
        now = self.now()
        for bucket in ("hits", "orders", "global"):
            fresh = {}
            for key, times in self.state[bucket].items():
                kept = [t for t in times if now - t < 3600]
                if kept:
                    fresh[key] = kept
            self.state[bucket] = fresh

    # ------------------------------------------------------------ telegram

    def _http(self, method, payload):
        req = urllib.request.Request(API.format(token=self.token, method=method),
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=40) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def send(self, chat_id, text):
        for start in range(0, max(1, len(text)), MAX_TEXT):
            self.http("sendMessage", {"chat_id": chat_id, "text": text[start:start + MAX_TEXT],
                                      "disable_web_page_preview": True})

    # ------------------------------------------------------------ inbox

    def _to_inbox(self, item):
        item["id"] = uuid.uuid4().hex
        # Имя начинается со времени: стойка обрабатывает сообщения по порядку
        # (заказ раньше, чем «/paid» к нему).
        name = f"{time.time_ns():020d}-{item['id']}"
        tmp = self.inbox / f".{name}.tmp"
        tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.inbox / f"{name}.json")

    def on_message(self, message):
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            return                                  # только личные сообщения
        chat_id = chat.get("id")
        text = message.get("text")
        if chat_id is None:
            return
        code = self.client_code(chat_id)
        if not self._rate_ok(code, "hits", MESSAGES_PER_HOUR):
            return                                  # молча: не тратим силы на флуд
        if not isinstance(text, str):
            self.send(chat_id, "Я понимаю только текст. Файлы и фото пока не принимаю.")
            return
        kind, data = parse(text[:MAX_TEXT])
        if kind == "help":
            self.send(chat_id, HELP)
            return
        if kind == "unknown":
            # Вопрос клиента уходит Симу: по мандату client_replies он ответит из
            # правил сервиса (цена, языки, оплата, сроки), без мандата — подсказкой.
            kind, data = "question", {"text": text[:2000]}
        if kind == "order":
            if not data["text"]:
                self.send(chat_id, "Под строкой с языками пришлите текст для перевода.")
                return
            if not self._rate_ok(code, "orders", ORDERS_PER_HOUR):
                self.send(chat_id, "Слишком много заказов за час. Попробуйте позже.")
                return
            if not self._rate_ok("orders", "global", ALL_ORDERS_PER_HOUR):
                self.send(chat_id, "Сейчас слишком много заказов. Попробуйте через час.")
                return
        if not self._rate_ok("inbox", "global", ALL_INBOX_PER_HOUR):
            self.send(chat_id, "Сейчас слишком много сообщений. Попробуйте через час.")
            return
        if kind == "order":
            self._to_inbox({"type": "order", "client": code, **data, "at": self.now()})
        elif kind == "paid":
            self._to_inbox({"type": "paid_claim", "client": code, **data, "at": self.now()})
        elif kind == "status":
            self._to_inbox({"type": "status", "client": code, **data, "at": self.now()})
        elif kind == "question":
            self._to_inbox({"type": "question", "client": code, **data, "at": self.now()})

    def poll_once(self, timeout=25):
        resp = self.http("getUpdates", {"offset": self.state["offset"], "timeout": timeout,
                                        "allowed_updates": ["message"]})
        for update in resp.get("result", []):
            self.state["offset"] = max(self.state["offset"], int(update["update_id"]) + 1)
            if "message" in update:
                try:
                    self.on_message(update["message"])
                except Exception as exc:          # один плохой апдейт не роняет шлюз
                    print(f"[шлюз] ошибка сообщения: {type(exc).__name__}", file=sys.stderr)
        self._prune()
        self._save()

    # ------------------------------------------------------------ outbox

    @staticmethod
    def _rejected(exc) -> bool:
        """Telegram answered «no» (HTTP error): the message surely did not arrive.
        Anything else (timeout, lost connection) may have arrived — ambiguous."""
        return isinstance(exc, urllib.error.HTTPError)

    def _write_item(self, path, item):
        tmp = path.with_name("." + path.name + ".tmp")
        tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _log_ambiguous(self, item, path):
        """IS-005: a message was sent again after a failure that may have hidden a delivery.
        The owner sees it (pgi стыки) and can ask the client; nothing is decided here."""
        log = self.dir / AMBIGUOUS_LOG
        try:
            entries = json.loads(log.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                entries = []
        except (OSError, ValueError):
            entries = []
        entries.append({"at": self.now(), "client": item.get("client"), "message": path.stem,
                        "error": item["ambiguous"].get("error"), "part": item["ambiguous"].get("part")})
        tmp = log.with_name("." + log.name + ".tmp")
        tmp.write_text(json.dumps(entries[-MAX_AMBIGUOUS:], ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, log)

    def flush_outbox(self):
        """Send replies. Each delivered part is written down at once, so a later
        failure never makes the client receive the same part twice. After an
        ambiguous failure the repeat is marked for the client and logged for the owner."""
        sent = 0
        for path in sorted(self.outbox.glob("*.json")):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                chat_id = self.state["clients"].get(str(item.get("client", "")))
                if chat_id is None:
                    path.unlink()
                    continue
                text = str(item.get("text", ""))
                parts = [text[i:i + MAX_TEXT] for i in range(0, max(1, len(text)), MAX_TEXT)]
                done = int(item.get("parts_sent", 0))
                for index in range(done, len(parts)):
                    part = parts[index]
                    repeat = (item.get("ambiguous") or {}).get("part") == index
                    if repeat:
                        part = REPEAT_MARK + part
                    try:
                        self.http("sendMessage", {"chat_id": chat_id, "text": part,
                                                  "disable_web_page_preview": True})
                    except Exception as exc:
                        if not self._rejected(exc):
                            item["ambiguous"] = {"part": index, "error": type(exc).__name__}
                            self._write_item(path, item)
                        raise
                    if repeat:
                        self._log_ambiguous(item, path)
                        item.pop("ambiguous", None)
                    item["parts_sent"] = index + 1
                    if index + 1 < len(parts):
                        self._write_item(path, item)
                sent += 1
                path.unlink()
            except Exception as exc:
                print(f"[шлюз] не отправлено {path.name}: {type(exc).__name__}", file=sys.stderr)
        return sent

    def run(self):
        print("[шлюз] работает. Остановить: Ctrl+C")
        while True:
            try:
                self.flush_outbox()
                self.poll_once(timeout=10)
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                print(f"[шлюз] сбой связи: {type(exc).__name__} — повтор через 10 с", file=sys.stderr)
                time.sleep(10)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Telegram-шлюз Сима")
    parser.add_argument("--root", default="symbiont_data")
    args = parser.parse_args(argv)
    token = os.environ.get("SYMBIONT_TG_TOKEN", "").strip()
    if not re.fullmatch(r"\d{1,20}:[\w-]{30,}", token):
        print("Нет токена бота. В Termux (не в чате): export SYMBIONT_TG_TOKEN=<токен от @BotFather>")
        return 2
    try:
        Gateway(args.root, token).run()
    except GatewayStateError as exc:
        print(f"[шлюз] {exc}")
        return 3
    except KeyboardInterrupt:
        print("\n[шлюз] остановлен.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
