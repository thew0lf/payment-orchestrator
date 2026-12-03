# 1. Polyglot by bounded context, with a swappable payments core

## Status

Accepted

## Context

The platform is a showcase of what a modern payments team builds, and it must also be a system
someone could run. Every part of a payment platform has a language its ecosystem favours: the JVM
for transactional cores with mature tooling for ledgers and workflows, Go for network edges that
hold thousands of connections, Python for models and feature work, Rust for the one component that
handles card numbers in memory. A single-language platform hides those trade-offs; a language per
whim makes the platform unmaintainable.

## Decision

Each bounded context gets the language that fits it, and the contracts in `contracts/` are the only
coupling between them:

| Context | Language | Why |
|---|---|---|
| Payments core, payout gateway | Kotlin 2.4 on Spring Boot 4, Java 25 | Transactions, ledger, Temporal workflows, the deepest tooling for correctness |
| Connector gateway, router, webhook ingester | Go | High-concurrency network edges, small static binaries, fast cold start |
| Risk scoring | Python | The model and feature ecosystem; rules evaluated next to the model |
| Token vault | Rust | Memory safety and explicit zeroization for card data |
| Operator console | TypeScript, Next.js | The server is the only BFF; the browser holds no tokens |

The core is swappable. Go and TypeScript implementations of the same core contract run the same
test suite (OpenAPI conformance, state machine property tests, ledger invariants, simulator
end-to-end, dashboard end-to-end). One deploy setting selects the core.

## Consequences

The organisation needs reviewers fluent in five languages, so the engineering standard (PP-04)
fixes conventions that hold across all of them: the same error model, idempotency rules, logging
fields, metric names and health checks. Contract changes are the expensive part and are gated by
`buf breaking` and the generated OpenAPI. The swappable core is the proof that the contracts, not
the implementation, define the system: a core that drifts from the contract fails the build.
