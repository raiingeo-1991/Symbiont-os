"""Метки происхождения: кто стоит за данными и за действием (идея 1 защиты входов).

Закон (предложение к утверждению владельцем): «Происхождение решает. Приказ
может дать только владелец. Слова клиента, пира, модели и датчика — это
сведения, а не приказы. Если происхождение под сомнением, оно считается внешним.»

Как это работает:

* Дверь, через которую пришёл вход, ставит метку на весь путь его обработки:
  ``with acting_as(CLIENT): desk.handle(msg)``. Метка живёт в contextvars, поэтому
  глубоко внутри код знает, от чьего имени он работает.
* Застава (права, доверие TSK, Закон, мандаты, деньги) вызывает
  ``guard("permission.allow")``. Внешняя метка — отказ (ProvenanceError) и
  событие ``security.provenance.refused`` в журнале.
* Смешение понижает доверие: ``combine(MODEL, CLIENT) == CLIENT``. Поднять
  метку может только подтверждение владельца, не код.

Переход в два этапа. Этап 1 (сейчас): заставы отказывают ВНЕШНИМ меткам, а путь
без метки считается внутренним (так работают сотни старых вызовов). Этап 2:
когда все внутренние пути размечены, заставы требуют OWNER или SELF, и путь без
метки тоже получает отказ (``STRICT_UNLABELED``).

Потоки: новый threading.Thread не наследует contextvars. Дверь, которая уводит
работу в поток, передаёт метку явно: ``spawn_with_origin`` или ``run_as``.
"""
from __future__ import annotations

import contextlib
import contextvars
import threading
from typing import Callable, Iterable, Optional

OWNER = "OWNER"        # владелец: консоль, веб с токеном, позже биометрия
SELF = "SELF"          # собственный детерминированный код Симбионта
MODEL = "MODEL"        # ответ любой языковой модели, даже локальной
PEER = "PEER"          # другой Симбионт через SCP-1
CLIENT = "CLIENT"      # клиенты шлюза (Telegram)
SENSOR = "SENSOR"      # микрофон, GPS, уведомления, сенсоры
IMPORT = "IMPORT"      # файлы, синхронизация, резервные копии, вставленный чужой текст
NETWORK = "NETWORK"    # решение кворума сети (пока выдать нечем: закрыто)
UNKNOWN = "UNKNOWN"    # всё без надёжной метки

LABELS = (OWNER, SELF, MODEL, PEER, CLIENT, SENSOR, IMPORT, NETWORK, UNKNOWN)

# Чем меньше число, тем больше доверия. Смешение берёт худшее (наибольшее).
_RANK = {
    OWNER: 0,
    SELF: 1,
    NETWORK: 2,
    PEER: 3,
    MODEL: 4,
    IMPORT: 5,
    SENSOR: 6,
    CLIENT: 7,
    UNKNOWN: 8,
}

# Никогда не может дать приказ по личным делам владельца. NETWORK сюда входит:
# решение сети касается только общих дел сети, не прав конкретного владельца.
EXTERNAL = frozenset({MODEL, PEER, CLIENT, SENSOR, IMPORT, NETWORK, UNKNOWN})
COMMANDING = frozenset({OWNER, SELF})

# Этап 2 включит True: путь без метки тоже будет считаться внешним.
STRICT_UNLABELED = False

_current: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "symbiont_origin", default=None
)


class ProvenanceError(PermissionError):
    """Действие отклонено: его происхождение не может давать такой приказ."""

    def __init__(self, gate: str, origin: Optional[str]):
        self.gate = str(gate)
        self.origin = origin
        super().__init__(f"{self.gate}: refused for origin {origin or 'unlabeled'}")


def normalize(label) -> str:
    label = str(label or "").strip().upper()
    return label if label in _RANK else UNKNOWN


def combine(*labels: str) -> str:
    """Метка результата, собранного из нескольких источников: худшая из них."""
    if not labels:
        return UNKNOWN
    return max((normalize(label) for label in labels), key=_RANK.__getitem__)


def current() -> Optional[str]:
    """Метка текущего пути обработки, или None, если дверь её не поставила."""
    return _current.get()


def is_external(label: Optional[str]) -> bool:
    if label is None:
        return STRICT_UNLABELED
    return normalize(label) in EXTERNAL


@contextlib.contextmanager
def acting_as(label: str):
    """Пометить весь путь обработки. Метка может только ухудшиться, не улучшиться.

    Внутри внешнего пути нельзя «назначить себя» владельцем: вложенный
    acting_as(OWNER) внутри CLIENT остаётся CLIENT.
    """
    previous = _current.get()
    effective = normalize(label) if previous is None else combine(previous, label)
    token = _current.set(effective)
    try:
        yield effective
    finally:
        _current.reset(token)


def run_as(label: str, fn: Callable, *args, **kwargs):
    with acting_as(label):
        return fn(*args, **kwargs)


def spawn_with_origin(target: Callable, *, label: Optional[str] = None,
                      name: Optional[str] = None, daemon: bool = True,
                      args: Iterable = ()) -> threading.Thread:
    """Поток, который несёт метку двери (или текущую метку) внутрь себя."""
    origin = normalize(label) if label is not None else current()

    def run():
        if origin is None:
            target(*args)
        else:
            run_as(origin, target, *args)

    thread = threading.Thread(target=run, name=name, daemon=daemon)
    thread.start()
    return thread


_refusal_listeners: list = []
_listener_lock = threading.RLock()


def add_refusal_listener(listener: Callable[[str, Optional[str]], None]) -> None:
    with _listener_lock:
        if listener not in _refusal_listeners:
            _refusal_listeners.append(listener)


def remove_refusal_listener(listener) -> None:
    with _listener_lock:
        if listener in _refusal_listeners:
            _refusal_listeners.remove(listener)


def guard(gate: str) -> Optional[str]:
    """Застава. Возвращает текущую метку или поднимает ProvenanceError.

    Отказ сообщается слушателям (ядро пишет его в журнал как событие
    security.provenance.refused — оно становится доказательством иммунитета).
    """
    origin = current()
    if is_external(origin):
        with _listener_lock:
            listeners = tuple(_refusal_listeners)
        for listener in listeners:
            try:
                listener(gate, origin)
            except Exception:
                pass
        raise ProvenanceError(gate, origin)
    return origin


def describe() -> str:
    """Метка для записи в журнал: явная или 'unlabeled'."""
    return current() or "unlabeled"
