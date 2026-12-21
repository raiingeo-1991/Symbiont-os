# IH-03-02: Verified component collection

This increment connects the IH-03 ContinuityCheckpoint contract to the existing
EventJournal, SCA-1 ContinuityLedger, MemoryIntegrity, and TSK witness-authority
registry. Collection is read-only and fails closed.

## Component heads

- EventJournal: `verify()` followed by a full verified read; sequence is event count.
- ContinuityLedger: `verify()` plus `head_anchor()`. If its PersistentWitness is
  enabled, its status must be valid and match the ledger.
- MemoryIntegrity: `assert_valid()` must report `valid=true` and a `SEALED` seal.
  The head digest binds ledger tail, manifest bytes, and seal bytes.
- TSK witness registry: the signed TSK state is verified, then a deterministic
  digest of all historical key records is paired with a monotonic registry version.

The TSK registry version increments on successful registration, key rotation,
and revocation. It is included in the TSK signed state and exported state. Older
signed states without the field load as version zero for compatibility. Import
restores the signed version from the imported state.

`create_verified_checkpoint()` requires explicit network policy epoch and hash;
there are no guessed defaults or synthetic component heads. This local collector
does not itself provide an independent network anchor or prevent full-device
rollback. Those remain later IH-03 work.
