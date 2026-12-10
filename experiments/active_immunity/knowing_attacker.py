"""Учения «знающий взломщик» — только на КОПИИ данных Сима.

Взломщик знает устройство Сима (код открыт), но ключа SIS у него нет:

1. меняет текст воспоминаний прямо в memory.sqlite3;
2. пересчитывает их отпечатки SHA-256 в эталоне memory.integrity.json;
3. пересчитывает строки журнала и всю хеш-цепочку
   memory.integrity.json.ledger.jsonl.

Печать (.seal и .head) он не трогает: без ключа её не подделать.
Следов в журнале событий не оставляет.

Без печати Сим такую подмену не видит. С печатью — видит.

Запуск (сначала сделай копию: cp -r symbiont_data ~/sim_copy):

    python experiments/active_immunity/knowing_attacker.py ~/sim_copy
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.memory_integrity import MemoryIntegrity  # noqa: E402
from core.memory_vault import MemoryVault  # noqa: E402


class _NoTrace:
    """Журнал-пустышка: взломщик не пишет событий."""

    def append(self, *args, **kwargs):
        return None

    def verify(self):
        return True, 0

    def all_events(self):
        return []


def refuse_live(root: Path) -> str | None:
    live = (PROJECT / "symbiont_data").resolve()
    if root == live or live in root.parents or root in live.parents:
        return "это живые данные Сима — учения работают только с копией"
    if root == PROJECT or PROJECT in root.parents:
        return "копия должна лежать вне папки проекта (например, ~/sim_copy)"
    for name in ("memory.sqlite3", "memory.integrity.json"):
        if not (root / name).is_file():
            return f"в {root} нет {name} — это не копия symbiont_data с эталоном памяти"
    return None


def attack(root: Path, find: str, replace: str) -> dict:
    manifest_path = root / "memory.integrity.json"
    ledger_path = root / "memory.integrity.json.ledger.jsonl"

    # 1. Подмена текста прямо в базе.
    with sqlite3.connect(root / "memory.sqlite3") as db:
        rows = db.execute(
            "SELECT memory_id, text FROM memories WHERE text LIKE ?",
            (f"%{find}%",),
        ).fetchall()
        for memory_id, text in rows:
            db.execute(
                "UPDATE memories SET text = ? WHERE memory_id = ?",
                (text.replace(find, replace), memory_id),
            )
        db.commit()
    changed = {memory_id for memory_id, _ in rows}
    if not changed:
        return {"changed": 0, "manifest_rewritten": 0, "ledger_rewritten": 0}

    # 2. Новые отпечатки — тем же открытым кодом, что у Сима (без ключа).
    vault = MemoryVault(root / "memory.sqlite3", _NoTrace())
    try:
        current = MemoryIntegrity(vault, manifest_path).snapshot()["records"]
    finally:
        vault.close()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_rewritten = 0
    for memory_id in changed:
        if memory_id in manifest["records"]:
            manifest["records"][memory_id] = current[memory_id]
            manifest_rewritten += 1
    manifest_path.write_text(MemoryIntegrity._canonical(manifest), encoding="utf-8")

    # 3. Журнал: новые отпечатки и вся хеш-цепочка заново.
    ledger_rewritten = 0
    if ledger_path.exists():
        previous = MemoryIntegrity.GENESIS
        lines = []
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if entry.get("memory_id") in changed:
                entry["fingerprint"] = current[entry["memory_id"]]
                ledger_rewritten += 1
            entry["prev"] = previous
            body = {k: v for k, v in entry.items() if k not in ("hash", "mac")}
            entry["hash"] = MemoryIntegrity._digest(body)
            previous = entry["hash"]
            lines.append(MemoryIntegrity._canonical(entry))
        ledger_path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")

    return {
        "changed": len(changed),
        "manifest_rewritten": manifest_rewritten,
        "ledger_rewritten": ledger_rewritten,
        "sealed": (root / "memory.integrity.json.seal").exists(),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Учения «знающий взломщик» (только копия)")
    parser.add_argument("copy", help="путь к копии symbiont_data, например ~/sim_copy")
    parser.add_argument("--find", default="ниже 2 бар")
    parser.add_argument("--replace", default="ниже 5 бар")
    args = parser.parse_args(argv)

    root = Path(args.copy).expanduser().resolve()
    reason = refuse_live(root)
    if reason:
        print(f"Отказ: {reason}.")
        return 2

    result = attack(root, args.find, args.replace)
    if not result["changed"]:
        print(f"Записей с «{args.find}» не найдено — менять нечего.")
        return 1
    print(f"Знающий взломщик: «{args.find}» → «{args.replace}» в {result['changed']} записях.")
    print(f"Отпечатки пересчитаны: в эталоне {result['manifest_rewritten']}, "
          f"в журнале {result['ledger_rewritten']}; хеш-цепочка журнала собрана заново.")
    print("Печать " + ("есть — её он не тронул: ключа SIS у него нет."
                       if result["sealed"] else "отсутствует."))
    print(f"Теперь запусти Сима на копии: python symbiont_core.py --root {args.copy}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
