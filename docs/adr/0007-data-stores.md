# 7. PostgreSQL holds every balance and state transition; other stores are rebuildable

## Status

Accepted

## Context

Polyglot persistence is easy to over-apply. Payment state needs serializable transactions, a
double-entry ledger and an outbox in the same commit. Configuration and documents change shape per
tenant. Hot counters need atomic increments at very low latency. Reports need columnar scans.

## Decision

| Store | Holds | Rule |
|---|---|---|
| PostgreSQL (Aurora) | Payments, attempts, ledger, outbox, payouts | The only store with a balance or a state transition |
| Redis (Valkey) | Idempotency fast path, caps, sticky sessions, circuits | Rebuildable from events; losing it degrades routing, never money |
| Kafka | Every domain event from the outbox | Published at least once by the service's outbox publisher after commit; an event exists only if its state change committed |
| BigQuery | Reports, routing history, ratios | Built from events, never from transactional tables |
| Object storage with retention lock | Settlement files, evidence, model artifacts, audit archive | Immutable and versioned |

## Consequences

Correctness depends on one database and one outbox. Every other store can be dropped and rebuilt.
The router shows this: its Redis state holds caps and stickiness but no money. Routing
configurations and rules are files mounted into the services that read them.
