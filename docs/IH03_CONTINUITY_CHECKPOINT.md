# IH-03-01: Continuity Checkpoint Contract

## Purpose

A continuity checkpoint binds the verified heads of four local components into
one signed statement made by the Symbiont's stable TSK root identity:

- `event_journal`
- `continuity_ledger`
- `memory_integrity`
- `witness_registry`

It also binds the network policy epoch and policy digest. The checkpoint is a
cross-component consistency record, not a claim that the state is current.

## Identity and signature

The checkpoint `symbiont_id` and `signer_id` must equal the stable TSK root
identity. The signature covers every field except the signature itself,
including component sequence/head pairs, policy epoch/hash, checkpoint epoch,
and predecessor digest.

## Checkpoint chain

The first checkpoint has epoch 1 and no predecessor. Each later checkpoint
must advance the epoch by exactly one, point to the digest of its predecessor,
and not move its creation timestamp backwards. The successor verifier checks
both signatures and the link.

## Component capture contract

A caller must first run the component's native integrity verification and only
then supply its `ComponentHead(sequence, head_hash)`. This module validates
the data shape and binds the supplied heads; it cannot prove that a caller
actually ran the native verifier. The integration layer must enforce that
ordering and fail closed if any component is unavailable or invalid.

## Independent freshness anchor

A valid TSK signature proves who signed a checkpoint and that its contents
were not changed. It does not prove that the checkpoint is the newest one.
A complete rollback of all local files can restore an older, still-valid
checkpoint.

`compare_with_trusted_anchor` therefore accepts only an anchor that has
already been authenticated by an independently operated witness/quorum. A
plain JSON file stored beside the Core is not an independent anchor. The
function distinguishes:

- `MATCH`: local checkpoint equals the authenticated anchor.
- `LOCAL_AHEAD_UNANCHORED`: local checkpoint is newer but not yet externally confirmed.
- `CheckpointRollbackError`: local checkpoint is older than the anchor.
- `CheckpointForkError`: same epoch, different checkpoint digest.

This module does not define quorum size, witness independence, transport, or
remote anchor persistence. Those belong to the network witness protocol and
must not be inferred from a local signature.

## Personal and network boundary

The checkpoint is signed by the individual Symbiont's TSK root. Network
witnesses may attest to its digest and epoch, but that attestation does not
grant them authority to alter the personal Core, identity, memory, or local
permissions. Network policy state is represented only by its epoch and digest.
