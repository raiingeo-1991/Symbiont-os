# Symbiont Economy

## Status

The current implementation provides a local wallet, daily food allocation,
Quest rewards, escrow and secure settlement.

The economic layer is implemented as a stateful component of Symbiont Core.
Quest settlement is connected to the security layer through `SecureSettlement`.

The broader economic model described in the Symbiont vision — including
reputation, witnesses and arbitration — remains a future extension and is
not represented as completed functionality here.

---

## Wallet

Each Symbiont has a local wallet containing:

- current balance;
- lifetime received amount;
- lifetime spent amount.

Wallet state is persisted in the Core state file.

Economic mutations are recorded in the EventJournal.

---

## Food Allocation

The Economy contains a daily food allocation mechanism.

The allocation is controlled by the configured food budget and is recorded
as an economic journal event.

The current implementation therefore contains the mechanism for a basic
daily threshold, while the broader economic policy remains part of the
project's conceptual model.

---

## Quest Economy

A Quest may contain a reward.

For delegated Quests, the creator's reward is reserved before the Quest is sent to the remote Symbiont.

The current delegated payment flow is:

```text
Creator
   |
   | reserve_quest()
   v
Creator Economy Escrow
   |
   | QUEST_OFFER
   v
Worker
   |
   | execute cognitive operation
   | return result
   v
Creator
   |
   | owner reviews the result
   | verify_result()
   |
   | QUEST_PAYMENT
   v
Worker
   |
   | receive_quest_payment()
   | validate and credit Worker wallet
   v
Creator
   |
   | finalize_quest_payment()
   v
Escrow finalized
```

The payment exchange and the escrow lifecycle are related but separate operations.

The Worker receives the reward through "receive_quest_payment()" on the Worker-side Economy instance. The Creator then finalizes the reserved escrow through "finalize_quest_payment()" after receiving the payment confirmation.

Escrow

Quest escrow currently supports four explicit states:

- "ESCROW"
- "RELEASED"
- "REFUNDED"
- "FROZEN"

Reserve

"reserve_quest()" removes the reward from the available wallet balance and creates an escrow record.

The escrow record stores information including:

- quest ID;
- creator node;
- worker node;
- creator type;
- worker type;
- reward;
- currency;
- creation time;
- expiration time;
- optional proof;
- escrow state.

Release

"release_quest()" marks an eligible escrow as "RELEASED" and credits the reserved amount to the wallet of the Economy instance on which the method is called.

It is not the remote Worker payment operation.

In the normal delegated Quest payment flow, the Worker receives the payment through "receive_quest_payment()". The Creator then closes the escrow using "finalize_quest_payment()".

A frozen escrow cannot be released through the ordinary release path. If the Worker has already received payment but the Creator cannot finalize the escrow, the escrow is frozen for explicit recovery.

Refund

"refund_quest()" returns the reserved reward to the wallet of the Economy instance on which it is called and marks the escrow as "REFUNDED".

A frozen escrow cannot be refunded automatically. It requires an explicit recovery decision after the payment state has been reconciled.

Freeze

"freeze_quest()" changes an active escrow from "ESCROW" to "FROZEN" and records the reason.

Freezing prevents an unresolved settlement from being silently treated as completed or refunded.

Worker Payment

"receive_quest_payment()" handles the Worker-side receipt of a delegated Quest reward.

Before crediting the Worker wallet, it validates the payment against the recorded execution information. The checks include the Quest identity, creator, reward amount, currency, worker node and replay protection.

The payment receipt is recorded in the receiving Economy state and EventJournal.

The Creator-side "finalize_quest_payment()" closes the escrow after the Worker confirms receipt. It marks the escrow as released and records that payment has been finalized; it does not credit the Worker wallet itself.

This separation is important:

- "receive_quest_payment()" credits the Worker.
- "finalize_quest_payment()" finalizes the Creator's escrow.
- "release_quest()" credits the wallet of the Economy instance on which it is called; it is not a substitute for the Worker payment exchange.

Quest Completion

The current delegated Quest flow is:

1. Check that the Creator has enough available balance.
2. Create the Quest.
3. Reserve the reward in the Creator's escrow.
4. Send "QUEST_OFFER" through P2P.
5. The Worker processes the incoming Quest through the Mind/Cognitive layer.
6. The Worker returns the execution result.
7. The Creator's owner reviews the result. Only after the owner confirms it does the Creator send a separate "QUEST_PAYMENT" message.
8. The Worker validates and receives the payment through "receive_quest_payment()".
9. After receiving the payment confirmation, the Creator finalizes the escrow through "finalize_quest_payment()".

If the Worker has received payment but the Creator cannot finalize the escrow, the Creator freezes the escrow so the inconsistent settlement state requires explicit recovery.

If the peer is unavailable or rejects the Quest before payment is completed, the applicable refund path may return the reserved amount to the Creator.

The incoming Quest handler performs a cognitive operation. It does not provide general-purpose physical-world execution.

A "COMPLETED" response represents the result of the current runtime flow. It is not a universal machine-verifiable proof that any real-world outcome has occurred.

---

## Proof

The Economy escrow record already contains an optional `proof` field.

However, the current implementation does not yet provide a complete
machine-verifiable proof pipeline that independently establishes whether a
Quest was objectively completed.

Therefore:

`proof field ≠ completed proof-verification system`

A future proof layer must be integrated only after its contract and existing
Quest flow have been audited.

---

## Reputation and Rank

The current Quest model contains:

`required_rank`

This allows a Quest to carry a required rank value.

However, the implementation does not currently contain a complete
node reputation system that:

- calculates reputation from Quest history;
- derives rank from verified outcomes;
- automatically changes rank based on behavior;
- enforces rank requirements against incoming Quest execution.

Memory ranking functions are unrelated to social or node reputation and
should not be interpreted as a reputation system.

---

## Witnesses and Arbitration

The project vision describes witnesses and arbitration as mechanisms for
handling disputed Quest completion.

Those mechanisms are not currently implemented as a complete
runtime subsystem.

They therefore remain part of the planned economic model rather than
completed functionality.

---

## Economic State Integrity

Economic transitions are recorded through the Core EventJournal.

Current escrow transitions produce events including:

- `economy.escrow_reserved`
- `economy.escrow_released`
- `economy.escrow_refunded`
- `economy.escrow_frozen`
- `economy.escrow_payment_finalized`
- `economy.payment_received` (on the Worker's side)

When SCA-1 Shadow is enabled, these events can also be observed by the
continuity layer and represented in its independent continuity ledger.

---

## Current Implementation Boundary

Implemented:

- local wallet;
- wallet persistence;
- daily food allocation mechanism;
- Quest rewards;
- escrow reservation;
- escrow release;
- escrow refund;
- escrow freeze;
- secure settlement boundary;
- economic event journaling;
- SCA-1 observation of escrow events.

Not yet implemented as a complete runtime subsystem:

- reputation;
- automatic rank derivation;
- machine-verifiable Quest proof;
- witnesses;
- arbitration;
- distributed economic consensus.

The documentation intentionally distinguishes working mechanisms from the
long-term economic model.

---

## Principle

Economy should remain a state and settlement layer.

Quest logic defines what is being done.

Security defines whether the operation is authorized.

P2P defines how the request travels.

Economy owns balances and escrow.

Continuity records relevant economic transitions without replacing Economy
as the source of truth.
