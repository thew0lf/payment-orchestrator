# 11. Temporal for payment, payout and reconciliation workflows from day one

## Status

Accepted

## Context

Payments are long-running: authorizations expire, captures wait, ACH settles over days and can be
returned for weeks, and payouts batch to a cutoff. Hand-rolled state machines on cron jobs and
retry tables are where payment bugs live.

## Decision

When `TEMPORAL_TARGET` is set, Temporal runs the payment workflow (each hop as an activity, plus an
authorization-expiry timer) and the release of a payment approved from review. Without it, the
charge runs in the request. The reconciler and the payout batch release run as scheduled jobs in
their services. Activities are idempotent by construction (ADR 8). The banking calendar owns every
settlement date.

## Consequences

Retries, timers and resumption of a charge after a crash come from the workflow engine, not from
code each team writes again. The cost is one more platform dependency, run as Temporal Cloud across
both clouds.
