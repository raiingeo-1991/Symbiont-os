# IH-03-03: Independent Checkpoint Anchor

## Purpose

IH-03-03 verifies freshness of a locally valid `ContinuityCheckpoint` against
independent witness attestations. Local signatures and hash chains establish
integrity, not freshness after a complete rollback of the local data directory.

## Attestation contract

Each witness signs the existing IH-02 `Attestation` envelope with:

- `event_type = CONTINUITY_CHECKPOINT`
- `scope = continuity.checkpoint`
- `event_id = checkpoint_id`
- `evidence_digest = ContinuityCheckpoint.digest()`
- `sequence = checkpoint.epoch`
- `previous_hash = checkpoint.previous_checkpoint_hash`, or the genesis hash
- `subject_symbiont_id = checkpoint.symbiont_id`
- `network_id` from the active network policy
- `verdict = ACCEPT`

The existing IH-02 verifier checks the Ed25519 signature, exact key version,
active authority, network, subject, event, digest, scope and validity interval.
The anchor verifier additionally checks epoch and predecessor binding.

## Quorum policy

`AnchorPolicy` must be constructed from an authenticated network policy. It
contains a network ID, policy epoch and hash, quorum threshold, and the set of
eligible witness identities. The checkpoint's policy epoch/hash must match.
Every submitted attestation must be valid and policy-eligible. Witness IDs are
counted once only. Duplicate, rejected, malformed, ineligible, or invalid
attestations fail closed. Fewer than the configured quorum returns
`WITNESS_UNAVAILABLE` through `WitnessUnavailableError`.

No fixed 3-of-5 threshold is embedded in this module. The network policy owns
that decision. Independence of witness operators is not proven cryptographically
by this module and must be established by the network's governance/registry.

## Freshness classification

After quorum verification, the returned `TrustedCheckpointAnchor` is an
in-memory authenticated result. It must not be reconstructed from an untrusted
local JSON file. `classify_local_checkpoint` returns:

- `MATCH`: same epoch and digest as the independent anchor.
- `ROLLBACK_DETECTED`: local epoch is older (raises `CheckpointRollbackError`).
- `FORK_DETECTED`: same epoch, different digest (raises `CheckpointForkError`).
- `CHECKPOINT_MISMATCH`: local epoch is newer but not yet independently anchored.

If no independent quorum is available, callers must preserve the state as
`WITNESS_UNAVAILABLE`; they must not treat a local checkpoint as fresh.

## Authority boundary and limitations

Witnesses attest to a checkpoint digest only. They do not receive authority to
modify a personal Core, Identity, memory, permissions, mandates, or owner
choices. Recovery of personal state remains subject to owner confirmation.

This patch provides the verification contract and a transport-neutral input
interface. It does not implement network transport, persistent remote storage,
operator-independence proofs, or a startup hook. Those require separate
integration and deployment work. A quorum result is only as independent as the
network policy and actual witness operations supplying the attestations.
