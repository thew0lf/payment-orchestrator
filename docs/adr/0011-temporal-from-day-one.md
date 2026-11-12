# 11. Temporal for payment, payout and reconciliation workflows from day one

## Status

Accepted

## Context

Payments are long-running: authorizations expire, captures wait, ACH settles over days and can be
returned for weeks, payouts batch to a cutoff. Hand-rolled state machines on cron jobs and retry
tables are where payment bugs live.

## Decision

Temporal runs the durable parts: the payment workflow (authorize, cascade, capture, expiry), the
reconciler for `unknown`, ACH settlement and returns, payout batches against the banking calendar,
and webhook delivery retries. Activities are idempotent by construction (ADR 8). The banking
calendar service owns every settlement date.

## Consequences

Retries, timers and resumption after a crash come from the workflow engine, not from code each team
writes again. The cost is one more platform dependency, run as Temporal Cloud across both clouds.
