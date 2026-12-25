"""Карта дверей Симбионта (идея 2 защиты входов).

Каждое место, где в Симбионт что-то приходит снаружи (вход) или откуда
что-то уходит наружу (выход), описано здесь паспортом:

* метка происхождения (core/provenance.py), которую дверь ставит на вход;
* модули и виды внешних вызовов, которые ей принадлежат;
* выключатель владельца (право в PermissionGate или своё правило);
* лимиты и проверки формы;
* куда ведёт пришедшее;
* событие отказа в журнале (для иммунитета) и цель для фаззинга (для учений).

Закон карты проверяется тестом (tests/test_doors.py): сканер ищет в коде
сокеты, HTTP-клиенты и серверы, запуск программ. Вызов вне заявленной двери —
это забытая незащищённая дверь, и тест падает. Спящие двери (код есть, но его
никто не вызывает) тоже названы: если их начнут вызывать, тест упадёт, пока
дверь не получит паспорт и защиту.

Решения владельца (20 декабря 2026): новые двери закрыты по умолчанию; P2P по
умолчанию пускает только адреса домашней сети.
"""
from __future__ import annotations

import ast
import ipaddress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from core import provenance as P

IN, OUT, LOCAL = "in", "out", "local"
ACTIVE, DORMANT = "active", "dormant"

# Виды внешних вызовов, которые ищет сканер.
SOCKET, HTTP_CLIENT, HTTP_SERVER, SUBPROCESS, FILES = (
    "socket", "http_client", "http_server", "subprocess", "files",
)


@dataclass(frozen=True)
class Door:
    door_id: str
    direction: str                      # in / out / local
    label: str                          # метка происхождения входа
    modules: Tuple[Tuple[str, str], ...]  # (модуль, вид вызова) — что принадлежит двери
    transport: str
    switch: Optional[str]               # право PermissionGate; None — см. switch_note
    switch_note: str = ""
    limits: Tuple[str, ...] = ()
    checks: Tuple[str, ...] = ()
    reaches: Tuple[str, ...] = ()
    reject_event: str = ""
    fuzz_target: str = ""
    status: str = ACTIVE
    dormant_entry: Tuple[str, ...] = ()  # для спящих: функции, которые никто не должен вызывать
    notes: str = ""


DOORS: Tuple[Door, ...] = (
    # ------------------------------------------------------------ входы
    Door(
        "owner.terminal", IN, P.OWNER,
        modules=(("ui/shell.py", SUBPROCESS),),
        transport="терминал Termux (stdin)",
        switch=None, switch_note="дверь владельца: всегда открыта на его устройстве",
        limits=("вставка в несколько строк — один текст: команды из неё не выполняются",),
        checks=("clean_input", "вставленный текст хранится как показанный, а не сказанный владельцем"),
        reaches=("все команды владельца",),
        notes="subprocess здесь — учения и тесты, которые запускает сам владелец",
    ),
    Door(
        "owner.web", IN, P.OWNER,
        modules=(("ui/web.py", HTTP_SERVER),),
        transport="HTTP на 127.0.0.1",
        switch=None, switch_note="запускается командой владельца; вход по токену",
        limits=("тело запроса до 64 КБ", "сообщение до 4000 символов", "молчащих соединений не больше 32"),
        checks=("токен (hmac.compare_digest)", "заголовок Host", "только 127.0.0.1"),
        reaches=("разговор, чтение состояния; команды терминала не выполняет",),
        fuzz_target="ui.web.WebApp",
        notes="на Android 127.0.0.1 общий для всех приложений: защищает только токен",
    ),
    Door(
        "p2p.tcp", IN, P.PEER,
        modules=(("core/p2p_network.py", SOCKET),),
        transport="TCP, порт 51000",
        switch="network_receive",
        limits=("12 соединений в минуту с адреса", "4 одновременных с адреса",
                "32 одновременных всего", "кадр до 1 МБ", "сессия до 12 с",
                "только домашняя сеть (SYMBIONT_P2P_SCOPE=home)"),
        checks=("взаимное рукопожатие SCP-1", "привязка ядро↔узел, подтверждённая TSK"),
        reaches=("квесты (предложения)", "входящие выплаты", "синхронизация памяти"),
        reject_event="security.p2p_rejected",
        fuzz_target="core.p2p_network.P2PNetwork._recv_tcp_frame",
    ),
    Door(
        "p2p.udp_beacon", IN, P.UNKNOWN,
        modules=(("core/p2p_network.py", SOCKET), ("core/utils.py", SOCKET)),
        transport="UDP, порт 50999",
        switch="network_receive",
        limits=("60 маяков в минуту с адреса", "датаграмма до 4 КБ", "в память не больше 10 новых устройств в сутки",
                "только домашняя сеть (SYMBIONT_P2P_SCOPE=home)"),
        checks=("подпись маяка", "привязка к известному узлу"),
        reaches=("каталог соседей",),
        reject_event="security.p2p_rejected",
        fuzz_target="core.p2p_network.P2PNetwork._verify_beacon_wire",
        notes="core/utils.py: UDP connect к 8.8.8.8 только узнаёт свой адрес, пакет не уходит",
    ),
    Door(
        "gateway.inbox", IN, P.CLIENT,
        modules=(),
        transport="файлы <данные>/gateway/inbox/*.json от процесса шлюза",
        switch=None, switch_note="правила услуги: приём только после утверждения владельцем",
        limits=("файл до 64 КБ", "5 заказов в час на клиента (шлюз)"),
        checks=("код клиента ^[0-9a-f]{16}$", "известный тип сообщения"),
        reaches=("заказы (Work)", "заметка об оплате для владельца"),
        reject_event="service.desk.bad_message",
        fuzz_target="core.service_desk.ServiceDesk.handle",
    ),
    Door(
        "gateway.telegram", IN, P.CLIENT,
        modules=(("gateway/telegram_bot.py", HTTP_CLIENT),),
        transport="Telegram Bot API (отдельный процесс, без ядра)",
        switch=None, switch_note="процесс шлюза запускает владелец; без токена не работает",
        limits=("текст до 4000 символов", "только текст, без файлов"),
        checks=("клиент — анонимный код (соль шлюза)",),
        reaches=("gateway.inbox",),
    ),
    Door(
        "sensor.microphone", IN, P.SENSOR,
        modules=(("core/hearing.py", SUBPROCESS),),
        transport="распознанный текст с микрофона; звук вокруг (parec или arecord), только в оперативную память",
        switch="ambient_listen",
        checks=("минимальная длина", "запись в память как source=mic (ждёт подтверждения)"),
        reaches=("память (не в мышление до подтверждения)",),
    ),
    Door(
        "sensor.android", IN, P.SENSOR,
        modules=(("core/android_bridge.py", SUBPROCESS),),
        transport="Termux:API (termux-* команды)",
        switch="sensor_read",
        switch_note="ещё location_read, device_speak, device_notify, device_vibrate",
        reaches=("сенсоры, GPS, батарея; голос и уведомления — выходы",),
    ),
    Door(
        "local.backup_check", LOCAL, P.SELF,
        modules=(("core/transfer.py", SUBPROCESS),),
        transport="второй процесс Python на этом же устройстве",
        switch=None, switch_note="только по команде владельца: «копия», «копия проверить», --restore-copy",
        limits=("не дольше 10 минут", "временная папка, стирается после проверки",
                "распакованное не больше 2 ГБ и свободного места"),
        checks=("пароль и целостность файла до распаковки", "пути внутри архива"),
        reaches=("пробный запуск Сима из копии; живую память не трогает",),
    ),
    Door(
        "import.memory_sync", IN, P.IMPORT,
        modules=(),
        transport="снимок памяти с другого устройства (через P2P)",
        switch="network_receive",
        checks=("тот же symbiont_id", "протокол", "не перезаписывает локальное"),
        reaches=("память (чужие записи ждут подтверждения)",),
    ),
    Door(
        "model.llm", IN, P.MODEL,
        modules=(("core/llm_openai.py", HTTP_CLIENT), ("core/llm_provider.py", HTTP_CLIENT)),
        transport="HTTP к Ollama / OpenAI-совместимому серверу",
        switch="external_ai", switch_note="для удалённых; локальная модель (127.0.0.1) — без права",
        checks=("https для удалённых", "RemoteLLMGuard на каждом вызове: модель берут через guarded_llm()"),
        reaches=("ответы в разговоре; инструменты только читают",),
    ),
    # ------------------------------------------------------------ выходы
    Door(
        "exit.p2p_send", OUT, P.SELF,
        modules=(("core/p2p_network.py", SOCKET),),
        transport="TCP к пиру",
        switch="network_send",
        checks=("конверт SCP-1",),
    ),
    Door(
        "exit.gateway_outbox", OUT, P.SELF,
        modules=(),
        transport="файлы <данные>/gateway/outbox/*.json",
        switch=None, switch_note="только ответы на заказы через стойку",
        checks=("автопилот: числа, ссылки, алфавит, обратный перевод",),
    ),
    Door(
        "exit.remote_llm", OUT, P.SELF,
        modules=(("core/llm_openai.py", HTTP_CLIENT),),
        transport="HTTPS к удалённой модели",
        switch="external_ai",
        checks=("RemoteLLMGuard: external_ai на каждом вызове", "ловушки в тексте (core/canaries.py)",
                "ключ только из переменной окружения"),
    ),
    Door(
        "exit.device", OUT, P.SELF,
        modules=(("core/android_bridge.py", SUBPROCESS),),
        transport="голос, уведомления, вибрация (Termux:API)",
        switch="device_speak", switch_note="ещё device_notify, device_vibrate",
    ),
    # ------------------------------------------------------------ локальные процессы
    Door(
        "local.openssl", LOCAL, P.SELF,
        modules=(("core/crypto_protocol.py", SUBPROCESS), ("core/node_identity.py", SUBPROCESS),
                 ("tsk.py", SUBPROCESS)),
        transport="openssl с фиксированными аргументами",
        switch=None, switch_note="внутреннее: подписи Ed25519",
        notes="аргументы не берутся из входа; данные — через временные файлы 0700",
    ),
    # ------------------------------------------------------------ спящие
    Door(
        "dormant.body_servers", IN, P.UNKNOWN,
        modules=(("core/body.py", SOCKET),),
        transport="UDP и TCP на всех интерфейсах, без SCP-1 и без лимитов",
        switch=None, switch_note="не используется; запуск запрещён картой",
        status=DORMANT,
        dormant_entry=("start_udp_listener", "start_tcp_server"),
        notes="если понадобятся — только с паспортом, лимитами и SCP-1",
    ),
    Door(
        "dormant.body_send", OUT, P.SELF,
        modules=(("core/body.py", SOCKET),),
        transport="UDP и TCP на любой адрес, без SCP-1 и без ловушек",
        switch=None, switch_note="не используется; вызов запрещён картой",
        status=DORMANT,
        dormant_entry=("send_udp", "send_tcp"),
        notes="наружу данные уходят только через exit.p2p_send",
    ),
    Door(
        "dormant.node_discovery", IN, P.UNKNOWN,
        modules=(("core/node_discovery.py", SOCKET),),
        transport="UDP, порт 7781",
        switch=None, switch_note="мёртвый код; заменён P2P-маяками",
        status=DORMANT,
        dormant_entry=("NodeDiscovery", "get_node_discovery"),
    ),
)


# ---------------------------------------------------------------- сканер

_CALLS = {
    ("socket", "socket"): SOCKET, ("socket", "create_connection"): SOCKET,
    ("socket", "create_server"): SOCKET, ("socket", "socketpair"): SOCKET,
    ("request", "urlopen"): HTTP_CLIENT, ("urllib", "urlopen"): HTTP_CLIENT,
    ("subprocess", "run"): SUBPROCESS, ("subprocess", "Popen"): SUBPROCESS,
    ("subprocess", "call"): SUBPROCESS, ("subprocess", "check_output"): SUBPROCESS,
    ("subprocess", "check_call"): SUBPROCESS, ("os", "system"): SUBPROCESS,
    ("os", "popen"): SUBPROCESS, ("os", "execv"): SUBPROCESS, ("os", "execvp"): SUBPROCESS,
}
_NAMES = {
    "HTTPServer": HTTP_SERVER, "ThreadingHTTPServer": HTTP_SERVER,
    "TCPServer": HTTP_SERVER, "UDPServer": HTTP_SERVER, "urlopen": HTTP_CLIENT,
    "HTTPConnection": HTTP_CLIENT, "HTTPSConnection": HTTP_CLIENT,
}

SCAN_GLOBS = ("core/**/*.py", "ui/*.py", "gateway/*.py", "symbiont_core.py", "tsk.py")


def _calls_in(tree: ast.AST) -> Set[str]:
    found: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):          # class _Server(ThreadingHTTPServer) — тоже сервер
            found.update(_NAMES[base.id] for base in node.bases if isinstance(base, ast.Name) and base.id in _NAMES)
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if isinstance(fn, ast.Attribute):
            base = fn.value
            base_name = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", None)
            kind = _CALLS.get((base_name, fn.attr))
            if kind is None and fn.attr in _NAMES:
                kind = _NAMES[fn.attr]
            if kind:
                found.add(kind)
        elif isinstance(fn, ast.Name) and fn.id in _NAMES:
            found.add(_NAMES[fn.id])
    return found


def scan(root: Path, globs: Iterable[str] = SCAN_GLOBS) -> Dict[str, Set[str]]:
    """{модуль: {виды внешних вызовов}} по всему коду ядра."""
    root = Path(root)
    result: Dict[str, Set[str]] = {}
    for pattern in globs:
        for path in sorted(root.glob(pattern)):
            if "__pycache__" in path.parts:
                continue
            kinds = _calls_in(ast.parse(path.read_text(encoding="utf-8")))
            if kinds:
                result[path.relative_to(root).as_posix()] = kinds
    return result


def declared() -> Set[Tuple[str, str]]:
    return {pair for door in DOORS for pair in door.modules}


def undeclared(root: Path) -> List[Tuple[str, str]]:
    """Внешние вызовы, у которых нет двери с паспортом."""
    known = declared()
    return sorted(
        (module, kind)
        for module, kinds in scan(root).items()
        for kind in kinds
        if (module, kind) not in known
    )


def dormant_callers(root: Path, globs: Iterable[str] = SCAN_GLOBS) -> List[Tuple[str, str]]:
    """Кто вызывает спящие двери (их не должен вызывать никто)."""
    root = Path(root)
    entries = {name: door for door in DOORS if door.status == DORMANT for name in door.dormant_entry}
    homes = {door.door_id: {m for m, _ in door.modules} for door in DOORS if door.status == DORMANT}
    hits: List[Tuple[str, str]] = []
    for pattern in globs:
        for path in sorted(root.glob(pattern)):
            rel = path.relative_to(root).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                name = None
                if isinstance(node, ast.Call):
                    fn = node.func
                    name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    for alias in node.names:
                        if alias.name in entries:
                            name = alias.name
                if name in entries and rel not in homes[entries[name].door_id]:
                    hits.append((rel, name))
    return sorted(set(hits))


# Сам провайдер нужен только для настроек и состояния. Кто пишет модели, берёт её через guarded_llm(): там на каждый
# вызов спрашивают разрешение и ищут ловушки. Новое место добавляется сюда осознанно, а не по забывчивости.
MODEL_HOME = "core/symbiont/llm.py"
READS_MODEL_SETTINGS = {
    ("core/sss/sar_shadow.py", "availability"),     # где стоит модель: здесь или в сети
    ("ui/shell.py", "_converse"),                   # её имя, чтобы показать, кто ответил
    ("ui/tui.py", "refresh_health"),                # имя и адрес на экране состояния
}


def raw_model_users(root: Path, globs: Iterable[str] = SCAN_GLOBS) -> List[Tuple[str, str]]:
    """[(модуль, функция)], где модель берут мимо охраны. Сравнить с None можно где угодно."""
    root = Path(root)
    hits: Set[Tuple[str, str]] = set()
    for pattern in globs:
        for path in sorted(root.glob(pattern)):
            rel = path.relative_to(root).as_posix()
            if rel == MODEL_HOME or "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            compared = {id(node.left) for node in ast.walk(tree) if isinstance(node, ast.Compare)
                        and all(isinstance(other, ast.Constant) and other.value is None for other in node.comparators)}

            def visit(node, function):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    function = node.name
                taken = (isinstance(node, ast.Attribute) and node.attr == "llm_provider" and isinstance(node.ctx, ast.Load)
                         or isinstance(node, ast.Call) and getattr(node.func, "id", "") == "getattr"
                         and len(node.args) > 1 and getattr(node.args[1], "value", None) == "llm_provider")
                if taken and id(node) not in compared:
                    hits.add((rel, function))
                for child in ast.iter_child_nodes(node):
                    visit(child, function)
            visit(tree, "")
    return sorted(hits - READS_MODEL_SETTINGS)


# Написать «это владелец» может любой код: confirmed_by_owner=True, by="owner", actor в журнале. Метку двери так не
# подделать, поэтому каждая такая функция обязана спросить заставу (provenance.guard).
OWNER_WORDS = {"owner_shell", "owner_request", "owner_confirmed"}
OWNER_GLOBS = ("core/**/*.py", "symbiont_core.py", "tsk.py", "pgi/sandbox/*.py")
ONLY_COMPARES = {                                   # сверяют уже записанное решение, сами ничего не решают
    ("core/p2p_network.py", "_scp1_binding_matches"),
    ("core/peer_security.py", "_binding_matches"),
    ("tsk.py", "_validate_checkpoint_enrollment"),
}


def _speaks_for_owner(function: ast.AST) -> bool:
    asked = {arg.arg for arg in function.args.args + function.args.kwonlyargs}
    if "confirmed_by_owner" in asked:
        return True
    for node in ast.walk(function):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in OWNER_WORDS:
            return True
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id in asked \
                and any(isinstance(other, ast.Constant) and other.value == "owner" for other in node.comparators):
            return True
    return False


def unlocked_owner_actions(root: Path, globs: Iterable[str] = OWNER_GLOBS) -> List[Tuple[str, str]]:
    """[(модуль, функция)], где решают за владельца, не спросив заставу."""
    root = Path(root)
    hits: Set[Tuple[str, str]] = set()
    for pattern in globs:
        for path in sorted(root.glob(pattern)):
            if "__pycache__" in path.parts:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not _speaks_for_owner(node):
                    continue
                asks = any(isinstance(call, ast.Call) and getattr(call.func, "attr", getattr(call.func, "id", ""))
                           in ("guard", "_provenance_guard") for call in ast.walk(node))
                if not asks:
                    hits.add((path.relative_to(root).as_posix(), node.name))
    return sorted(hits - ONLY_COMPARES)


# ---------------------------------------------------------------- состояние

def door_states(permissions=None) -> List[Dict[str, object]]:
    """Открыта или закрыта каждая дверь сейчас — для владельца и SAR."""
    states = []
    for door in DOORS:
        if door.status == DORMANT:
            state = "dormant"
        elif door.switch is None:
            state = "owner_controlled"
        elif permissions is None:
            state = "unknown"
        else:
            try:
                state = "open" if permissions.check(door.switch) else "closed"
            except Exception:
                state = "unknown"
        states.append({
            "door": door.door_id, "direction": door.direction, "label": door.label,
            "switch": door.switch, "state": state,
        })
    return states


# ---------------------------------------------------------------- граница P2P

HOME, INTERNET = "home", "internet"

# Only real home/local networks. Python's is_private also covers documentation
# and benchmarking ranges (192.0.2.0/24, 198.18.0.0/15, ...), which are not a
# home, and treats the operator's NAT (100.64.0.0/10) differently by version.
HOME_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "127.0.0.0/8",      # this device
    "10.0.0.0/8",       # home and office LAN
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",   # link-local
    "::1/128",
    "fe80::/10",        # IPv6 link-local
    "fc00::/7",         # IPv6 unique local
))


def is_home_address(host) -> bool:
    """Адрес домашней сети: это устройство, локальная сеть, link-local. Не NAT оператора."""
    try:
        address = ipaddress.ip_address(str(host).split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return any(address.version == net.version and address in net for net in HOME_NETWORKS)
