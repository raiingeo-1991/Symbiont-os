# IH-03-05: CheckpointAnchorProvider contract

## Purpose

`CheckpointAnchorProvider` is the read-only boundary between Core startup and a
future trusted transport for independent checkpoint evidence. It is not a
network implementation and does not itself establish witness independence.

## Contract

The provider supplies the local signed checkpoint, reports transport
availability, fetches the latest remote checkpoint with attestations, or loads
previously received evidence for offline use. It also exposes the active
network policy and the locally verified TSK witness registry.

Policy and registry are trusted local inputs. They must not be accepted from an
unauthenticated remote response. The startup guard remains responsible for
signature, scope, policy, quorum, freshness, rollback, and fork verification.

## Safety rules

- Missing local checkpoint returns `ANCHOR_MISSING`; it is never auto-created.
- First enrollment/re-enrollment requires a separate owner-authorized process.
- Live evidence can enable normal startup only after the startup guard verifies
  it and finds an exact checkpoint match.
- Cached evidence can enable `LIMITED_OFFLINE` only. Critical mutations and
  network quorum operations remain disabled.
- Provider errors, malformed evidence, unknown policy, and missing evidence fail
  closed. No provider result is treated as verified merely because it was
  returned successfully.
- Provider methods are read-only with respect to the personal Core.
- Witness attestations confirm a checkpoint only; they grant no authority over
  personal identity, memory, permissions, mandates, or decisions.

## Integration boundary

This patch adds the provider contract and a fail-closed adapter into the
existing startup guard. It does **not** wire a concrete provider into
`Symbiont.__init__`, implement P2P transport, define collective network policy,
or implement owner-authorized enrollment. Therefore it is not yet a complete
Core startup enforcement rollout. A concrete provider and the owner-controlled
enrollment lifecycle are prerequisites for enabling enforcement in production.
