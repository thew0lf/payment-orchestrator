<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
  <img src="docs/assets/logo.svg" alt="Payment Orchestrator" width="110">
</picture>

# Payment Orchestrator

**A polyglot payment orchestration platform: many processors, one contract, no double charges.**

Designed and architected by Bill Cuevas

Multi-merchant routing · soft-decline cascades · idempotency end to end · a Rust token vault · risk scoring · ACH and payouts · compliance as code

[![contracts](https://github.com/thew0lf/payment-orchestrator/actions/workflows/contracts.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/contracts.yml)
[![go](https://github.com/thew0lf/payment-orchestrator/actions/workflows/go.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/go.yml)
[![rust](https://github.com/thew0lf/payment-orchestrator/actions/workflows/rust.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/rust.yml)
[![python](https://github.com/thew0lf/payment-orchestrator/actions/workflows/python.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/python.yml)
[![dashboard](https://github.com/thew0lf/payment-orchestrator/actions/workflows/dashboard.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/dashboard.yml)
[![infra](https://github.com/thew0lf/payment-orchestrator/actions/workflows/infra.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/infra.yml)
[![kotlin](https://github.com/thew0lf/payment-orchestrator/actions/workflows/kotlin.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/kotlin.yml)
[![data-jobs](https://github.com/thew0lf/payment-orchestrator/actions/workflows/data-jobs.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/data-jobs.yml)
[![deploy](https://github.com/thew0lf/payment-orchestrator/actions/workflows/deploy.yml/badge.svg)](https://github.com/thew0lf/payment-orchestrator/actions/workflows/deploy.yml)

![Kotlin](https://img.shields.io/badge/Kotlin-2.4-7F52FF?logo=kotlin&logoColor=white)
![Go](https://img.shields.io/badge/Go-00ADD8?logo=go&logoColor=white)
![Rust](https://img.shields.io/badge/Rust-000000?logo=rust&logoColor=white)
![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![gRPC](https://img.shields.io/badge/gRPC-244c5a?logo=grpc&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-DC382D?logo=redis&logoColor=white)
![Kafka](https://img.shields.io/badge/Kafka-231F20?logo=apachekafka&logoColor=white)
![Temporal](https://img.shields.io/badge/Temporal-000000?logo=temporal&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-326CE5?logo=kubernetes&logoColor=white)
![OpenTofu](https://img.shields.io/badge/OpenTofu-FFDA18?logo=opentofu&logoColor=black)

[Quick start](#quick-start) · [Architecture](#architecture) · [Components](#components) · [Technologies](#technologies) · [Documentation](#documentation)

</div>

---

A tenant holds merchant accounts across several processors. For each charge request, the platform:

- scores the charge,
- picks an account within its caps and tries it,
- cascades a soft decline to a different acquirer,
- records every hop with the routing config that chose it, and
- posts the result to a double-entry ledger.

When a processor stops answering, the payment becomes `UNKNOWN`, and the reconciler, not a retry,
finds out what happened. Card data lives only in the token vault, a small Rust service; every other
service handles tokens.

Each part is written in the language whose ecosystem fits it. The contracts in
[`contracts/`](contracts) are the only thing the parts share. The payments core is defined by its
contracts; the implementation in this repository is Kotlin.

## Architecture

```mermaid
flowchart LR
  subgraph clients[Clients]
    API[Tenant API: AIP profile]
    UI[Operator console: Next.js BFF]
  end

  subgraph core[Payments core: Kotlin]
    SM[State machine and requestId receipts] --> L[(PostgreSQL: ledger and outbox)]
  end

  PG[Payout gateway: Kotlin]

  subgraph edge[Edge: Go]
    R[Router: rules, caps, cascade]
    C[Connector gateway]
    W[Webhook ingester]
  end

  subgraph cde[Cardholder data environment]
    V[Token vault: Rust]
  end

  RS[Risk scoring: Python]
  P1[(Processors)]

  API --> SM
  UI --> SM
  SM --> RS
  SM --> R
  SM --> C
  SM --> PG
  R --> RD[(Redis: caps, sticky, circuits)]
  C -->|Forward| V
  V -->|allow-listed hosts| P1
  P1 -->|signed webhooks| W
  W -->|verify| C
  W --> K[[Kafka]]
  L -->|outbox publisher| K
```

One charge, in order:

1. **Receive**: the API requires a `requestId`. A repeat returns the stored response; a different body with the same id returns 422.
2. **Score**: rules run first (including shadow rules, which record but never act), then a versioned model with a kill switch.
3. **Route**: pick a config by rule; filter accounts by currency, brand, caps, international share and circuit state; weight them by recent approval rate; honor continuity and sticky sessions; avoid the account that last declined this card.
4. **Attempt**: commit `authorizing`, call the connector with a per-attempt idempotency key, then commit the outcome. No transaction stays open across a processor call.
5. **Cascade**: on a soft decline that advises it, try the next account on a different acquirer, up to the config's hop limit.
6. **Settle**: post the ledger entry and the event in one commit. The banking calendar owns every settlement date.
7. **Reconcile**: an answer that never arrived is `UNKNOWN` and is resolved by asking the processor. Nothing re-charges it.

The full design is in [PP-01 Technical Architecture](docs/pdf/PP-01-Technical-Architecture.pdf).

## Quick start

Everything runs on native toolchains, without Docker. PostgreSQL (`initdb`, `postgres`, `pg_isready`,
`createdb`) must be on `PATH`; `mise install` does not provide it.

```bash
mise install                                        # every language toolchain, Redis, process-compose
deploy/local/init.sh                                # random development keys, git ignored
process-compose -f deploy/local/process-compose.yaml up
deploy/local/smoke.sh                               # in another terminal
```

```
2 · issuer outage on acq_north, cascaded
        hop 0  ma_atlas_1         DECLINED     ISSUER_UNAVAILABLE
        hop 1  ma_beacon_1        APPROVED
  ok  cascaded, approved BEA_0000000007
3 · lost answer, resolved by GetStatus
        hop 0  ma_atlas_1         UNKNOWN
  ok  reconciler finds it captured at ma_atlas_1 (ATL_0000000008)
```

The operator console is at <http://localhost:3000>. The [getting started guide](docs/getting-started.md)
covers the simulator's scenarios, calling services by hand and every test suite.

<p align="center"><img src="docs/assets/console-payment.png" alt="Payment detail: every cascade hop with the routing config that chose it" width="860"></p>

## Components

| Part | Language | State |
|---|---|---|
| Contracts: OpenAPI, Protobuf, event schemas | YAML, Protobuf, JSON Schema | Built; linted and checked for breaking changes |
| Payments core | Kotlin | Built; state machine, `requestId` receipts, double-entry ledger, outbox, cascade, a reconciler that also recovers charges a dead process left behind; drives `smoke.sh` through its public API |
| Router | Go | Built; PP-01 Section 07 end to end on Redis |
| Connector gateway with processor and payout simulators | Go | Built; three processors, three raw dialects, one decline taxonomy; a `payout.v1` provider simulator |
| Webhook ingester | Go | Built |
| Token vault | Rust | Built; envelope encryption, Forward, caller allow lists |
| Risk scoring | Python | Built; rules with shadow mode; LightGBM model with per-feature contributions and a kill switch; velocity windows shared across replicas in Redis and fed by `payment.created` events through `risk_scoring.velocity_stream`; card-testing and BIN-enumeration rules; streaming detectors for card testing, enumeration, refund abuse, payouts to new destinations, account takeover and dispute ratios; a merchant account ratio monitor with routing weight proposals |
| Payout gateway | Kotlin | Built; the banking calendar (`calendar.v1`), remittance checks with CCD+ and CTX addenda, payees and payouts on PostgreSQL behind the core's API, batches released at each cutoff to `payout.v1` providers, ACH returns and notifications of change |
| Operator console | TypeScript | Built; runs live against the core with signed two-minute operator tokens, or on a demo backend that honors the API profile |
| Assistant | Python, Amazon Bedrock | Built; fraud-case and operations modes, tool calls with the caller's permissions, proposals instead of actions, hybrid retrieval with citations, card data removed before the model, retrieval evals in CI; guardrail and logging in Terraform |
| Data jobs | PySpark | Built; point-in-time training sets, monthly dispute and fraud ratios, velocity feature backfills, settlement reconciliation; EMR Serverless in Terraform |
| Terraform: AWS primary, GCP edge | HCL | Built; four frameworks encoded as control tags |
| Helm chart and images | YAML, Dockerfile | Built; rendered and checked in CI |

The [backlog](docs/planning/backlog.md) has every ticket with its acceptance criteria and status.

## Technologies

| Area | Choice | Why |
|---|---|---|
| Payments core | Kotlin 2.4, Spring Boot 4, Java 25, Temporal | Transactions, ledger and durable workflows with the deepest tooling |
| Network edge | Go, Connect (gRPC compatible) | Concurrency, small static binaries, readable JSON on the wire for debugging |
| Card data | Rust, AES-256-GCM, KMS | Memory safety and zeroization where card numbers exist |
| Risk | Python, LightGBM | The model ecosystem, with rules evaluated beside the model |
| Operator console | Next.js 16, React 19, shadcn/ui, TanStack | The server is the only BFF; the browser never holds a token |
| Data | PostgreSQL, Redis (Valkey), Kafka (MSK) | One store of record for money; everything else rebuildable |
| Platform | AWS (EKS, Aurora, MSK, KMS), GCP (edge), OpenTofu, Helm | Primary plus a live second cloud |
| Compliance | One control matrix to PCI DSS v4.0.1, SOC 2, ISO 27001:2022, HIPAA | Tags on every resource, labels on every workload, Checkov in CI |

## Documentation

| Document | What it covers |
|---|---|
| [PP-01 Technical Architecture](docs/pdf/PP-01-Technical-Architecture.pdf) | The whole design, section by section |
| [PP-02 Reference Architecture and Diagrams](docs/pdf/PP-02-Reference-Architecture.pdf) | Context, sequences, deployment across two clouds, authorization scope |
| [PP-03 Architecture Decision Records](docs/pdf/PP-03-Architecture-Decision-Records.pdf) | The fifteen ADRs in [`docs/adr`](docs/adr) |
| [PP-04 Enterprise Standard](docs/pdf/PP-04-Enterprise-Standard.pdf) | Conventions every language follows |
| [PP-05 PCI and Vault Research](docs/pdf/PP-05-PCI-and-Vault-Research.pdf) | Scope, the vault, tenant scope options |
| [PP-06 Compliance Controls Matrix](docs/pdf/PP-06-Compliance-Controls-Matrix.pdf) | Generated from `infra/terraform/controls/matrix.yaml` |
| [Architecture decisions](docs/DECISIONS.md) | Every decision and the reason behind it |
| [Architecture portfolio](docs/pdf/Payment-Orchestrator-Architecture-Portfolio.pdf) | PP-01 to PP-06 in one PDF |
| [Getting started](docs/getting-started.md) · [Configuration and security](docs/configuration.md) | Running, testing, every setting |
| [Fraud monitoring and AI](docs/design/fraud-and-ai.md) · [Logging and SIEM](docs/design/logging-and-siem.md) · [Process](docs/architecture/process.md) · [Wireframes](docs/design/wireframes.md) · [Backlog](docs/planning/backlog.md) | How the work is done, and the backlog |

## Repository layout

```
contracts/            OpenAPI (generated), Protobuf, event schemas, RuleFilter schema and fixtures, Go bindings
services/
  connector-gateway/go   processor and payout connectors and their simulators
  router/go              routing, caps, cascade
  webhook-ingester/go    inbound processor webhooks
  token-vault/rust       card data, envelope encryption, Forward
  risk-scoring/python    rules and model
  payments-core/kotlin   payments core: state machine, ledger, outbox, reconciler
  payout-gateway/kotlin  banking calendar and payouts
  data-jobs/pyspark      training sets, ratios, velocity backfills, settlement reconciliation
  assistant/python       Bedrock assistant: tools, retrieval, guardrails
apps/admin-dashboard  operator console
infra/terraform       AWS and GCP, control matrix, policy tests
infra/detections      SIEM detections and their tests
deploy/               Helm chart, images, native local stack
  mesh/                 Istio install values and mesh-wide policy
  policy/               Kyverno admission policies and their tests
  logging/              Fluent Bit configuration and redaction tests
scripts/              repository checks, such as the event schema validator
docs/                 PP series, ADRs, process, wireframes, backlog
```

Licensed under Apache 2.0.
