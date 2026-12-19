#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python}"

run_test() {
  echo "===== $1 ====="
  shift
  "$PYTHON" -m pytest -q "$@"
}

echo "===== CD-06 COMPILE ====="
"$PYTHON" -m py_compile \
  core/symbiont/llm.py \
  symbiont_core.py \
  tests/test_llm_settings.py \
  tests/test_offline_core_mode.py

run_test "LLM PERMISSION AND OFFLINE CORE" \
  tests/test_llm_settings.py \
  tests/test_llm_provider.py \
  tests/test_offline_core_mode.py \
  tests/test_core_persistence.py \
  tests/test_local_reasoning_core.py \
  tests/test_local_reasoning_v5.py \
  tests/test_sce_dialogue.py \
  tests/test_security_capability_defaults.py

run_test "COGNITION AND MEMORY CONTINUITY" tests/test_core_converse.py
run_test "LOCAL REASONING REGRESSION" tests/test_reasoning_v2.py
run_test "MEMORY V2 COGNITION INTEGRATION" tests/test_memory_v2_cognition_integration.py
run_test "NETWORK COMMAND BOUNDARIES" tests/test_network_command.py
run_test "P2P LIFECYCLE REGRESSION" tests/test_p2p_lifecycle.py
run_test "SECURITY BOOTSTRAP" tests/test_security_bootstrap.py
run_test "REMOTE HTTP POLICY" tests/test_fault_tolerance.py -k llm_enable_refuses_plain_http_to_remote_host
run_test "AUTONOMY CAPABILITIES" tests/test_autonomy_capabilities.py

echo "===== CD-06 DIFF CHECK ====="
git diff --check
