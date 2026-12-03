# Architecture process: from intent to a running payment platform

Owner: Architecture
Status: Working agreement
Audience: engineering leads, product, security and compliance, executive sponsors

This document describes how the platform goes from strategy to running software without big-bang
risk. The process is light on ceremony and heavy on artifacts that can be checked: contracts, ADRs,
a control matrix and a vertical slice that runs.

## Principles

1. **Money first, features second.** Idempotency, the ledger, `UNKNOWN` handling and reconciliation
   are designed before any feature that moves money. A feature that cannot say what happens when the
   processor goes quiet is not ready.
2. **Contracts before code.** The public API, the service Protobufs and the event schemas land first
   and are checked for breaking changes on every commit. The five languages share nothing else.
3. **Decisions are written down.** Anything expensive to reverse is an ADR with context, decision
   and consequences (`docs/adr`).
4. **Thin vertical slices.** One charge flowing through every service retires more risk than a
   complete design. The slice is widened, never rewritten.
5. **Compliance is a property of the code.** Controls are defined once, tagged on every resource
   and checked in CI. Evidence is a query, not a quarterly scramble.
6. **Seams over vendors.** Processors, payout providers, vaults, identity and clouds sit behind
   contracts so they can be swapped. The swappable payments core demonstrates the principle.

## Phases and their artifacts

| Phase | Work | Artifact | Gate |
|---|---|---|---|
| 1. Framing | Actors, jobs, constraints (PCI scope, latency, settlement windows, data residency), what is out | Problem and constraints brief, PP-01 Sections 01 and 02 | Sponsor agrees the scope and the non-goals |
| 2. Shape | Bounded contexts, language per context, data ownership | PP-01, PP-02 diagrams | Every context has one owner and one store of record |
| 3. Contracts | OpenAPI profile, Protobufs, event schemas, error model | `contracts/`, lint and breaking checks in CI | Contracts review signed by two context owners |
| 4. Decisions | The expensive choices | ADRs in `docs/adr`, PP-03 | No open ADR blocks the slice |
| 5. Controls | One matrix, four frameworks | `infra/terraform/controls/matrix.yaml`, PP-06 | Every control has an implementing resource and a test |
| 6. Slice | One charge end to end, including a decline cascade and a lost answer | Running services, `deploy/local/smoke.sh` | Smoke passes locally |
| 7. Widen | ACH, payouts, wallets, disputes, more processors | Backlog epics with acceptance criteria | Each epic ships behind the same contracts |
| 8. Operate | SLOs, runbooks, game days, assessments | Dashboards, alert groups, evidence queries | First PCI DSS service provider assessment |

## How decisions are made

- **Who decides.** The context owner proposes; architecture reviews; security reviews anything in
  or connected to the cardholder data environment. Disagreement is written into the ADR's
  consequences, not lost in a thread.
- **When to write an ADR.** When reversing the choice would take more than a sprint, or when it
  changes a contract, the PCI scope or the store of record.
- **When to revisit.** A new ADR that links back supersedes the old one. The old ADR stays.

## Reviews built into the work

- Every pull request runs contract checks, the tests of each language it touches, the operator
  console's end-to-end tests, Terraform policy tests and Checkov, and Helm rendering with Kubernetes
  checks.
- Every document is reviewed before it is shared, by a reviewer who did not write it.
- Two people promote a money-affecting rule from shadow to live.

## Worked example: the routing slice

1. **Framing.** Tenants hold many merchant accounts and need volume spread across them within caps,
   with soft declines retried elsewhere and rebills kept on their original account.
2. **Contract.** `payorch.router.v1.RouterService`: `Route`, `RecordOutcome`,
   `GetMerchantAccountHealth`, with the config snapshot on every decision.
3. **Decision.** Rules are data evaluated in process (ADR 5); hot state lives in Redis and is
   rebuildable (ADR 7).
4. **Slice.** The router, the connector gateway's processor simulator and the smoke test prove that
   an issuer outage on one acquirer cascades to another and that caps move as outcomes arrive; the
   router's tests cover sticky sessions and circuit breakers.
5. **Widen.** The widen phase adds cost-aware weights, salvage ladders and the rules builder behind
   the same contract.
