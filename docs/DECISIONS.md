# Payment Orchestrator: Architecture Decisions

Author: Bill Cuevas. This is a running log of the architecture decisions behind the platform and the reasons for them; the formal records are the ADRs in `docs/adr`.

## What this is

A generic, multi-tenant billing and payments platform for any client: SaaS platforms, marketplaces, subscription businesses, service and field-service companies. Each tenant (client) owns its own merchant accounts and processor relationships; the platform orchestrates charges, billing, collections, payouts, routing and reconciliation across them.

It is a public portfolio project in the style of github.com/thew0lf/clinical-ai-gateway. It must stay vendor-neutral and client-neutral: never name a specific prospective client, employer or customer anywhere in code, docs or commits.

## Core principle: polyglot at every level

1. **Across the system:** each service in the language that fits the problem.
2. **Within each service:** the same contract implemented in more than one language, swappable, all passing one shared contract-test suite (`services/<service>/<language>/`).
3. **Data:** each data shape in the store that fits it (PostgreSQL ledger, Redis hot state, Kafka events, warehouse analytics).
4. **Delivery:** the same workflow and golden paths in every language. Fundamentals (data structures, algorithms, systems design, concurrency) and contracts are the constant; language is a choice.

**Decided Nov 11, 2026: one true polyglot system, with the payments core swappable in three languages.**
- The payments core is implemented three times against one contract: Kotlin 2.4 / Spring Boot 4 / Java 25 (primary), Go, TypeScript/NestJS. All three pass the same contract-test suite and simulator end-to-end runs.
- Every other service is built once in its best-fit language (Go connector gateway, router and webhooks; Python risk scoring; Rust vault; Kotlin payouts).
- One React/shadcn admin dashboard runs unchanged against any core; a single deploy setting selects the core.
- CI runs the full suite against all three cores on every commit; the README shows the Kotlin / Go / TypeScript matrix.
- Not three parallel stacks: that triples work and hides the architecture judgment.
- Optional later: a GraalVM experiment (JVM core calling Python fraud rules in process).

**Revised later on Nov 11, 2026, after a technology review:**
- Primary core moved from Java 21 / Spring Boot 3 to Kotlin 2.4 on Spring Boot 4 / Java 25. Spring Boot 3.5 open-source support ended June 2026; Spring Boot 4 moved the portfolio to a Kotlin 2 baseline; sealed hierarchies fit the state machine and decline taxonomy.
- Alternate cores are Go and TypeScript (three distinct runtimes), replacing Python and Node.
- Connector gateway moved from Kotlin to Go so the whole edge (gateway, router, webhook ingester) is one language. Kotlin keeps the payout gateway.
- Temporal is in from day one, in the Launch tier and in weeks 3 to 6, because it is the strongest correct-by-construction signal. SDKs: Java (used from Kotlin), Go, Python, TypeScript, Rust (GA September 2026).
- Frontend: Next.js 16, React 19, shadcn/ui, TanStack Query and Table, TypeScript strict, client generated from OpenAPI. The dashboard calls the core's public OpenAPI directly. The Next.js server is the only BFF (OIDC session, aggregation, no business logic). No separate Node or Python API tier. Node appears through the Next.js server, the NestJS alternate core and the TypeScript SDK.
- Doc framing: PP-01 opens with the thesis that fundamentals and contracts are the constant and AI makes polyglot practical, and closes with how AI is used in the platform and in how it is built.

## Scope for v1: everything

| Service | Primary | Alternate implementations |
|---|---|---|
| Payments core (API, orchestrator, state machine, ledger, outbox) | Kotlin 2.4, Spring Boot 4, Java 25 | Any implementation serving the same contracts |
| Connector gateway | Go (connect-go) | Kotlin |
| Router (per-tenant routing) | Go | Kotlin |
| Webhook ingester | Go | |
| Risk scoring (the service is `services/risk-scoring`, proto package `payorch.risk.v1`) | Python 3.14, gRPC, LightGBM | |
| Token vault (optional custom vault) | Rust, tonic, RustCrypto | |
| Payout gateway | Kotlin | |
| Operator console (`apps/admin-dashboard`) | TypeScript strict, Next.js 16, React 19, TanStack Query and Table, Tailwind, shadcn; calls the core's public OpenAPI directly | |
| SDK | TypeScript | |
| Processor and payout simulators (inside the connector gateway) | Go | |
| Assistant | Python, FastAPI, Amazon Bedrock | |
| Data jobs | PySpark on EMR Serverless | |

Shared: OpenAPI 3.1 (public), Protobuf with Buf (gRPC and events), JSON Schema event bodies, optional Temporal (charge and release workflows in the core), PostgreSQL, Redis for the router, Kafka fed by the core's outbox relay, Fluent Bit JSON logs and Prometheus metrics, Terraform + Helm, Istio and Kyverno, GitHub Actions matrix per language.

## Architecture decisions

- **Connector layer as a product:** one contract per processor (authorize, capture, refund, void, status, tokenize), capability flags, normalized decline taxonomy, onboarding and retiring by configuration, contract tests against sandboxes and simulators.
- **Tenants own their merchant accounts.** The platform is not a payment facilitator. Routing happens only across the tenant's own accounts: weights, caps, card-brand rules, cost; platform-wide processor health and circuit breakers; failover; recurring, refunds and voids stay on the original account; chargeback monitoring per tenant across all its accounts (redundancy is legitimate, splitting volume to hide ratios is prohibited).
- **Full multi-merchant load balancer:**
  - Tenant hierarchy: tenant, then brands or companies, each with a pool of its own merchant accounts (MIDs) across processors.
  - Load balancer configs per tenant/brand: named configs, weights per MID, priority order, data-driven rule switching (no code evaluation), forced config by name, cloned config snapshot stored on every transaction.
  - Per-MID caps: min and max charge amount, daily, monthly, trial daily, rebill daily and monthly, reattempt daily, international percentage, card-brand enable/disable (for example Amex, Discover); volume from approved transactions with alerts at 50, 70, 80 and 90 percent.
  - Selection: weighted pick across eligible MIDs, sticky sessions (same customer, card and amount within a window reuse the MID), avoid the MID that last declined this card, cost-aware and approval-rate-aware weighting, platform-wide processor health and circuit breakers.
  - Decline cascade that actually runs: soft declines cascade to decline pools with a max count, skip the same acquirer/ISO, hard-decline list stops cascades, named failover pools.
  - Recurring (continuity) billing: rebills tagged with continuity level, stay on the original MID unless it fails; decline salvage ladder (step-down discounts, reschedule rules) configurable per tenant; optional decline-recovery provider connector.
  - Risk checks before routing: duplicate detection, email/card/BIN/address blacklists, max attempts per card, daily max, trial limits over rolling windows, velocity.
  - Load balancer history per decision, MID management reports, approval and decline reports by config, MID and decline attempt level.
  - Payment methods beyond cards behind the same connectors: ACH/eCheck, PayPal, Google Pay and Apple Pay tokens, and international local methods (boleto, iDEAL and bank redirects).
- **PCI scope is a tenant/business decision with three options:** processor tokens with hosted fields (smallest scope), neutral third-party vault (portability, vendor fee), custom in-house vault (Rust, isolated zone, HSM/KMS, full assessment of the vault zone and connected systems). As a service provider the platform runs quarterly ASV scans, annual penetration tests and segmentation testing under every option. Never claim SAQ A for the platform.
- **Correct by construction:** idempotency keys end to end (Redis fast path plus PostgreSQL unique key), explicit payment state machine including UNKNOWN (never auto-recharged), processor calls outside DB transactions with timeouts and idempotent retries, double-entry ledger with transactional outbox, verified and deduplicated webhooks, automated reconciler (status APIs plus settlement files, exceptions queue).
- **ACH collections are their own lifecycle:** batch, T+1/T+2, PENDING, SUBMITTED, SETTLED, CLEARED, RETURNED; invoices show "processing" until cleared; returns within 2 banking days, unauthorized up to 60 days; reinitiation only for R01/R09, max two; 0.5% unauthorized return threshold; NOCs; bank verification before first debit; CCD/PPD/WEB.
- **Payouts are to people and to companies, instant when the rail allows, multi-provider:** payees with tokenized destinations, remittance addenda, scheduling and batches, trace numbers, settlement from the banking calendar. PayoutConnector contract (create, status, cancel, quote fee and speed) over MassPay, Stripe payouts, Dwolla, Tipalti or a bank API; speed tiers (standard, same-day ACH, instant via RTP, FedNow, push-to-card); faster-payout fee can be passed through to the tenant or recipient; same idempotency, webhook and reconciliation patterns.
- **Billing:** subscriptions and invoices, card-on-file autopay with account updater, compliant surcharging (card brand rules and state laws), Level 2/3 data where networks still reward it, decline-aware dunning, time-zone aware schedules. Billing runs as Temporal workflows from the start.
- **Fraud and AI:** rules plus ML scoring under 100 ms (approve, review, step-up, decline with logged reasons); AI for routing, retry timing, anomaly detection, dispute evidence drafts, reconciliation triage; AI never moves money, models versioned, kill switch.
- **Architecture shape:** modular payments core; only risk, router, webhook ingester, payout gateway and the PCI connector/vault zone split out.
- **Cloud (decided Nov 11, 2026): multi-cloud with a job per cloud.** AWS primary (EKS, Aurora PostgreSQL, MSK + Debezium, ElastiCache Valkey, KMS, CloudHSM in the vault zone, PrivateLink to processors, S3 Object Lock). GCP live for the Go edge and the risk service (GKE Autopilot) and for analytics (BigQuery). Azure mapped in a table, not deployed. Temporal Cloud and MongoDB Atlas span both. The ledger is written in one cloud only. Terraform modules per cloud behind one interface, Argo CD overlays, one Grafana/OpenTelemetry stack. Regions: us-east/us-west active-passive at Growth, EU at Enterprise.
- **Data (decided Nov 11, 2026): multiple stores by shape.** PostgreSQL is the only store that holds a balance or a state transition. MongoDB Atlas holds documents that describe how to process (tenant and brand config, rules, routing configs, merchant-account profiles, capability catalogs, normalized webhook payloads, dispute evidence, risk feature snapshots). Redis hot state, Kafka events, BigQuery analytics, object storage with retention lock.
- **Compliance (decided Nov 11, 2026): one control set, four frameworks.** PCI DSS v4.0.1 as a service provider; SOC 2 Type II (Security, Availability, Confidentiality, Processing Integrity); ISO 27001:2022 as the ISMS wrapper; HIPAA per tenant with a BAA offered and PHI tagged, tenant-keyed, never in events or logs ("HIPAA-aligned", never "certified"); GDPR for residency and erasure. A single controls matrix maps each control to all frameworks with evidence sources in the repo. New doc: PP-06 Compliance Controls Matrix.
- **Grow in tiers:** Launch, Growth, Scale, Enterprise, each triggered by volume, processor cost vs margin, approval-rate or outage pain, dispute rate, billing backlog, team size.

## Documentation series (house style)

Match the clinical-ai-gateway PDFs: off-white page, navy plus one muted blue accent, Charter/Source Serif body, Avenir Next/Inter headings, shield icon cover, "SECTION NN" labels, hand-drawn inline SVG diagrams (no Mermaid), "Figure N ·" captions. Styling and the Playwright PDF renderer are in `docs/tooling/`.

- PP-01 Technical Architecture (approach, decisions above). Source `docs/architecture/PP-01-Technical-Architecture.html`, PDF `docs/pdf/`. Each doc sets its running header with `--doc-code` and an `@page` override in its own style block.
- PP-02 Reference Architecture and Diagrams (system context, charge sequence, the UNKNOWN path, ACH timeline, deployment and network zones, Azure mapping, permission scopes, events)
- PP-03 Architecture Decision Records
- PP-04 Enterprise Standard (polyglot engineering standards, contract-first, golden paths)
- PP-05 PCI and Vault Research
- PP-06 Compliance Controls Matrix (one control set mapped to PCI DSS, SOC 2, ISO 27001, HIPAA, GDPR, with evidence sources)

**Added later on Nov 11, 2026 (API profile, ACH to companies, settlement, webhooks, wallets):**
- The public API follows an AIP-based profile: plural camelCase collections, colon custom methods (`:capture`, `:describe`, `:fieldValues`, `:search`), RFC 7644 filter subset, `orderBy` and `fields`, encrypted bound page tokens, `requestId` idempotency (422 reused, 409 in progress, `Idempotency-Replayed`), `updateMask` plus `If-Match`, RFC 9457 problems under `urn:payorch:problem:`, one audit record per request, declarative field policy reported by `:describe`. Deviations recorded as `x-aip-deviations`. The YAML is generated by `contracts/openapi/build.py`; edit the builder.
- Payees (individual or business) replace recipients. Business payouts carry remittance (CCD+ or CTX addenda, emailed advice), can be scheduled and batched, return trace numbers. `RAIL_CRYPTO_RESERVED` exists; on-chain settlement is explicitly out of v1 (custody, travel rule, licensing).
- Settlement is first class: every movement carries expected, settled and cleared dates from one BankingCalendar service (holidays, cutoffs per rail and provider, return windows per SEC code). `settlement.expected / confirmed / delayed` events.
- Webhooks: signed deliveries (`Webhook-Id`, `Webhook-Timestamp`, `Webhook-Signature` HMAC-SHA256, dual secrets on rotation), 72-hour backoff, delivery log, `:redeliver`, auto-disable after 7 days. Notifications: alert groups for operators, customer and payee preferences, `notification.sent / suppressed` events, ACH advance notice.
- Wallets: Apple Pay, Google Pay, Amazon Pay, PayPal via wallet sessions; token decryption only in the PCI zone (connector gateway).
- The authorization design note merges a field-policy model: permission codes govern actions, declarative field sets govern shape.

## Contracts (done Nov 11, 2026)

`contracts/` holds OpenAPI 3.1 on the AIP profile (119 operations, generated by `contracts/openapi/build.py`), Protobuf with Buf (connector with wallet sessions, router, risk, vault, payout with remittance and batches, banking calendar, notification, event envelope) and 69 JSON Schema event bodies with a catalog. Lint: `buf lint`, `redocly lint --config redocly.yaml`, `scripts/validate-events.py`; CI in `.github/workflows/contracts.yml`. Toolchains pinned in `.mise.toml`. See `contracts/README.md`.

A design note for the rules engine, integrations settings, alert groups and the authorization model is in `docs/design/rules-engine-integrations-authz.md`; its three ADRs are queued for PP-03.

## Working rules

- Never use "--" or em dashes in docs, code comments or commits.
- No Docker on the laptop path: native runtimes (mise) or a cloud dev environment.
- No names of prospective clients, employers or their customers. The platform is never a payment facilitator. Stripe appears only as a payouts provider.
- Every doc gets an independent review (technical accuracy, tone, copy) before publication. PP-01 had its first review on Nov 11, 2026; all should-fix items were applied.
- Delivery: core program in about 90 days; processor onboarding, ACH return cycles and PCI assessments run on external timelines.

## State of the build (Dec 3, 2026, `main`)

PR #1 (PP-01 and contracts), PR #2 (`platform-slice`, merge 36e1c4e) and PR #3 (`payments-core`, merge 783f44d) are merged to `main`. Built and green in CI:

- **Go edge**: `services/connector-gateway/go` (processor simulator behind the real contract: three processors, three raw code dialects normalized into one taxonomy, idempotency, GetStatus ledger, a lost-answer scenario, signed webhooks), `services/router/go` (PP-01 Section 07, on Redis), `services/webhook-ingester/go`. Go bindings are committed in `contracts/gen/go` by `contracts/scripts/gen-go.sh` and diffed in CI. The services use Connect handlers, so every RPC is also plain JSON over HTTP.
- **Rust token vault** and **Python risk service** (the risk service speaks gRPC, not FastAPI, so it shares the service contract).
- **Operator console** `apps/admin-dashboard`: Next.js BFF with an allow list and a signed session, a demo backend that honors the API profile, Vitest and Playwright.
- **Terraform** with the control matrix as tags; **Helm** with one hardened chart plus values per service, checked by `deploy/helm/check.py`, rendered and scanned in CI; **images** per service, running as non-root.
- **Local stack** without Docker: `deploy/local/process-compose.yaml`, `init.sh` for keys, `smoke.sh` drives the edge end to end (approval, cascade across acquirers, UNKNOWN resolved by GetStatus, signed webhook and replay).
- **Mesh and admission**: Istio STRICT mTLS with allow-nothing (`deploy/mesh/policy.yaml`), Kyverno policies for the sidecar and for signed images by digest with an SPDX SBOM (`deploy/policy`).
- **Assistant** `services/assistant/python` on Amazon Bedrock behind a guardrail, and **data jobs** `services/data-jobs/pyspark` on EMR Serverless over the S3 event archive.
- **Docs**: README, getting started, configuration, fifteen ADRs, process, wireframes, backlog, PP-02 to PP-06 and the portfolio PDF. `python docs/tooling/build.py` regenerates PP-02, PP-03 (from the ADRs) and PP-06 (from the matrix) and every PDF.

The Kotlin payments core is built (`services/payments-core/kotlin`): 34 integration tests against PostgreSQL, including payments and requestIds left behind by a process that died, and `smoke.sh` scenario 5 drives it live against the router, connector and risk services. The build targets Java 21 bytecode and CI builds on Java 25.

The payout gateway (`services/payout-gateway/kotlin`) serves payees, destinations and scheduled payouts in banking-day batches against the simulated provider `prov_sim`. Its ACH return and notification-of-change rules are a tested class that no RPC calls, and no service originates ACH debits.

The contract specifies plans, subscriptions, invoices, tenant webhooks (signed deliveries, a delivery log, `:redeliver`) and notifications. No service implements billing, and no service in the repository delivers outbound webhooks or sends notifications; the console's demo backend shows webhook endpoints, deliveries and alert groups.

Ticket status is in `docs/planning/backlog.md`.

Ports: `deploy/local/ports.md`. The connector gateway moved to 50063 so it no longer collides with the vault on 50061.

## Dec 3, 2026: PR #2 and PR #3 merged

PR #2 (`platform-slice`) merged to `main` as 36e1c4e and PR #3 (`payments-core`) as 783f44d. The Kotlin implementation is the only payments core built. The core publishes its outbox to Kafka with an in-process relay; Debezium, MongoDB Atlas, BigQuery and Temporal Cloud are not provisioned. Current counts: 119 OpenAPI operations, 69 event bodies, 15 ADRs, 34 core integration tests.
