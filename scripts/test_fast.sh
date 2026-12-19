#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python}"

echo "===== FAST COMPILE ====="
"$PYTHON" -m py_compile \
  core/symbiont_identity.py \
  core/sce/knowledge.py \
  core/sce/lab.py \
  core/sce/observer.py

echo "===== FAST REGRESSION TESTS ====="
"$PYTHON" -m pytest -q \
  tests/test_identity_device_modules.py \
  tests/test_sce_full.py \
  tests/test_sce_knowledge.py \
  tests/test_sce_observer.py \
  tests/test_sce_store.py
