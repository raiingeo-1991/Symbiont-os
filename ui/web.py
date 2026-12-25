"""Веб-интерфейс Симбионта: чат и консоль разработчика в браузере телефона или ноутбука.

Экраны: Чат, Здоровье, Память, Журнал и тела, а во вкладке «Ещё» — Закон,
Иммунитет и Идентичность. Всё, кроме чата, только показывает и ничего не меняет.

Запуск:
    python symbiont_core.py --web            # порт 8765
    python symbiont_core.py --web --port 9000

Откройте ссылку, которую напечатает команда (в ней одноразовый ключ доступа).
На телефоне её можно добавить на главный экран, и она будет выглядеть как приложение.

Безопасность (Закон: «возможность ≠ разрешение»):
- сервер слушает только 127.0.0.1, то есть доступен лишь с этого же устройства;
- каждый запуск получает свой случайный ключ; без него API ничего не отдаёт;
- заголовок Host проверяется, чтобы чужой сайт не достучался через подмену адреса;
- запись одна — сообщение в чат, и проходит она тем же путём, что и в оболочке:
  с проверкой «симбионт передан на другое устройство»;
- ошибки не глотаются: каждая пишется в stderr и возвращается в ответе.
"""
from __future__ import annotations

import ast
import json
import secrets
import sys
import socket
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse
from core.provenance import OWNER as _OWNER, acting_as as _acting_as
from core.utils import same_secret, terminal_safe, whole_text

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_CHAT_CHARS = 4000
MAX_BODY_BYTES = 64 * 1024
MAX_SILENT = 32         # соединений, которые открыты, но ещё ничего не спросили
INDEX_FILE = Path(__file__).with_name("web_index.html")


# ------------------------------------------------------------------ данные


def optional_modules(core_module) -> Dict[str, Any]:
    """Какие необязательные модули ядра не загрузились.

    В symbiont_core.py модули подключаются через ``try: import ... except: X = None``.
    Здесь мы находим все такие имена и смотрим, какие из них стали None,
    чтобы молчаливый сбой стал видимым.
    """
    source_path = Path(core_module.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    names: List[str] = []
    for node in tree.body:
        if not isinstance(node, ast.Try):
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.ImportFrom):
                names += [a.asname or a.name for a in stmt.names]
            elif isinstance(stmt, ast.Import):
                names += [a.asname or a.name.split(".")[0] for a in stmt.names]
    missing = [n for n in names if getattr(core_module, n, None) is None]
    return {"total": len(names), "loaded": len(names) - len(missing), "missing": missing}


def _layer(name: str, ok: Optional[bool], state: str) -> Dict[str, Any]:
    # ok: True — всё хорошо, False — тревога, None — выключено или не настроено.
    return {"name": name, "ok": ok, "state": state}


def build_health(sym, core_module) -> Dict[str, Any]:
    st = sym.status()
    journal = st.get("journal") or {}
    integrity = st.get("memory_integrity") or {}
    sis = st.get("sis_integrity") or {}
    immune = st.get("immune_memory") or {}
    continuity = st.get("continuity") or {}
    security = st.get("security") or {}
    permissions = st.get("permissions") or {}
    allowed = sorted(k for k, v in permissions.items() if v)

    # Закон: зелёный только если владелец утвердил его и файлы совпадают.
    # Не утверждён — серый (нужно действие владельца), изменён или повреждён — тревога.
    law_state = "нет модуля"
    law_ok: Optional[bool] = None
    law = getattr(sym, "law", None)
    if law is not None:
        lm = core_module.law_module
        state, _details = law.state()
        law_state = {lm.MATCH: "утверждён", lm.NOT_APPROVED: "не утверждён",
                     lm.CHANGED: "ИЗМЕНЁН", lm.BROKEN: "ПОВРЕЖДЁН"}.get(state, str(state))
        law_ok = True if state == lm.MATCH else (None if state == lm.NOT_APPROVED else False)

    sis_on = bool(sis.get("enabled"))
    layers = [
        _layer("PermissionGate", True,
               "всё запрещено" if not allowed else f"разрешено: {len(allowed)}"),
        _layer("Закон", law_ok, law_state),
        _layer("Целостность памяти",
               integrity.get("valid") if integrity.get("valid") is not None else None,
               str(integrity.get("status", "?"))),
        _layer("SIS · якоря", bool(sis.get("valid")) if sis_on else False,
               "OK" if sis_on and sis.get("valid") else ("ВЫКЛЮЧЕН" if not sis_on else "НЕ СХОДИТСЯ")),
        _layer("Иммунная память", bool(immune.get("verified")) if immune.get("enabled") else False,
               "OK" if immune.get("verified") else ("выключена" if not immune.get("enabled") else "не сходится")),
        _layer("Журнал событий", bool(journal.get("valid")),
               "цепочка OK" if journal.get("valid") else "ЦЕПОЧКА НАРУШЕНА"),
        _layer("SCA-1 непрерывность", True if continuity.get("enabled") else None,
               "включена" if continuity.get("enabled") else "выключена"),
        # Предупреждение — тоже повод посмотреть, поэтому зелёный только без замечаний.
        _layer("Безопасность (bootstrap)",
               security.get("critical_count", 0) == 0 and security.get("warning_count", 0) == 0,
               str(security.get("status", "?"))),
    ]

    worker = st.get("immunity_worker") or {}
    return {
        "symbiont_id": st.get("symbiont_id"),
        "faults": sym.startup_faults(),
        "modules": optional_modules(core_module),
        "memory_count": st.get("memory_count"),
        "journal_events": journal.get("events"),
        "law_ok": law_ok,
        "layers": layers,
        "security_findings": security.get("findings") or [],
        "permissions_allowed": allowed,
        "immunity": {
            "running": worker.get("running"),
            "last_run": worker.get("last_run"),
            "last_error": worker.get("last_error"),
            "unread_alerts": worker.get("unread_alerts"),
        },
        "transferred_out": bool(getattr(sym, "transferred_out", None)),
    }


def build_memory(sym, query: str = "", limit: int = 50) -> Dict[str, Any]:
    integrity = getattr(sym, "memory_integrity", None)
    pending_ids = set()
    if integrity is not None:
        pending_ids = {p["memory_id"] for p in integrity.pending()}
    if query:
        records = sym.memory.search(query, limit=limit, mark=False)
    else:
        records = sym.memory.all_memories(limit=limit)
    items = []
    for r in records:
        items.append({
            "id": r.memory_id,
            "text": r.text,
            "kind": r.kind,
            "importance": r.importance,
            "created_at": r.created_at,
            "source": r.source,
            "pending": r.memory_id in pending_ids,
        })
    return {"count": sym.memory.count(), "items": items}


def build_journal(sym, limit: int = 40) -> Dict[str, Any]:
    st = sym.status()
    events = sym.journal.all_events()[-limit:]
    items = [{
        "time": e.get("time"),
        "type": e.get("type"),
        "hash": str(e.get("hash", ""))[:12],
        "previous": str(e.get("previous", ""))[:12],
    } for e in reversed(events)]
    backups = _list_backups(Path(sym.root))
    return {
        "valid": bool((st.get("journal") or {}).get("valid")),
        "events": items,
        "bodies": st.get("bodies") or {},
        "device": st.get("device") or {},
        "backups": backups,
    }


def _list_backups(root: Path) -> List[Dict[str, Any]]:
    # Резервные копии пока делаются переносом (.symtr). Показываем те, что лежат рядом.
    found = []
    for path in sorted(root.parent.glob("*.symtr")):
        found.append({"name": path.name, "bytes": path.stat().st_size})
    return found


def build_law(sym, core_module) -> Dict[str, Any]:
    """Все статьи Закона со статусом проверки LawGuard. Только чтение: в иммунную память не пишет."""
    law = getattr(sym, "law", None)
    if law is None:
        return {"available": False, "rules": []}
    report = core_module.law_module.check_law(sym, law)
    current = (report.get("law_details") or {}).get("current") or {}
    return {
        "available": True,
        "state": report.get("law_state"),
        "alarm": bool(report.get("alarm")),
        "version": current.get("version"),
        "md_sha256": current.get("md_sha256"),
        "json_sha256": current.get("json_sha256"),
        "counts": report.get("counts") or {},
        "error": report.get("error"),
        "rules": [{
            "article": r.get("article"),
            "title": r.get("title"),
            "severity": r.get("severity"),
            "status": r.get("status"),
            "evidence": r.get("evidence"),
        } for r in report.get("rules", [])],
    }


def build_immunity(sym, limit: int = 30) -> Dict[str, Any]:
    """Находки иммунитета. Тревоги читаются из журнала, а не забираются из очереди,
    чтобы оболочка тоже их увидела."""
    st = sym.status()
    worker = st.get("immunity_worker") or {}
    alerts = [{"time": e.get("time"),
               "reason": (e.get("payload") or {}).get("what") or (e.get("payload") or {}).get("reason")}
              for e in sym.journal.all_events() if e.get("type") == "security.immunity.alert"]
    evidence = []
    immune = getattr(sym, "immune_memory", None)
    if immune is not None:
        for item in immune.list_evidence()[-limit:]:
            evidence.append({
                "at": item.get("observed_at"),
                "kind": item.get("evidence_kind"),
                "source": item.get("source_event_type"),
                "summary": item.get("summary"),
            })
    return {
        "worker": {
            "running": worker.get("running"),
            "interval_hours": round((worker.get("interval_seconds") or 0) / 3600, 1),
            "runs": worker.get("runs"),
            "last_run": worker.get("last_run"),
            "last_error": worker.get("last_error"),
            "last_summary": worker.get("last_summary"),
        },
        "immune_memory": st.get("immune_memory") or {},
        "cross_check": getattr(sym, "immune_cross_check", None),
        "cross_check_error": getattr(sym, "immune_cross_check_error", None),
        "alerts": list(reversed(alerts[-limit:])),
        "evidence": list(reversed(evidence)),
    }


def build_identity(sym) -> Dict[str, Any]:
    st = sym.status()
    transferred = getattr(sym, "transferred_out", None)
    return {
        "symbiont_id": st.get("symbiont_id"),
        "public_key": st.get("public_key"),
        "node_key_loaded": getattr(sym, "scp_identity", None) is not None,
        "device": st.get("device") or {},
        "bodies": st.get("bodies") or {},
        "continuity": st.get("continuity") or {},
        "witness_error": getattr(sym, "continuity_witness_error", None),
        "sis": st.get("sis_integrity") or {},
        "transferred_out": transferred if isinstance(transferred, dict) else bool(transferred),
        "root": str(Path(sym.root).resolve()),
    }


# CD-08: команды терминала в веб-чате — не разговор и не память.
COMMAND_TABS = {
    "memory": "Память", "memory2": "Память", "память2": "Память", "recall": "Память",
    "today": "Память", "remember": "Память", "обо": "Память", "links": "Память",
    "pattern": "Память", "emotions": "Память",
    "status": "Здоровье", "verify": "Здоровье", "memory-integrity": "Здоровье",
    "law": "Ещё → Закон", "закон": "Ещё → Закон",
    "immunity": "Ещё → Иммунитет", "pgi": "Ещё → Иммунитет",
    "tsk": "Ещё → Идентичность", "witness": "Ещё → Идентичность",
    "свидетель": "Ещё → Идентичность",
    "body": "Журнал и тела", "тело": "Журнал и тела",
}
WEB_HELP = ("Здесь чат: просто пиши, как человеку. Вкладки внизу — Здоровье, Память, "
            "Журнал и тела, а в «Ещё» — Закон, Иммунитет и Идентичность. "
            "Команды вроде recall или status работают в терминале (Termux).")


def command_in_chat(text: str):
    """Если сообщение — команда терминала, вернуть (команда, аргумент), иначе None.

    Таблица команд — та же, что в оболочке. Русское слово-команда считается
    командой, только если оно написано одно: «закон» — команда, «закон о птицах …» — разговор.
    """
    from ui.shell import Shell
    raw = " ".join(str(text or "").split())
    low = raw.lower()
    if low == "обо мне" or low.startswith("обо мне "):
        return "обо", raw[8:].strip()
    cmd, _, arg = raw.partition(" ")
    cmd = cmd.lower()
    if cmd not in Shell.COMMANDS:
        return None
    if arg and not cmd.isascii():
        return None
    return cmd, arg.strip()


def chat(sym, text: str) -> Dict[str, Any]:
    if getattr(sym, "transferred_out", None):
        return {"ok": False, "error": "Симбионт передан на другое устройство. Здесь он только для чтения."}
    command = command_in_chat(text)
    if command is not None:
        cmd, arg = command
        if cmd == "say" and arg:
            text = arg
        elif cmd == "help":
            return {"ok": True, "response": WEB_HELP, "links": []}
        else:
            tab = COMMAND_TABS.get(cmd)
            where = f"Здесь то же самое — во вкладке «{tab}»." if tab else \
                "Она работает в терминале: запусти Сима в Termux."
            return {"ok": True, "response": f"«{cmd}» — это команда терминала. {where}", "links": []}
    # Door: the web page opened with the owner's token. Its chat is the owner
    # talking (provenance OWNER); the page itself runs no terminal commands.
    with _acting_as(_OWNER):
        result = sym.converse(text)
    links = [{"text": l["with"].text[:80], "strength": l["strength"]}
             for l in result.get("links", [])[:3]]
    response = result["response"]
    if result.get("model_note"):
        response = f"{response}\n\n[{result['model_note']}]"
    return {"ok": True, "response": response, "links": links}


# ------------------------------------------------------------------ сервер


class Crowd:
    """Соединения, которые открыты, но ещё ничего не спросили.

    Открыть их может любая программа на устройстве, ключ для этого не нужен. Без предела чужая программа занимала
    все файлы процесса, и Сим не мог открыть собственную память: сказанное в эту минуту пропадало. Теперь новое
    молчащее соединение вытесняет самое старое. Владелец спрашивает сразу и под вытеснение не попадает.
    """

    def __init__(self, limit=MAX_SILENT):
        self.limit, self.silent, self.lock = limit, [], threading.Lock()

    def came(self, connection):
        with self.lock:
            self.silent.append(connection)
            for old in self.silent[:-self.limit]:
                try:
                    old.shutdown(socket.SHUT_RDWR)      # его поток увидит конец и закроет всё сам
                except OSError:
                    pass
            del self.silent[:-self.limit]

    def spoke(self, connection):
        """Прислало запрос целиком или закрылось."""
        with self.lock:
            if connection in self.silent:
                self.silent.remove(connection)


class _Server(ThreadingHTTPServer):
    daemon_threads = True           # Ctrl+C не ждёт зависших соединений
    request_queue_size = 64

    def __init__(self, *args, **kwargs):
        self.crowd = Crowd()
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        self.crowd.came(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        self.crowd.spoke(request)
        super().shutdown_request(request)

    def handle_error(self, request, client_address):
        # Собеседник ушёл, не дослушав, — не поломка: разбор на полэкрана владельцу не нужен.
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class WebApp:
    """Связывает HTTP-запросы с одним экземпляром Симбионта.

    Сервер многопоточный: браузер (особенно Chrome на телефоне) заранее открывает
    пустые соединения и держит их. Однопоточный сервер ждал бы на таком соединении
    и не отвечал на настоящие запросы. Поэтому каждое соединение — свой поток,
    а все обращения к Симбионту идут строго по одному, под общим замком.
    """

    def __init__(self, sym, core_module, port: int = DEFAULT_PORT, token: Optional[str] = None):
        self.sym = sym
        self.core = core_module
        self.port = port
        self.token = token or secrets.token_urlsafe(24)
        self.lock = threading.Lock()

    def url(self) -> str:
        return f"http://{HOST}:{self.port}/?t={self.token}"

    def allowed_hosts(self):
        return {f"{HOST}:{self.port}", f"localhost:{self.port}"}

    def token_ok(self, given: Optional[str]) -> bool:
        return bool(given) and same_secret(given, self.token)

    def make_server(self) -> _Server:
        app = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "SymbiontWeb/1"
            timeout = 15            # пустое соединение закрывается через 15 секунд

            def parse_request(self):
                whole = super().parse_request()
                self.server.crowd.spoke(self.connection)
                return whole

            def log_message(self, fmt, *args):  # тише стандартного вывода, но не молча
                sys.stderr.write("[web] " + terminal_safe((fmt % args).replace(app.token, "…"))[:300] + "\n")

            def _send(self, code: int, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 "script-src 'self' 'unsafe-inline'; connect-src 'self'; "
                                 "frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, data: Dict[str, Any]):
                self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"),
                           "application/json; charset=utf-8")

            def _guard(self) -> bool:
                if self.headers.get("Host", "") not in app.allowed_hosts():
                    self._json(403, {"error": "неверный Host"})
                    return False
                return True

            def _api_guard(self) -> bool:
                if not self._guard():
                    return False
                if not app.token_ok(self.headers.get("X-Symbiont-Token")):
                    self._json(401, {"error": "нужен ключ доступа из ссылки запуска"})
                    return False
                return True

            def _run(self, fn):
                try:
                    with app.lock:
                        self._json(200, fn())
                except Exception as exc:  # ошибка видна и владельцу, и в stderr
                    traceback.print_exc(file=sys.stderr)
                    self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

            def do_GET(self):
                parsed = urlparse(self.path)
                params = parse_qs(parsed.query)
                if parsed.path in ("/", "/index.html"):
                    if not self._guard():
                        return
                    self._send(200, INDEX_FILE.read_bytes(), "text/html; charset=utf-8")
                    return
                if parsed.path == "/favicon.ico":       # браузер просит сам; ключа у него нет
                    self._send(204, b"", "image/x-icon")
                    return
                if not self._api_guard():
                    return
                if parsed.path == "/api/health":
                    self._run(lambda: build_health(app.sym, app.core))
                elif parsed.path == "/api/memory":
                    q = (params.get("q") or [""])[0][:200]
                    self._run(lambda: build_memory(app.sym, q))
                elif parsed.path == "/api/journal":
                    self._run(lambda: build_journal(app.sym))
                elif parsed.path == "/api/law":
                    self._run(lambda: build_law(app.sym, app.core))
                elif parsed.path == "/api/immunity":
                    self._run(lambda: build_immunity(app.sym))
                elif parsed.path == "/api/identity":
                    self._run(lambda: build_identity(app.sym))
                else:
                    self._json(404, {"error": "нет такого адреса"})

            def do_POST(self):
                if not self._api_guard():
                    return
                if urlparse(self.path).path != "/api/chat":
                    self._json(404, {"error": "нет такого адреса"})
                    return
                if not self.headers.get("Content-Type", "").startswith("application/json"):
                    self._json(415, {"error": "нужен JSON"})
                    return
                length = self.headers.get("Content-Length") or ""
                length = int(length) if length.isascii() and length.isdecimal() and len(length) < 10 else 0
                if length <= 0 or length > MAX_BODY_BYTES:
                    self._json(413, {"error": "пустое или слишком большое сообщение"})
                    return
                try:
                    data = json.loads(self.rfile.read(length).decode("utf-8"))
                    text = whole_text(data["text"]).strip() if isinstance(data["text"], str) else ""
                except (ValueError, TypeError, KeyError, RecursionError):
                    self._json(400, {"error": "не удалось прочитать JSON"})
                    return
                if not text or len(text) > MAX_CHAT_CHARS:
                    self._json(400, {"error": f"сообщение от 1 до {MAX_CHAT_CHARS} символов"})
                    return
                self._run(lambda: chat(app.sym, text))

            def _not_allowed(self):
                self._json(405, {"error": "метод не разрешён"})

            do_PUT = do_DELETE = do_PATCH = _not_allowed

        return _Server((HOST, self.port), Handler)


def run(sym, core_module, port: int = DEFAULT_PORT) -> None:
    app = WebApp(sym, core_module, port)
    server = app.make_server()
    print("Симбионт в браузере. Откройте на этом устройстве:")
    print(f"  {app.url()}")
    print("Ссылку никому не пересылайте: в ней ключ доступа. Остановить: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
        sym.close()
