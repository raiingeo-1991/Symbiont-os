# IH-03 Startup Checkpoint Guard

`evaluate_startup_checkpoint` is a fail-closed decision adapter for Core
startup. The caller supplies the freshly verified local component snapshot,
owner root verifier, current network policy, trusted witness key registry, and
live or cached attestations. This module performs no network I/O and does not
modify, restore, or quarantine Core state itself.

## Decisions

- `MATCH`: live independent quorum confirms the local checkpoint.
- `WITNESS_UNAVAILABLE`: no usable independent anchor is available.
- `CHECKPOINT_MISMATCH`: local component heads differ from the signed checkpoint.
- `RECOVERY_REQUIRED`: owner signature or local checkpoint validation failed.
- `ANCHOR_INVALID`: live anchor evidence failed validation.
- `LIMITED_OFFLINE`: cached witness evidence authenticates the checkpoint,
  but offline mode cannot prove that a newer checkpoint does not exist.

Only `MATCH` enables critical mutations and network quorum operations.
`LIMITED_OFFLINE` allows a restricted Core start but disables critical
mutations and network quorum operations. It is not a freshness confirmation.

## Authority boundary

Witnesses attest to checkpoint history only. They cannot restore, rewrite,
or authorize changes to a personal Core. Any personal recovery remains an
owner-confirmed operation. This adapter returns a decision; Core bootstrap
must enforce it. The current patch does not wire the adapter into a bootstrap
entry point because that entry-point source was not included in the supplied
source archive.
