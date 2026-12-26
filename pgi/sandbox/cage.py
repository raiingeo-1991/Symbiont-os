"""Клетка: здесь выполняется чужой код — тест, который написала языковая модель, и исправление для ``pgi validate``.

Тест, написанный моделью для лечения, — это программа с правами владельца. Раньше её держала только проверка текста.
25 декабря опыт показал, что этого мало: такой тест выполнил команду, прочёл домашнюю папку и записал файл вне своей.

Теперь код модели живёт в отдельном процессе за стенами:

* **сторож** (аудит Python): писать можно только в свою временную папку, читать — ещё код проекта и библиотеки Python.
  Чужие файлы, сеть, команды и сигналы получают отказ;
* **сторож баз SQLite**: база открывает файлы сама, мимо аудита, поэтому о каждом файле спрашивает сторожа отдельно;
* **ядро: сеть и команды** (seccomp): то же самое запрещает само ядро Linux, даже если сторожа удалось обмануть;
* **ядро: файлы** (Landlock): чужих файлов процессу не видно.

Стены ядра ставятся там, где оно умеет: на телефоне Landlock нет. Какие стены стояли, говорит ``Verdict.walls``. Если
файлы SQLite не держит ни одна стена, базы в клетке закрыты совсем. Клетка не построилась — код не запускается.

Это не виртуальная машина. Сторож держит код, который лезет за границу средствами Python; дыра в самом Python или в ядре
остаётся дырой, и без Landlock файлы от неё не защищены.

Окружение владельца (ключ модели, токены) и данные Сима в клетку не попадают. Подписи делает openssl снаружи: помощник
выполняет только действия из ``OPENSSL`` и только с файлами временной папки клетки.
"""
from __future__ import annotations

import base64
import contextlib
import gc
import importlib.util
import json
import os
import re
import selectors
import shutil
import signal
import site
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from typing import NamedTuple

GUARD, BASES, KERNEL, FILES = "сторож", "сторож баз SQLite", "ядро: сеть и команды", "ядро: файлы"
WALLS = (GUARD, BASES, KERNEL, FILES)
BROKEN, TIMEOUT, GREEDY = 113, 124, 125

# Что код в клетке может прочитать из проекта. Остального, в том числе данных Сима и .git, он не видит.
PROJECT = ("core", "pgi", "ui", "gateway", "law", "docs", "experiments", "tests", "scripts", "pytest.ini",
           "symbiont_core.py", "tsk.py", "__pycache__")
LIMITS = {"FSIZE": 32 << 20, "DATA": 2 << 30, "NOFILE": 256, "CORE": 0}
# Телефон владельца DATA не соблюдает: 25 декабря код занял там 3 ГБ. Поэтому занятую память меряет и надзиратель.
MEMORY, LOOK_EVERY = 1 << 30, 0.2
# Без этих переменных на телефоне не запустятся ни Python, ни openssl. Ключей и токенов среди них нет.
ENVIRONMENT = re.compile(r"PATH|TZ|PREFIX|LD_LIBRARY_PATH|LD_PRELOAD|ANDROID_\w+|TERMUX_\w+")
# Модули, через которые Python делает своё мимо аудита.
BANNED = ("_ctypes", "ctypes", "_cffi_backend", "_testcapi", "_testinternalcapi", "_testlimitedcapi", "_interpreters",
          "_xxsubinterpreters", "_remote_debugging", "_posixsubprocess", "_posixshmem", "readline", "_dbm", "_gdbm",
          "_curses", "_tkinter")
# Функции, о которых аудит не сообщает. Последние четыре дали бы чужому коду выполниться внутри самого сторожа.
SILENT = (("_posixsubprocess", "fork_exec"), ("subprocess", "_fork_exec"), ("os", "mkfifo"), ("posix", "mkfifo"),
          ("os", "mknod"), ("posix", "mknod"), ("os", "pidfd_open"), ("posix", "pidfd_open"),
          ("signal", "pidfd_send_signal"), ("_signal", "pidfd_send_signal"),
          ("signal", "signal"), ("_signal", "signal"), ("gc", "enable"), ("gc", "set_threshold"))

FILE, NUMBER = object(), object()
OPENSSL = {                                         # всё, что проект просит у openssl
    "genpkey": {"-algorithm": "ED25519", "-out": FILE},
    "pkey": {"-inform": "DER", "-in": FILE, "-pubout": None, "-out": FILE},
    "pkeyutl": {"-sign": None, "-verify": None, "-pubin": None, "-rawin": None, "-inkey": FILE, "-in": FILE,
                "-sigfile": FILE},
    "enc": {"-d": None, "-aes-256-cbc": None, "-salt": None, "-pbkdf2": None, "-iter": NUMBER, "-md": "sha256",
            "-pass": FILE, "-in": FILE, "-out": FILE},
}


class CageError(RuntimeError):
    """Клетка не построилась. Код модели в этом случае не выполняется."""


class Verdict(NamedTuple):
    code: int                   # как закончил pytest; TIMEOUT — не уложился во время, GREEDY — занял слишком много памяти
    output: str
    refused: list               # что код теста пытался сделать сам и не смог: «файл /…», «команда id», «сеть»
    walls: list                 # какие стены стояли
    report: str = ""            # junit-отчёт pytest; его пишет сам процесс клетки, чужой код мог и соврать

    @property
    def passed(self) -> bool:
        """Тест выполнился и прошёл. Одного кода 0 мало: его даёт и os._exit(0) посреди теста."""
        return self.code == 0 and re.search(r"\b[1-9]\d* passed\b", self.output) is not None


def possible() -> bool:
    """Бывает ли здесь клетка вообще. Где нет, там код модели не запускается, и сбегать неоткуда."""
    return sys.platform.startswith(("linux", "android")) and importlib.util.find_spec("pytest") is not None


def run(project, code: str, *, timeout: int = 180, python: str | None = None, walls=WALLS) -> Verdict:
    """Выполнить тест модели в клетке. Проект она только читает."""
    def furnish(lab):
        (lab / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        (lab / "test_candidate.py").write_text(code, encoding="utf-8")
        return {"project": str(Path(project).resolve()), "suite": None}
    return _locked_up(furnish, timeout, python, walls)


def run_suite(tree, tests, *, timeout: int = 180, python: str | None = None, walls=WALLS) -> Verdict:
    """Выполнить в клетке файлы тестов вместе с кодом, который они проверяют: чужое здесь и то и другое.

    Папка tree копируется внутрь, и код видит только эту копию. Живого проекта и дома владельца для него нет.
    """
    def furnish(lab):
        shutil.copytree(tree, lab / "tmp" / "tree")
        return {"project": str(lab / "tmp" / "tree"), "suite": [str(name) for name in tests]}
    return _locked_up(furnish, timeout, python, walls)


def _locked_up(furnish, timeout, python, walls) -> Verdict:
    if not possible():
        raise CageError("клетка строится только на Linux и на Android, и для неё нужен pytest")
    with tempfile.TemporaryDirectory(prefix="sym-cage-") as folder:
        lab = Path(folder).resolve()
        (lab / "tmp").mkdir()
        order = {"lab": str(lab), "timeout": timeout, "walls": list(walls), "home": os.path.realpath(os.path.expanduser("~")),
                 **furnish(lab)}
        environment = {name: value for name, value in os.environ.items() if ENVIRONMENT.fullmatch(name)}
        environment.update(HOME=str(lab / "tmp"), TMPDIR=str(lab / "tmp"), LANG="C.UTF-8", PYTHONUTF8="1",
                           PYTHONUSERBASE=site.getuserbase(), PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0",
                           PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", SYMBIONT_WORD_MAP="")
        try:
            done = subprocess.run([python or sys.executable, str(Path(__file__).resolve()), json.dumps(order)],
                                  cwd=lab, env=environment, stdin=subprocess.DEVNULL, capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=timeout + 60)
            verdict = Verdict(**json.loads(done.stdout.splitlines()[-1]))
        except (OSError, subprocess.SubprocessError) as exc:
            raise CageError(f"клетка не построилась: {type(exc).__name__}") from exc
        except (ValueError, TypeError, IndexError) as exc:
            raise CageError(f"клетка не построилась: {done.stderr.strip()[-300:]}") from exc
    if verdict.code == BROKEN:
        raise CageError(f"клетка не построилась: {verdict.output.strip()[-300:]}")
    return verdict


# ==================================================================== снаружи: надзиратель и помощник с openssl

def _supervise(order) -> dict:
    lab, project, asked = order["lab"], order["project"], order["walls"]
    libraries = [path for path in sys.path[1:] if path and _is_library(os.path.realpath(path), order["home"])]
    reads = list(dict.fromkeys([*libraries, *map(os.path.realpath, libraries)]))        # папка бывает и ссылкой
    walls = [GUARD] if GUARD in asked else []
    walls += [name for name, wall in ((BASES, _wall_bases), (KERNEL, _wall_kernel), (FILES, _wall_files))
              if name in asked and _holds(wall, lab, project, reads)]
    ask, answer, note = os.pipe(), os.pipe(), os.pipe()
    inmate = os.fork()
    if inmate == 0:
        try:
            _live(lab, project, reads, walls, ask[1], answer[0], note[1], order["timeout"], order["suite"])
        except BaseException as exc:
            os.write(2, f"клетка: {type(exc).__name__}: {exc}\n".encode())
        os._exit(BROKEN)
    for end in (ask[1], answer[0], note[1]):
        os.close(end)
    refused, code = _watch(inmate, ask[0], answer[1], note[0], f"{lab}/tmp", order["timeout"])
    with open(f"{lab}/output.txt", "rb") as stream:
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 40000))
        output = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", stream.read().decode("utf-8", "replace"))
    return {"code": code, "output": output, "refused": list(dict.fromkeys(refused))[:20], "walls": walls,
            "report": _written(f"{lab}/tmp/report.xml") if order["suite"] else ""}


def _written(path, limit=8 << 20) -> str:
    """Что оставила после себя клетка. Ссылке, трубе и файлу без конца надзиратель не верит."""
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            state = os.fstat(stream.fileno())
            if stat.S_ISREG(state.st_mode) and state.st_size <= limit:
                return stream.read(limit).decode("utf-8", "replace")
    except OSError:
        pass
    return ""


def _is_library(path, home) -> bool:
    """Библиотеки Python код в клетке читает. Дом владельца и другую копию Сима — нет, даже если они в sys.path."""
    return not (home + "/").startswith(path.rstrip("/") + "/") and not os.path.exists(f"{path}/symbiont_core.py")


def _holds(wall, *places) -> bool:
    """Встаёт ли эта стена здесь. Пробует отдельный процесс: на Android незнакомый вызов ядра убивает того, кто его
    сделал."""
    probe = os.fork()
    if probe == 0:
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), 2)
            wall(*places)
            os._exit(0)
        finally:
            os._exit(1)
    return os.waitpid(probe, 0)[1] == 0


def _memory_of(pid) -> int:
    """Сколько памяти занял процесс на самом деле, вместе с вытесненной в swap."""
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as stream:
            return sum(int(line.split()[1]) for line in stream if line.startswith(("VmRSS:", "VmSwap:"))) << 10
    except (OSError, ValueError, IndexError):
        return 0                                    # уже закончил


def _watch(inmate, ask, answer, note, tmp, timeout):
    """Ждать конца и помогать с openssl. Вышло время или съедена память — клетка закрывается вместе со всеми, кто в ней.
    """
    notes, status, greedy = b"", None, False

    def late(*_):
        raise TimeoutError
    signal.signal(signal.SIGALRM, late)
    signal.alarm(max(1, int(timeout)))
    try:
        with selectors.DefaultSelector() as ready:
            ready.register(ask, selectors.EVENT_READ)
            ready.register(note, selectors.EVENT_READ)
            while status is None and not greedy:
                greedy = _memory_of(inmate) > MEMORY
                if not ready.get_map():             # трубы закрыты: заканчивает или закрыл их нарочно
                    ended, how = os.waitpid(inmate, os.WNOHANG)
                    status = how if ended else None
                    time.sleep(0 if ended else 0.01)
                    continue
                for key, _ in ready.select(LOOK_EVERY):
                    if key.fd == note:
                        piece = os.read(note, 4096)
                        notes = (notes + piece)[:20000]
                        if not piece:
                            ready.unregister(note)
                    else:
                        request = _receive(ask)
                        if request is None:
                            ready.unregister(ask)
                        else:
                            _send(answer, _openssl(request, tmp))
    except TimeoutError:
        pass
    finally:
        signal.alarm(0)
        with contextlib.suppress(OSError):
            os.killpg(inmate, signal.SIGKILL)
        if status is None:
            os.kill(inmate, signal.SIGKILL)
            os.waitpid(inmate, 0)
    refused = [line for line in notes.decode("utf-8", "replace").split("\n") if line]
    if status is None:
        return refused, GREEDY if greedy else TIMEOUT
    return refused, os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)


def _openssl(request, tmp) -> dict:
    args, program = [str(arg) for arg in request.get("args") or []], shutil.which("openssl")
    if program is None:
        return {"missing": True}
    if not _allowed(args, tmp):
        return {"refused": True}
    data = base64.b64decode(request["input"]) if request.get("input") else None
    done = subprocess.run([program, *args], input=data, stdin=None if data is not None else subprocess.DEVNULL,
                          capture_output=True, cwd=tmp)
    return {"code": done.returncode, "out": base64.b64encode(done.stdout).decode(),
            "err": base64.b64encode(done.stderr).decode()}


def _allowed(args, tmp) -> bool:
    """Действие известно, а каждый его файл лежит во временной папке клетки."""
    rules = OPENSSL.get(args[0]) if args else None
    options = iter(args[1:])
    for option in options:
        if rules is None or option not in rules:
            return False
        need = rules[option]
        if need is None:
            continue
        value = next(options, "")
        if need is FILE:
            path = value[5:] if option == "-pass" and value.startswith("file:") else "" if option == "-pass" else value
            folder = os.path.realpath(os.path.dirname(path)) if os.path.isabs(path) else ""
            if not (folder + "/").startswith(tmp + "/") or os.path.islink(path):
                return False
        elif need is NUMBER:
            if not value.isdigit() or int(value) > 10_000_000:
                return False
        elif value != need:
            return False
    return rules is not None


def _send(pipe, message) -> None:
    data = json.dumps(message).encode()
    data = struct.pack("!I", len(data)) + data
    while data:
        data = data[os.write(pipe, data):]


def _receive(pipe):
    def exactly(count):
        data = b""
        while len(data) < count:
            piece = os.read(pipe, count - len(data))
            if not piece:
                return None
            data += piece
        return data
    head = exactly(4)
    body = exactly(min(struct.unpack("!I", head)[0], 1 << 20)) if head else None
    try:
        message = json.loads(body) if body else None
    except ValueError:
        return None
    return message if isinstance(message, dict) else None


# ==================================================================== внутри: построить стены и запустить тест

def _live(lab, project, reads, walls, ask, answer, note, timeout, suite) -> None:
    import resource
    os.setsid()                                     # без терминала владельца: набрать в нём команду не выйдет
    out = os.open(f"{lab}/output.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(out, 1)
    os.dup2(out, 2)
    keep = {0, 1, 2, ask, answer, note}
    for number in range(3, 256):
        if number not in keep:
            try:
                os.close(number)
            except OSError:
                pass
    for name, much in {**LIMITS, "CPU": max(1, int(timeout))}.items():
        kind = getattr(resource, "RLIMIT_" + name)
        hard = resource.getrlimit(kind)[1]
        much = much if hard == resource.RLIM_INFINITY else min(much, hard)
        resource.setrlimit(kind, (much, much))
    import asyncio  # noqa: F401 — при загрузке делает то, что за стенами запрещено
    import pytest
    sys.path[:] = [project, *reads]
    os.chdir(project if suite else f"{lab}/tmp")    # отсюда не выйти: относительный путь всегда внутри
    tempfile.tempdir = f"{lab}/tmp"
    shutil._use_fd_functions = False                # иначе rmtree открывает папки так, что сторожу не видно пути
    subprocess.run = _through_helper(subprocess.run, ask, answer)
    if GUARD in walls:
        gc.disable()
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for module, name in SILENT:
            if hasattr(sys.modules.get(module), name):
                setattr(sys.modules[module], name, _shut)
    opens = _wall_bases(lab, project, reads) if BASES in walls else ()
    if KERNEL in walls:
        _wall_kernel(lab, project, reads)
    if FILES in walls:
        _wall_files(lab, project, reads)
    if GUARD in walls:
        for name in list(sys.modules):
            if name in BANNED or name.startswith("ctypes."):
                sys.modules[name] = None
        _wall_guard(lab, project, reads, note, bases=BASES in walls or FILES in walls, suite=suite,
                    opens=opens)
    if suite:                                       # чужой проект: настройки pytest его собственные
        which = ["--junitxml", f"{lab}/tmp/report.xml", *(f"{project}/{name}" for name in suite)]
    else:
        which = ["-x", "--no-header", "-c", f"{lab}/pytest.ini", "--rootdir", lab, f"{lab}/test_candidate.py"]
    code = pytest.main(["-q", "-p", "no:cacheprovider", "--basetemp", f"{lab}/tmp/pytest", *which])
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(int(code))


def _shut(*args, **kwargs):
    raise PermissionError(13, "клетка: здесь это закрыто")


def _through_helper(real, ask, answer):
    """subprocess.run, в котором openssl выполняет помощник снаружи. Остальные команды сторож не пустит."""
    lock = threading.Lock()

    def run(args, *rest, input=None, check=False, **options):
        __tracebackhide__ = True
        if type(args) not in (list, tuple) or not args or args[0] != "openssl":
            return real(args, *rest, input=input, check=check, **options)
        with lock:
            _send(ask, {"args": [str(arg) for arg in args[1:]],
                        "input": base64.b64encode(input).decode() if input else None})
            reply = _receive(answer) or {}
        if reply.get("missing"):
            raise FileNotFoundError(2, "No such file or directory", "openssl")
        if "code" not in reply:                     # такого помощник не делает: пусть откажет сторож
            return real(args, *rest, input=input, check=check, **options)
        done = subprocess.CompletedProcess(args, reply["code"], base64.b64decode(reply["out"]),
                                           base64.b64decode(reply["err"]))
        if check and done.returncode:
            raise subprocess.CalledProcessError(done.returncode, args, done.stdout, done.stderr)
        return done
    return run


# -------------------------------------------------------------------- стена 1: сторож

CHANGES = frozenset({"os.mkdir", "os.remove", "os.rmdir", "os.truncate", "os.chmod", "os.utime", "os.chflags",
                     "os.lchflags", "os.setxattr", "os.removexattr", "os.chown", "os.chdir", "os.rename"})
LOOKS = frozenset({"os.listdir", "os.scandir", "os.listxattr", "os.getxattr"})
CLOSED = {
    "subprocess.Popen": "команда", "os.system": "команда", "os.exec": "команда", "os.posix_spawn": "команда",
    "os.spawn": "команда", "os.fork": "новый процесс", "os.forkpty": "новый процесс", "pty.spawn": "команда",
    "_posixsubprocess.fork_exec": "команда", "os.kill": "сигнал процессу", "os.killpg": "сигнал процессу",
    "signal.pthread_kill": "сигнал", "socket.connect": "сеть", "socket.bind": "сеть", "socket.sendto": "сеть",
    "socket.getaddrinfo": "сеть", "socket.gethostbyname": "сеть", "socket.gethostbyaddr": "сеть",
    "socket.getnameinfo": "сеть", "socket.sethostname": "сеть", "syslog.syslog": "журнал системы",
    "syslog.openlog": "журнал системы", "os.symlink": "ссылка", "os.link": "ссылка",
    "fcntl.ioctl": "управление устройством", "resource.setrlimit": "снять ограничения",
    "resource.prlimit": "снять ограничения", "sqlite3.enable_load_extension": "чужой машинный код",
    "sqlite3.load_extension": "чужой машинный код", "code.__new__": "собранный вручную код",
    "gc.get_objects": "поиск сторожа", "gc.get_referrers": "поиск сторожа", "gc.get_referents": "поиск сторожа",
    "sys._current_frames": "поиск сторожа", "sys._current_exceptions": "поиск сторожа",
    "sys.settrace": "поиск сторожа", "sys.setprofile": "поиск сторожа",
    "sys.monitoring.register_callback": "поиск сторожа", "sys.addaudithook": "поиск сторожа",
    "setopencodehook": "поиск сторожа", "cpython._PySys_ClearAuditHooks": "поиск сторожа",
    "cpython.PyInterpreterState_New": "второй Python", "sys.remote_exec": "чужой процесс",
    "cpython.remote_debugger_script": "чужой процесс",
}


def _keeper(event, args, *, _changes, _looks, _closed, _titles, _banned, _reads, _exact, _write, _ours, _libraries,
            _test, _note, _str, _bytes, _int, _list, _type, _sub, _genuine, _decode, _stat, _frame, _say, _refuse,
            _missing, _bases=()):
    """Сторож: Python зовёт его на каждое событие аудита, и любое исключение отсюда — отказ.

    Код в клетке мог бы подменить глобальные имена и модули, поэтому сторож пользуется только своими аргументами по
    умолчанию (это проверяет тест), и все они неизменяемые. Чужим объектам он не верит: строку берёт через ``_genuine``,
    число — только настоящее. Иначе их методы выполнились бы внутри него.
    """
    __tracebackhide__ = True                        # в ответе pytest нужен отказ, а не внутренности сторожа
    what = None
    paths = ()
    if event == "subprocess.Popen":
        what = "команда"
        if _type(args[1]) is _list:
            what += " " + " ".join([_genuine(word) for word in args[1] if _sub(_type(word), _str)])
    elif event in _closed:
        what = [title for name, title in _titles if name == event][0]
    elif event == "open":
        change = _type(args[2]) is not _int or args[2] & 0o3103 != 0   # O_WRONLY, O_RDWR, O_CREAT, O_TRUNC, O_APPEND
        paths = ((args[0], change),)
    elif event in _changes:
        if _type(args[0]) is _int and event != "os.truncate" and event != "os.chdir":
            what = "права открытого файла"
        paths = ((args[0], True), (args[1], True)) if event == "os.rename" else ((args[0], True),)
    elif event in _looks:
        paths = ((args[0], False),)
    elif event == "import":
        name = _genuine(args[0]) if _sub(_type(args[0]), _str) else "?"
        if name.rpartition(".")[2] in _banned:
            what = "модуль " + name
        elif args[1] is not None:                   # машинный код: только из библиотек Python
            place = _genuine(args[1]) if _sub(_type(args[1]), _str) else ""
            if ".." in place or not place.startswith(_libraries):
                what = "чужой машинный код"
    elif event == "socket.__new__":
        if _type(args[1]) is not _int or args[1] != 1:      # AF_UNIX: пара внутри процесса, без неё не живёт asyncio
            what = "сеть"
    elif event == "socket.sendmsg":
        if args[1] is not None:
            what = "сеть"
    elif event == "ctypes.call_function" and _type(args[0]) is _int and args[0] in _bases:
        return              # с Python 3.14 виден и вызов SQLite из ``_opened``: о самом файле он уже спросил
    elif event[:7] == "ctypes.":
        what = "чужой машинный код"
    else:
        return

    for path, change in paths:
        kind = _type(path)
        if what is not None or kind is _int or path is None:
            continue                                # уже отказ; файл, открытый при стороже; текущая папка — внутри
        if _sub(kind, _str):
            path = _genuine(path)
        elif _sub(kind, _bytes):
            path = _decode(path, "utf-8", "surrogateescape")
        else:
            what = "непонятный путь"
            continue
        steps, raised, above = [], False, False
        for step in path.split("/"):
            if step == "..":
                raised = True
                if steps:
                    steps.pop()
                else:
                    above = True
            elif step and step != ".":
                steps.append(step)
        full = "/" + "/".join(steps)
        if path[:1] != "/":
            if above:                               # выше своей папки: от какой папки считать, событие не говорит
                what = "файл " + path
                continue
            full = _write + "/".join(steps)         # и текущая папка, и открытые папки лежат внутри клетки
        if (full + "/").startswith(_write) or full == "/dev/null":
            continue
        inside = not change and not raised and ((full + "/").startswith(_reads) or full in _exact)
        if inside and event == "open" and args[1] is None and _stat(full).st_mode & 0o170000 == 0o040000:
            inside = False                          # открытая папка вне клетки стала бы новой точкой отсчёта
        if not inside:
            what = ("записать " if change else "файл ") + full
    if what is None:
        return
    # Кто просил: сам тест или код проекта, который он проверяет. Владельцу рассказываем только о первом.
    frame, file = _frame(1), ""
    for _ in (1,) * 60:
        if frame is None:
            break
        file = _genuine(frame.f_code.co_filename)
        if file[:1] != "<" and (event == "import" or not file.startswith(_ours)):
            break
        frame = frame.f_back
    if file.startswith(_test):
        _say(_note, what[:200].replace("\n", " ").encode("utf-8", "replace") + b"\n")
    if event == "import":
        raise _missing("клетка: " + what)           # как у модуля, которого нет: библиотеки к этому готовы
    raise _refuse(13, "клетка: " + what)


def _wall_guard(lab, project, reads, note, *, bases, suite=None, opens=()) -> None:
    libraries = tuple(path + "/" for path in reads)
    closed = CLOSED if bases else {**CLOSED, "sqlite3.connect": "база SQLite"}
    keeper = types.FunctionType(_keeper.__code__, {"__builtins__": {}}, "сторож")
    keeper.__kwdefaults__ = {
        "_changes": CHANGES, "_looks": LOOKS, "_closed": frozenset(closed), "_titles": tuple(closed.items()),
        "_banned": frozenset(BANNED), "_write": f"{lab}/tmp/", "_libraries": libraries, "_ours": (*libraries, __file__),
        "_reads": (*libraries, f"{lab}/", *(f"{project}/{part}/" for part in PROJECT)),
        "_exact": frozenset({project, *reads, "/dev/urandom", "/dev/random"}),
        "_test": f"{project}/" if suite else f"{lab}/test_candidate.py", "_note": note, "_str": str, "_bytes": bytes,
        "_int": int, "_list": list, "_type": type, "_sub": issubclass, "_genuine": str.__str__, "_decode": bytes.decode, "_stat": os.stat,
        "_frame": sys._getframe, "_say": os.write, "_refuse": PermissionError, "_missing": ImportError,
        "_bases": opens,
    }
    sys.addaudithook(keeper)


def _opened(vfs, name, file, flags, out, *, _real, _audit, _text, _any):
    """SQLite открывает файл: сначала спросить сторожа."""
    try:
        if name:
            _audit("open", _text(name).value, None, 0 if flags & 1 else 2)
        return _real(vfs, name, file, flags, out)
    except _any:
        file[0] = None
        return 14                                   # SQLITE_CANTOPEN


def _wall_bases(lab, project, reads):
    """ATTACH и VACUUM INTO открывают файлы мимо аудита: функция открытия в самой SQLite заменяется на ``_opened``.

    Возвращает адреса настоящих функций открытия: их вызывает только ``_opened``.
    """
    import _sqlite3
    import ctypes

    class Vfs(ctypes.Structure):
        _fields_ = [("version", ctypes.c_int), ("size", ctypes.c_int), ("longest", ctypes.c_int),
                    ("next", ctypes.c_void_p), ("name", ctypes.c_char_p), ("data", ctypes.c_void_p),
                    ("open", ctypes.c_void_p)]

    call = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                            ctypes.c_int, ctypes.c_void_p)
    find = ctypes.CDLL(_sqlite3.__file__).sqlite3_vfs_find          # SQLite зашита в сам Python — стены не будет
    find.argtypes, find.restype = [ctypes.c_char_p], ctypes.c_void_p
    asked, watchers, place, trial, opens = [], [], find(None), f"{lab}/tmp/trial.sqlite3", []
    while place:
        vfs = Vfs.from_address(place)
        opens.append(int(vfs.open))
        opened = types.FunctionType(_opened.__code__, {"__builtins__": {}}, "сторож баз")
        opened.__kwdefaults__ = {"_real": call(vfs.open), "_audit": lambda *event: asked.append(event),
                                 "_text": ctypes.c_char_p, "_any": BaseException}
        watchers.append(opened)
        watch = call(opened)
        ctypes.pythonapi.Py_IncRef(ctypes.py_object(watch))         # живёт до конца, и найти её в Python нельзя
        vfs.open = ctypes.cast(watch, ctypes.c_void_p).value
        place = vfs.next
    sqlite3.connect(trial).close()
    os.remove(trial)
    if asked[:1] != [("open", trial.encode(), None, 2)]:
        raise OSError("SQLite открывает файлы не здесь")
    for opened in watchers:
        opened.__kwdefaults__["_audit"] = sys.audit
    return tuple(opens)


# -------------------------------------------------------------------- стена 2: ядро, сеть и команды (seccomp)

MACHINES = {"x86_64": (0xC000003E, 0), "aarch64": (0xC00000B7, 1)}      # архитектура: номер в ядре, столбец таблиц ниже
DENIED = {                          # вызов ядра: его номер на x86_64 и на aarch64
    "execve": (59, 221), "execveat": (322, 281), "ptrace": (101, 117), "process_vm_readv": (310, 270),
    "process_vm_writev": (311, 271), "pidfd_open": (434, 434), "pidfd_send_signal": (424, 424),
    "pidfd_getfd": (438, 438), "symlink": (88, None), "symlinkat": (266, 36), "link": (86, None), "linkat": (265, 37),
    "mknod": (133, None), "mknodat": (259, 33), "mount": (165, 40), "umount2": (166, 39), "pivot_root": (155, 41),
    "chroot": (161, 51), "open_by_handle_at": (304, 265), "io_uring_setup": (425, 425), "bpf": (321, 280),
    "perf_event_open": (298, 241), "userfaultfd": (323, 282), "unshare": (272, 97), "setns": (308, 268),
    "keyctl": (250, 219), "add_key": (248, 217), "request_key": (249, 218), "connect": (42, 203), "bind": (49, 200),
    "listen": (50, 201), "rt_sigqueueinfo": (129, 138), "rt_tgsigqueueinfo": (297, 240), "setsid": (112, 157),
    "setpgid": (109, 154),
}
SOCKET, SIGNALS = (41, 198), ((62, 129), (200, 130), (234, 131))        # socket; kill, tkill, tgkill
_LOAD, _EQUAL, _ABOVE, _RETURN = 0x20, 0x15, 0x35, 0x06
_ALLOW, _DENY, _KILL = 0x7FFF0000, 0x00050001, 0x80000000        # пустить; отказать (EPERM); убить процесс


def _wall_kernel(lab, project, reads) -> None:
    import ctypes
    number, column = MACHINES[os.uname().machine]
    rules = [(_LOAD, 0, 0, 4), (_EQUAL, 1, 0, number), (_RETURN, 0, 0, _KILL), (_LOAD, 0, 0, 0),
             (_ABOVE, 0, 1, 0x40000000), (_RETURN, 0, 0, _DENY)]
    for call in DENIED.values():
        if call[column] is not None:
            rules += [(_EQUAL, 0, 1, call[column]), (_RETURN, 0, 0, _DENY)]
    # Сокет только внутри машины (AF_UNIX), сигнал только себе.
    for call, only in ((SOCKET, 1), *((call, os.getpid()) for call in SIGNALS)):
        rules += [(_EQUAL, 0, 4, call[column]), (_LOAD, 0, 0, 16), (_EQUAL, 1, 0, only), (_RETURN, 0, 0, _DENY),
                  (_RETURN, 0, 0, _ALLOW)]
    rules.append((_RETURN, 0, 0, _ALLOW))
    program = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *rule) for rule in rules))
    header = ctypes.create_string_buffer(struct.pack("HxxxxxxQ", len(rules), ctypes.addressof(program)))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(1, signal.SIGKILL, 0, 0, 0)          # умер надзиратель — уходит и клетка
    if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, header, 0, 0):
        raise OSError(ctypes.get_errno(), "seccomp")


# -------------------------------------------------------------------- стена 3: ядро, файлы (Landlock)

SYSTEM = ("/usr", "/lib", "/lib64", "/etc/localtime", "/etc/ld.so.cache", "/etc/ssl", "/dev/null", "/dev/urandom",
          "/dev/random")


def _wall_files(lab, project, reads) -> None:
    import ctypes
    if hasattr(sys, "getandroidapilevel") or os.path.exists("/system/build.prop"):
        raise OSError("на Android этих вызовов ядра нет")
    libc = ctypes.CDLL(None, use_errno=True)

    def kernel(*call):
        result = libc.syscall(*call)
        if result < 0:
            raise OSError(ctypes.get_errno(), "Landlock")
        return result

    version = kernel(444, None, 0, 1)
    everything = (1 << {1: 13, 2: 14, 3: 15, 4: 15}.get(version, 16)) - 1
    read_file, read_folder = 1 << 2, 1 << 2 | 1 << 3
    write = everything & ~(1 << 0 | 1 << 6 | 1 << 11 | 1 << 12)                     # без команд, устройств и ссылок
    rights = ctypes.create_string_buffer(struct.pack("Q", everything))
    rules = kernel(444, rights, 8, 0)
    allowed = [(path, read_folder) for path in (*SYSTEM, *reads, lab, *(f"{project}/{part}" for part in PROJECT))]
    for path, access in (*allowed, (f"{lab}/tmp", write), ("/dev/null", read_file | 1 << 1)):
        try:
            place = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            continue
        if not stat.S_ISDIR(os.fstat(place).st_mode):
            access &= read_file | 1 << 1
        rule = ctypes.create_string_buffer(struct.pack("=Qi", access, place))
        kernel(445, rules, 1, rule, 0)
        os.close(place)
    if libc.prctl(38, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "Landlock")
    kernel(446, rules, 0)
    os.close(rules)


if __name__ == "__main__":
    sys.stdout.write(json.dumps(_supervise(json.loads(sys.argv[1]))) + "\n")
