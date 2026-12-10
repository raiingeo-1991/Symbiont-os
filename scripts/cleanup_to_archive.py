"""Уборка проекта: переносит старые резервные копии и мусор в архив владельца.

Ничего не удаляет — только переносит, сохраняя пути.
Никогда не трогает: symbiont_data/, .git/, ключи (*.key), файлы с секретами.

  python scripts/cleanup_to_archive.py           — только показать список
  python scripts/cleanup_to_archive.py --apply   — перенести
"""

import argparse
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = Path.home() / "Symbiont-архив"

NEVER = {"symbiont_data", ".git", "storage"}
SECRET_HINTS = ("secret", ".key", "recovery", "seed", "wallet")

# Файлы, которые считаются мусором
NAME_PATTERNS = [
    r"\.bak",                 # .bak, .bak_45_8_..., .t10.22.bak
    r"\.before-", r"^symbiont_core\.before-",
    r"\.pre-", r"\.pre_", r"-pre-", r"prepatch",
    r"\.orig$", r"\.rej$",
    r"\.packet-id\.py$",
    r"\.log$",
    r"^PGI_.*\.zip$",
    r"^fix_immunity.*\.py$",
    r"^CHECKPOINT_", r"^symbiont_inventory\.txt$",
]
# Целые папки, которые не нужны в проекте
DIRS = ["archive", "ROOT_PATH", ".r28r35_runtime"]

KEEP = {"pytest.ini"}


def is_junk(path: Path) -> bool:
    name = path.name
    if name in KEEP:
        return False
    return any(re.search(p, name) for p in NAME_PATTERNS)


def protected(rel: Path) -> bool:
    if rel.parts and rel.parts[0] in NEVER:
        return True
    low = str(rel).lower()
    return any(h in low for h in SECRET_HINTS)


def collect():
    items = []
    for d in DIRS:
        p = ROOT / d
        if p.is_dir():
            items.append(p)
    taken = set(items)
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if protected(rel) or "__pycache__" in rel.parts:
            continue
        if any(t in p.parents for t in taken):
            continue
        if p.is_file() and is_junk(p):
            items.append(p)
    return [p for p in items if not protected(p.relative_to(ROOT))]


def size_of(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="перенести (без этого — только показать)")
    ap.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    args = ap.parse_args()

    items = collect()
    total = sum(size_of(p) for p in items)
    for p in items:
        mark = "/" if p.is_dir() else ""
        print(f"  {p.relative_to(ROOT)}{mark}")
    print(f"\nВсего: {len(items)} шт., {total / 1024 / 1024:.1f} МБ")

    if not args.apply:
        print("Это только список. Перенести: python scripts/cleanup_to_archive.py --apply")
        return 0

    archive = Path(args.archive)
    if not archive.is_dir():
        print(f"Нет папки архива: {archive}")
        return 1
    dest = archive / f"Symbiont-Continuum-уборка-{datetime.now():%Y%m%d-%H%M%S}"
    moved = 0
    for p in items:
        target = dest / p.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(target))
        moved += 1
    print(f"Перенесено: {moved} → {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
