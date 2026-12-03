# 8. UNKNOWN is a payment state, owned by the reconciler

## Status

Accepted

## Context

A processor call can time out after the processor has charged the card. Retrying blindly charges
twice; marking the payment failed lets the customer pay twice. Both are common and expensive bugs.

## Decision

- A payment whose processor answer is lost enters `unknown`. Nothing retries or re-charges it.
- The reconciler resolves it by asking the processor (`GetStatus` by transaction or payment id),
  then moves it to the true state with a ledger entry.
- Every processor attempt carries an idempotency key derived from the payment id and attempt
  number, sent as the processor's merchant reference, so a replay is also a replay at the processor.
- No database transaction stays open across a processor call: write `authorizing`, commit, call,
  then write the outcome.
- If the processor has no record of the payment after the give-up window (30 minutes), the
  reconciler marks it failed with no ledger movement. A payment interrupted before any processor
  call is marked failed.

## Consequences

The connector simulator models this path: `.99` amounts lose the answer, a replay returns the true
result, and `GetStatus` finds the charge. The local smoke test exercises it. The operator console
shows the reconciler queue and explains that nothing re-charges those payments.
