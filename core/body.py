# core/body.py
# Тело Symbiont — продолжение ядра.
# Ядро думает. Тело делает. Ядро просит — тело отвечает.

import os
import socket
import threading
import json

from core import provenance


class Body:
    """Контракт тела. Что ядро может попросить."""

    name = "abstract"

    # --- Сенсоры и голос ---
    def is_available(self): return False
    def speak(self, text): return False
    def listen(self, timeout=15): return ""
    def battery(self): return 100.0
    def notify(self, title, content): return False
    def sensor(self, name="accelerometer"): return {}
    def location(self): return {}
    def vibrate(self, ms=200): return False
    def info(self): return {"name": self.name, "available": self.is_available()}

    # --- Сеть ---
    def send_udp(self, ip, port, data): return False
    def send_tcp(self, ip, port, data, timeout=8.0): return None
    def start_udp_listener(self, port, callback): return False
    def start_tcp_server(self, port, callback): return False
    def stop_network(self): return False
    def close(self):
        """Release resources owned by this Body implementation."""
        return True


class NullBody(Body):
    """Заглушка. Для Pydroid, ПК, сервера."""

    name = "null"

    def is_available(self): return True

    def speak(self, text):
        print(f"[voice] {text}")
        return True

    def battery(self): return 100.0


class AndroidBody(Body):
    """Тело для Termux. Голос, сенсоры, сеть — реальные."""

    name = "android"

    def __init__(self):
        self._bridge = None
        self._udp_sock = None
        self._udp_thread = None
        self._tcp_sock = None
        self._tcp_thread = None
        self._running = False
        self._load_bridge()

    def _load_bridge(self):
        try:
            from core.android_bridge import (
                is_available, speak, listen, battery,
                notify, sensor, location, vibrate,
            )
            self._bridge = {
                "is_available": is_available,
                "speak": speak,
                "listen": listen,
                "battery": battery,
                "notify": notify,
                "sensor": sensor,
                "location": location,
                "vibrate": vibrate,
            }
        except Exception:
            self._bridge = None

    # ---------- Сенсоры и голос ----------

    def is_available(self):
        if not self._bridge: return False
        try: return bool(self._bridge["is_available"]())
        except Exception: return False

    def speak(self, text):
        if not self._bridge: return False
        try: return bool(self._bridge["speak"](text))
        except Exception: return False

    def listen(self, timeout=15):
        if not self._bridge: return ""
        try: return self._bridge["listen"](timeout=timeout) or ""
        except Exception: return ""

    def battery(self):
        if not self._bridge: return 100.0
        try: return float(self._bridge["battery"]())
        except Exception: return 100.0

    def notify(self, title, content):
        if not self._bridge: return False
        try: return bool(self._bridge["notify"](title, content))
        except Exception: return False

    def sensor(self, name="accelerometer"):
        if not self._bridge: return {}
        try: return self._bridge["sensor"](name=name) or {}
        except Exception: return {}

    def location(self):
        if not self._bridge: return {}
        try: return self._bridge["location"]() or {}
        except Exception: return {}

    def vibrate(self, ms=200):
        if not self._bridge: return False
        try: return bool(self._bridge["vibrate"](duration_ms=ms))
        except Exception: return False

    # ---------- Сеть ----------

    def send_udp(self, ip, port, data):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            if not isinstance(data, bytes):
                data = str(data).encode("utf-8")
            s.sendto(data, (ip, int(port)))
            s.close()
            return True
        except Exception:
            return False

    def send_tcp(self, ip, port, data, timeout=8.0):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            s.connect((ip, int(port)))
            if not isinstance(data, bytes):
                data = str(data).encode("utf-8")
            s.sendall(data)
            resp = s.recv(65536)
            s.close()
            return resp
        except Exception:
            return None

    def start_udp_listener(self, port, callback):
        if self._udp_sock:
            return True
        try:
            self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._udp_sock.bind(("", int(port)))
            self._udp_sock.settimeout(1.0)
        except Exception:
            self._udp_sock = None
            return False

        self._running = True

        sock = self._udp_sock

        def loop():
            while self._running and sock is not None:
                try:
                    data, addr = sock.recvfrom(8192)
                    try:
                        callback(data, addr)
                    except Exception:
                        pass
                except socket.timeout:
                    continue
                except Exception:
                    break

        self._udp_thread = threading.Thread(target=loop, daemon=True)
        self._udp_thread.start()
        return True

    def start_tcp_server(self, port, callback):
        if self._tcp_sock:
            return True
        try:
            self._tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._tcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._tcp_sock.bind(("", int(port)))
            self._tcp_sock.listen(8)
            self._tcp_sock.settimeout(1.0)
        except Exception:
            self._tcp_sock = None
            return False

        self._running = True

        sock = self._tcp_sock

        def loop():
            while self._running and sock is not None:
                try:
                    conn, addr = sock.accept()
                    threading.Thread(
                        target=self._handle_tcp,
                        args=(conn, addr, callback),
                        daemon=True,
                    ).start()
                except socket.timeout:
                    continue
                except Exception:
                    break

        self._tcp_thread = threading.Thread(target=loop, daemon=True)
        self._tcp_thread.start()
        return True

    def _handle_tcp(self, conn, addr, callback):
        try:
            conn.settimeout(8.0)
            data = conn.recv(65536)
            if not data:
                return
            try:
                resp = callback(data, addr)
                if resp is not None:
                    if not isinstance(resp, bytes):
                        resp = str(resp).encode("utf-8")
                    conn.sendall(resp)
            except Exception:
                pass
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def stop_network(self):
        """Stop Body network listeners and wait briefly for their threads."""
        self._running = False
        sockets = (self._udp_sock, self._tcp_sock)
        threads = (self._udp_thread, self._tcp_thread)
        for sock in sockets:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
        self._udp_sock = None
        self._tcp_sock = None
        current = threading.current_thread()
        for thread in threads:
            if thread is not None and thread is not current:
                thread.join(timeout=1.5)
        self._udp_thread = None
        self._tcp_thread = None
        return not any(
            thread is not None and thread.is_alive()
            for thread in threads
            if thread is not current
        )

    def close(self):
        """Idempotently release all resources owned by the Android Body."""
        return self.stop_network()


def get_body(force=None):
    """Выбор тела по среде.
    force='null'    → NullBody
    force='android' → AndroidBody
    force=None      → авто."""
    if force == "null":
        return NullBody()
    if force == "android":
        return AndroidBody()
    if "com.termux" in os.environ.get("PREFIX", ""):
        b = AndroidBody()
        if b.is_available():
            return b
    return NullBody()


class PermittedBody:
    """Тело, которое само спрашивает разрешение владельца. Проверка в команде защищает только эту команду,
    а проверка здесь — любой путь к голосу, микрофону, датчикам и месту."""

    NEEDS = {"speak": "device_speak", "listen": "microphone", "notify": "device_notify", "sensor": "sensor_read",
             "location": "location_read", "vibrate": "device_vibrate"}

    def __init__(self, get_body, check):
        self._get_body = get_body       # тело могут заменить на ходу, поэтому берём его при каждом обращении
        self._check = check

    @property
    def connected(self):
        return self._get_body() is not None

    def __getattr__(self, name):
        if name not in self.NEEDS:
            raise AttributeError(name)

        def act(*args, **kwargs):
            if not self._check(self.NEEDS[name]):
                raise PermissionError(f"Нет разрешения: {self.NEEDS[name]}")
            return getattr(self._get_body(), name)(*args, **kwargs)
        return act


# ============================================================
# XLINK — Core/Body Adapter
# ============================================================

class XLink:
    """
    Lightweight adapter between Body and an external node layer.
    Keeps the Core itself untouched.

    Не подключено (26.12.2026): ядро XLink не создаёт, с ним работает только опыт experiments/x_class.
    """

    def __init__(self, core=None):
        self.core = core
        self.connected = False
        self.node_id = None
        self.node_type = "node"

    def connect(self, node_id):
        node_id = str(node_id).strip()

        if not node_id:
            return False

        self.node_id = node_id
        self.connected = True
        return True

    def disconnect(self):
        self.connected = False
        self.node_id = None
        return True

    def attach_core(self, core):
        self.core = core
        return True

    def status(self):
        return {
            "module": "xlink",
            "connected": self.connected,
            "node_id": self.node_id,
            "node_type": self.node_type,
            "core_attached": self.core is not None,
        }

    def send_event(self, event, data=None):
        if not self.connected:
            return False

        data = data or {}

        # Слова узла — не слова владельца (Закон, статья 7): у них своя метка и свой источник,
        # и в памяти они ждут его «да».
        memory = getattr(self.core, "memory", None)
        if memory is not None:
            with provenance.acting_as(provenance.PEER):
                memory.remember(f"Node event: {event} | {data}", kind="external", source="xlink")
        elif hasattr(self.core, "remember"):        # ядро без своей памяти: пусть само решает, что делать с внешним
            self.core.remember(f"Node event: {event} | {data}", kind="external")

        return True


def get_xlink(core=None):
    return XLink(core)


# ============================================================
# SMSA — Security Adapter
# ============================================================

try:
    from .security import get_security, SecurityError
except ImportError:
    from security import get_security, SecurityError


class SecureBody:
    """
    Security-aware adapter for Body capabilities.
    Does not modify Core.
    """

    def __init__(self, body=None, security=None):
        self.body = body or get_body()
        self.security = security or get_security()

    def _authorize(self, capability):
        self.security.authorize(capability)
        return True

    def speak(self, text):
        self._authorize("file.write")
        return self.body.speak(text)

    def listen(self):
        self._authorize("microphone.listen")
        return self.body.listen()

    def battery(self):
        self._authorize("sensor.read")
        return self.body.battery()

    def sensor(self):
        self._authorize("sensor.read")
        return self.body.sensor()

    def location(self):
        self._authorize("location.read")
        return self.body.location()

    def notify(self, title, content):
        self._authorize("file.write")
        return self.body.notify(title, content)

    def vibrate(self, duration=300):
        self._authorize("file.write")
        return self.body.vibrate(duration)

    def send_udp(self, host, port, data):
        self._authorize("network.send")
        return self.body.send_udp(host, port, data)

    def send_tcp(self, host, port, data):
        self._authorize("network.send")
        return self.body.send_tcp(host, port, data)


def get_secure_body(body=None, security=None):
    return SecureBody(body, security)
