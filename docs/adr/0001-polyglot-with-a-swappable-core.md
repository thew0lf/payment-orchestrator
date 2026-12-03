# 1. Polyglot by bounded context, with the payments core defined by its contract

## Status

Accepted

## Context

The platform shows what a payments team builds, and it must also be a system someone can run.
Each part of a payment platform has a language whose ecosystem fits it: the JVM for transactional
cores, with mature tooling for ledgers and workflows; Go for network edges that hold thousands of
connections; Python for models and feature work; Rust for the one component that handles card
numbers in memory. A single-language platform hides those trade-offs. A language chosen per whim
makes the platform unmaintainable.

## Decision

Each bounded context uses the language that fits it. The contracts in `contracts/` are the only
coupling between contexts.

| Context | Language | Why |
|---|---|---|
| Payments core, payout gateway | Kotlin 2.4 on Spring Boot 4, Java 25 | Transactions, ledger, Temporal workflows; the deepest tooling for correctness |
| Connector gateway, router, webhook ingester | Go | High-concurrency network edges, small static binaries, fast cold start |
| Risk scoring | Python | The model and feature ecosystem; rules evaluated next to the model |
| Token vault | Rust | Memory safety and explicit zeroization for card data |
| Operator console | TypeScript, Next.js | The server is the only BFF; the browser holds no tokens |

The payments core is defined by its contract, not its implementation. The Kotlin payments core
implements it. The operator console's demo backend answers the subset the console uses and is
selected when `CORE_BASE_URL` is unset.

## Consequences

The organization needs reviewers fluent in five languages, so the engineering standard (PP-04)
fixes conventions that hold across all of them: the same error model, idempotency rules, logging
fields, metric names and health checks. Contract changes are the expensive part. They are gated by
`buf breaking` and by the generated OpenAPI document, whose committed copy CI compares with a fresh
build.
