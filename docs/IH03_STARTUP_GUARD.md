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

## Agreed change, not implemented yet

As written, the guard refuses to start the Core when no live quorum is available. That conflicts with
Articles 12 and 13 of the Law: a Symbiont works without a network, and witnesses do not govern it.
Before the guard is connected to startup, its decisions will change to the following.

| Situation | Memory and conversation | Dangerous actions* | Network quorum |
|---|---|---|---|
| Everything confirmed | yes | yes | yes |
| No network, or witnesses are silent | yes | after the owner's explicit yes | no |
| A witness objects, but the quorum holds | yes, with a warning | yes | yes |
| Suspected rollback, fork or tampering | yes, in careful mode | no, until the owner resolves it | no |

*Money, permissions, keys, trust in nodes, changing or deleting memory.

In careful mode new memories are kept apart and marked as waiting for confirmation.

Known behavior of the current code that this replaces: a single `REJECT` blocks startup even when the
quorum is met; cached attestations expire after 300 seconds by default, so an offline start stops
working after that; with the network on and witnesses silent the start is refused even with a fresh
cache.
