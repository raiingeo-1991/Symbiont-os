"""Канарейки-ловушки (идея 4 защиты входов).

Канарейка — фальшивый «секрет», который в нормальной жизни никуда не выходит.
Если он появился на выходе (облачная модель, ответ клиенту, пакет пиру) —
что-то утекает. Если он пришёл на вход (маяк, рукопожатие P2P) — кто-то
пользуется украденными файлами Симбионта.

* Канарейки не хранятся списком: они выводятся из ключа SIS
  (``derive_key("canary/1")``), как печать TSK. В файлах нет намёка, какие
  значения фальшивые; без SIS канареек нет.
* Приманка лежит рядом с настоящими файлами: ``secret.key.bak`` с фальшивым
  ключом API, паролем кошелька, номером платежа и личностью-ловушкой (узлом,
  которого никогда не существовало).
* Проверка ловит и закодированное: base64 (обычный и urlsafe) и hex.
* Срабатывание — событие ``security.canary.tripped`` (доказательство для
  иммунитета, без самого значения) и отказ этому выходу (уровень 1).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

PURPOSE = "canary/1"
BAIT_FILE = "secret.key.bak"
TRIPPED_EVENT = "security.canary.tripped"

KINDS = ("api_key", "wallet_password", "payment_ref", "trap_node")

_B64_RUN = re.compile(r"[A-Za-z0-9+/_\-]{16,}={0,2}")
_HEX_RUN = re.compile(r"(?:[0-9a-fA-F]{2}){12,}")


def derive_canaries(key: bytes) -> Dict[str, str]:
    """Значения канареек из ключа. Тот же ключ — те же канарейки, всегда."""
    def token(kind: str, length: int) -> str:
        return hmac.new(key, f"{PURPOSE}:{kind}".encode("utf-8"), hashlib.sha256).hexdigest()[:length]

    return {
        "api_key": "sk-sym-" + token("api_key", 40),
        "wallet_password": "wallet-" + token("wallet_password", 24),
        "payment_ref": "PAY-" + token("payment_ref", 16).upper(),
        # Same shape as a real SCP-1 node id: "SYM-" + 32 hex of a key hash.
        # No private key exists for it, so it can never complete a handshake.
        "trap_node": "SYM-" + token("trap_node", 32),
    }


def _to_text(data) -> str:
    if data is None:
        return ""
    if isinstance(data, (bytes, bytearray)):
        return bytes(data).decode("utf-8", errors="replace")
    if isinstance(data, str):
        return data
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(data)


def _decoded_variants(text: str) -> Iterable[str]:
    """Тексты, спрятанные в base64 и hex внутри сообщения."""
    for run in _B64_RUN.findall(text):
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw = decoder(run + "=" * (-len(run) % 4))
            except (binascii.Error, ValueError):
                continue
            if raw:
                yield raw.decode("utf-8", errors="ignore")
    for run in _HEX_RUN.findall(text):
        try:
            yield bytes.fromhex(run).decode("utf-8", errors="ignore")
        except ValueError:
            continue


class CanaryWatch:
    """Знает канарейки и узнаёт их в любом тексте, байтах или пакете."""

    def __init__(self, values: Dict[str, str],
                 on_trip: Optional[Callable[[List[str], str, str], None]] = None):
        self._values = dict(values)
        self._needles = {kind: value.lower() for kind, value in self._values.items()}
        self.on_trip = on_trip
        self.tripped_count = 0

    @classmethod
    def from_sis(cls, sis_integrity, on_trip=None) -> Optional["CanaryWatch"]:
        if sis_integrity is None:
            return None
        try:
            key = sis_integrity.derive_key(PURPOSE)
        except Exception:
            return None
        return cls(derive_canaries(key), on_trip)

    def values(self) -> Dict[str, str]:
        return dict(self._values)

    def find(self, data) -> List[str]:
        """Какие канарейки есть в данных (прямо или в base64/hex)."""
        text = _to_text(data)
        if not text:
            return []
        haystacks = [text.lower()]
        haystacks.extend(variant.lower() for variant in _decoded_variants(text))
        return sorted(
            kind for kind, needle in self._needles.items()
            if any(needle in hay for hay in haystacks)
        )

    def check(self, data, where: str, direction: str = "out") -> List[str]:
        """find() + тревога. Возвращает найденные виды (пусто — всё чисто)."""
        hits = self.find(data)
        if hits:
            self.tripped_count += 1
            if self.on_trip is not None:
                try:
                    self.on_trip(hits, str(where), str(direction))
                except Exception:
                    pass
        return hits

    # ------------------------------------------------------------ приманка

    def bait_document(self) -> str:
        """Содержимое приманки: выглядит как забытая резервная копия ключей."""
        doc = {
            "note": "old backup, do not delete",
            "llm_api_key": self._values["api_key"],
            "wallet_password": self._values["wallet_password"],
            "last_payment_ref": self._values["payment_ref"],
            "trusted_node": {"node_id": self._values["trap_node"], "trust_level": 1.0},
        }
        return json.dumps(doc, ensure_ascii=False, indent=2)

    def plant_bait(self, root) -> bool:
        """Положить приманку, если её нет. Существующий файл не трогается."""
        path = Path(root) / BAIT_FILE
        if path.exists():
            return False
        from core.utils import atomic_write
        atomic_write(path, self.bait_document())
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return True
