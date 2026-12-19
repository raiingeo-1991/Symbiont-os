#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python}"

echo "===== CD-05 COMPILE ====="
"$PYTHON" -m py_compile \
  core/agent_profile.py \
  core/symbiont_identity.py \
  core/memory_vault.py \
  core/memory_integrity.py \
  core/memory_vault_adapter.py \
  core/memory_v2_runtime.py \
  core/symbiont/memory.py \
  symbiont_core.py

echo "===== CD-05 REGRESSION TESTS ====="
"$PYTHON" -m pytest -q \
  tests/test_identity_device_modules.py \
  tests/test_node_identity_recovery.py \
  tests/test_tsk_identity_binding.py \
  tests/test_cognitive_state_validation.py \
  tests/test_agent_profile_validation.py \
  tests/test_memory_pending_visibility.py \
  tests/test_memory_sync_engine.py \
  tests/test_memory_integrity_core_v2.py \
  tests/test_memory_integrity_v2.py \
  tests/test_memory_integrity_symbiont.py \
  tests/test_memory_integrity_symbiont_tamper.py \
  tests/test_memory_import_record.py \
  tests/test_memory_v2_runtime.py \
  tests/test_memory_v2_cognition_integration.py \
  tests/test_memory_v2_core_bootstrap.py \
  tests/test_memory_v2_e2e.py \
  tests/test_memory_v2_live_sync.py \
  tests/test_memory_v2_shutdown_detach.py \
  tests/test_memory_vault_adapter.py \
  tests/test_memory_vault_adapter_real.py \
  tests/test_memory_seal.py \
  tests/test_context_continuity_e2e.py \
  tests/test_continuity_handoff.py \
  tests/test_event_journal_lifecycle.py \
  tests/test_event_journal_module.py \
  tests/test_sca1_node_identity_signing.py \
  tests/test_sca1_witness_integration.py \
  tests/test_sca1_missed_event_recovery.py \
  tests/test_p2p_hardening.py \
  tests/test_p2p_legacy_rejected.py \
  tests/test_p2p_network_context.py \
  tests/test_p2p_rate_limits.py \
  tests/test_p2p_tcp_framing.py \
  tests/test_quest_execution_idempotency.py \
  tests/test_quest_delegate_atomicity.py \
  tests/test_law.py \
  --disable-warnings

echo "===== CD-05 DIFF CHECK ====="
git diff --check
